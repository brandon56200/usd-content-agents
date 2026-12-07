"""Render a data-only camera plan on the coordinator GPU."""
from pathlib import Path
import math
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET

from native import digest, read, require
from recovery import artifact, save


def render_views(root, parent, candidate, answer):
    room = parent / ("gpu-" + uuid.uuid4().hex[:8])
    room.mkdir()
    request = room / "views.json"
    save(request, dict(root=str(root), candidate=str(candidate), views=answer["views"],
                       lighting=answer.get("lighting", "authored"),
                       light_gain_ev=answer.get("light_gain_ev", 0)))
    with (room / "renderer.log").open("wb") as log:
        subprocess.run([sys.executable, __file__, str(request)], cwd=room, stdout=log,
                       stderr=subprocess.STDOUT, timeout=7200, check=True)
    records = read(room / "renders.json")
    return [request, room / "renders.json", *[artifact(room, r["image"]) for r in records]]


def inspect_stage(root, scene, sha):
    from pxr import Usd, UsdUtils
    require(scene.suffix.lower() in (".usd", ".usda", ".usdc", ".usdz"), "Expected a USD inspection stage")
    layers, assets, missing = UsdUtils.ComputeAllDependencies(str(scene))
    require(not missing, "Unresolved dependency in inspection stage")
    paths = {Path(str(x).split("[", 1)[0]).resolve() for x in
             [*(layer.realPath for layer in layers), *assets, str(scene)] if x}
    require(all(p.is_relative_to(root) and p.is_file() for p in paths), "External inspection dependency")
    stage = Usd.Stage.Open(str(scene))
    used = {Path(layer.realPath.split("[", 1)[0]).resolve() for layer in stage.GetUsedLayers() if layer.realPath}
    require(any(p.suffix.lower() == ".usdz" and p in used and digest(p) == sha for p in paths),
            "Inspection stage must compose the exact candidate package")
    return stage


def lit_stage(stage, output, gain, frame):
    from pxr import Usd, UsdGeom, UsdLux
    if not gain:
        return stage
    rig = Usd.Stage.CreateNew(str(output))
    rig.GetRootLayer().subLayerPaths = [stage.GetRootLayer().realPath]
    UsdGeom.SetStageMetersPerUnit(rig, UsdGeom.GetStageMetersPerUnit(stage))
    UsdGeom.SetStageUpAxis(rig, UsdGeom.GetStageUpAxis(stage))
    rig.SetTimeCodesPerSecond(stage.GetTimeCodesPerSecond())
    rig.SetFramesPerSecond(stage.GetFramesPerSecond())
    rig.SetStartTimeCode(stage.GetStartTimeCode())
    rig.SetEndTimeCode(stage.GetEndTimeCode())
    lights = [p for p in stage.Traverse() if p.HasAPI(UsdLux.LightAPI)]
    require(lights, "Cannot calibrate a rig without authored lights")
    for light in lights:
        exposure = UsdLux.LightAPI(light).GetExposureAttr().Get(frame)
        UsdLux.LightAPI(rig.GetPrimAtPath(light.GetPath())).CreateExposureAttr().Set((exposure or 0) + gain)
    rig.GetRootLayer().Save()
    return rig


def image_stats(path, size):
    from PIL import Image, ImageChops, ImageStat
    with Image.open(path) as im:
        require(list(im.size) == list(size), "Unexpected render size")
        rgb = im.convert("RGB")
        red, green, blue = rgb.split()
        peaks = ImageChops.lighter(red, ImageChops.lighter(green, blue))
        hist = peaks.histogram()
        return dict(peak=peaks.getextrema()[1], deviation=max(ImageStat.Stat(rgb).stddev),
                    bright=sum(hist[96:]) / sum(hist), clipped=sum(hist[253:]) / sum(hist))


def renderer_device(backend):
    """Match the actual live OVRTX daemon PID to the driver's GPU process table."""
    proc = getattr(getattr(backend, "_daemon", None), "_proc", None)
    if proc is None or proc.poll() is not None:
        return None
    try:
        report = ET.fromstring(subprocess.check_output(
            ["nvidia-smi", "-q", "-x"], stderr=subprocess.DEVNULL, timeout=10))
    except (OSError, subprocess.SubprocessError, ET.ParseError):
        return None
    for gpu in report.findall("gpu"):
        for entry in gpu.findall("./processes/process_info"):
            if entry.findtext("pid") == str(proc.pid):
                return dict(pid=proc.pid, gpu=gpu.findtext("product_name"), uuid=gpu.findtext("uuid"),
                            driver=report.findtext("driver_version"), process_type=entry.findtext("type"))
    return None


