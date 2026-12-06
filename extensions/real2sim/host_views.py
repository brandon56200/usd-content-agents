"""Render a data-only camera plan on the coordinator GPU."""
from pathlib import Path
import subprocess
import sys
import uuid

from native import digest, read, require
from recovery import artifact, save


def render_views(root, parent, candidate, answer):
    room = parent / ("gpu-" + uuid.uuid4().hex[:8])
    room.mkdir()
    request = room / "views.json"
    save(request, dict(root=str(root), candidate=str(candidate), views=answer["views"]))
    with (room / "renderer.log").open("wb") as log:
        subprocess.run([sys.executable, __file__, str(request)], cwd=room, stdout=log,
                       stderr=subprocess.STDOUT, timeout=1800, check=True)
    records = read(room / "renders.json")
    return [request, room / "renders.json", *[artifact(room, r["image"]) for r in records]]


def render(request):
    from PIL import Image, ImageStat
    from pxr import Sdf, Usd, UsdGeom, UsdUtils
    from usd_core.config import Config
    from usd_core.session import Session
    data = read(request)
    root, candidate, room = Path(data["root"]), Path(data["candidate"]), request.parent
    sha = digest(candidate)
    views = data["views"]
    require(isinstance(views, list) and 1 <= len(views) <= 12, "Request one to twelve named camera views")
    config = Config(project_dir=room)
    records = []
    for i, view in enumerate(views):
        scene = artifact(root, view["stage"])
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
        cam = Sdf.Path(view["camera"])
        require(cam.IsAbsolutePath() and cam.IsPrimPath() and stage.GetPrimAtPath(cam).IsA(UsdGeom.Camera),
                "Requested camera is absent; refusing automatic reframing")
        size = [view["width"], view["height"]]
        require(all(type(n) is int and 32 <= n <= 4096 for n in size), "Invalid camera resolution")
        image = room / f"view-{i:02d}.png"
        result = Session.open(scene, config=config).render(res=size, mode="quality", renderer="ovrtx",
                                                          camera=str(cam), output=str(image))
        require(result.ok, str(result.issues))
        with Image.open(image) as im:
            require(list(im.size) == size and max(ImageStat.Stat(im.convert("RGB")).stddev) > 1,
                    "Invalid or blank host image")
        records.append(dict(**view, candidate_sha256=sha, stage_sha256=digest(scene), image=image.name,
                            image_sha256=digest(image), backend="ovrtx"))
    save(room / "renders.json", records)


if __name__ == "__main__":
    render(Path(sys.argv[1]))