def render_one(root, room, view, sha, index, gain=0, probe=False):
    from pxr import Sdf, UsdGeom
    from usd_core.config import Config
    from usd_core.render import make_backend
    source = artifact(root, view["stage"])
    stage = inspect_stage(root, source, sha)
    cam = Sdf.Path(view["camera"])
    require(cam.IsAbsolutePath() and cam.IsPrimPath() and stage.GetPrimAtPath(cam).IsA(UsdGeom.Camera),
            "Requested camera is absent; refusing automatic reframing")
    size = [view["width"], view["height"]]
    require(all(type(n) is int and 32 <= n <= 4096 for n in size), "Invalid camera resolution")
    frame, updates = view.get("time_code", 0), view.get("sensor_updates", 64)
    require(type(frame) in (int, float) and math.isfinite(frame), "Invalid camera time code")
    require(type(updates) is int and 1 <= updates <= 1024, "Invalid OVRTX sensor update count")
    stem = f"view-{index:02d}-ev{gain}"
    if probe:
        stem = "probe-" + stem
        scale = min(1, 384 / max(size))
        size = [max(1, round(n * scale)) for n in size]
        updates = min(16, updates)
    rig = lit_stage(stage, room / (stem + ".usda"), gain, frame)
    config = Config(project_dir=room)
    config.render.update(renderer="ovrtx", ovrtx_num_sensor_updates=updates)
    backend = make_backend(config)
    result, = backend.render(rig, [str(cam)], *size, room, mode="quality", names=[stem], frame=frame)
    exposure = stage.GetPrimAtPath(cam).GetAttribute("exposure")
    image = room / (stem + ".png")
    require(Path(result.path).resolve() == image.resolve() and result.ovrtx_num_sensor_updates == updates,
            "Unexpected OVRTX image or sampling level")
    return dict(**{**view, "time_code":frame, "sensor_updates":updates}, candidate_sha256=sha,
                stage_sha256=digest(source), image=image.name, image_sha256=digest(image), backend="ovrtx",
                light_gain_ev=gain, camera_exposure=exposure.Get(frame) if exposure else None,
                renderer_device=renderer_device(backend), statistics=image_stats(image, size))


def render_batch(views, lighting, produce, light_gain_ev=0):
    require(lighting in ("authored", "matched"), "Choose authored or matched rig lighting")
    require(isinstance(views, list) and 1 <= len(views) <= 96, "Request one to 96 named camera views")
    require(type(light_gain_ev) is int and -12 <= light_gain_ev <= 12 and
            (not light_gain_ev or lighting == "matched"), "Explicit common gain requires matched lighting")
    gain = light_gain_ev
    for attempt in range(2):
        records = []
        for i, view in enumerate(views):
            record = produce(view, i, gain, False)
            stats = record["statistics"]
            if stats["deviation"] > 1 and stats["peak"] >= 12:
                require(not gain or stats["clipped"] <= 0.20, "Common light calibration clipped the comparison")
                records.append(record)
                continue
            require(not attempt and not light_gain_ev and lighting == "matched" and stats["peak"] < 12,
                    "Blank host image at " + view["camera"] + " in " + view["stage"])
            for ev in (6, 10, 14):
                preview = produce(view, i, ev, True)["statistics"]
                if preview["deviation"] > 1 and preview["bright"] >= 0.01 and preview["clipped"] <= 0.05:
                    gain = ev
                    break
            require(gain, "No readable common light calibration for " + view["stage"])
            break  # Restart the entire comparison with one fixed gain.
        else:
            return records
    raise ValueError("No complete named-view comparison")


def render(request):
    data = read(request)
    root, room = Path(data["root"]), request.parent
    sha = digest(Path(data["candidate"]))
    def produce(view, index, gain, probe):
        return render_one(root, room, view, sha, index, gain, probe)
    records = render_batch(data["views"], data.get("lighting", "authored"), produce, data.get("light_gain_ev", 0))
    save(room / "renders.json", records)


if __name__ == "__main__":
    render(Path(sys.argv[1]))
