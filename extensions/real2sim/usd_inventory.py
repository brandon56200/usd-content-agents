"""Read authored scale, dimensions, parts and physics declarations from a USD package."""
import math


def inspect(path):
    from pxr import Usd, UsdGeom, UsdPhysics, UsdShade

    stage = Usd.Stage.Open(str(path))
    if not stage:
        raise ValueError("OpenUSD could not reopen " + path.name)
    root = stage.GetDefaultPrim()
    purposes = [UsdGeom.Tokens.default_, UsdGeom.Tokens.render]
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), purposes)
    box = cache.ComputeWorldBound(root or stage.GetPseudoRoot()).ComputeAlignedRange()
    meters = UsdGeom.GetStageMetersPerUnit(stage)
    span = [float(x) * meters for x in box.GetSize()] if not box.IsEmpty() else None
    if span is not None and not all(math.isfinite(x) for x in span):
        raise ValueError("Nonfinite visual bounds")
    prims = list(stage.Traverse(Usd.TraverseInstanceProxies()))
    return {
        "usd_version": list(Usd.GetVersion()), "default_prim": str(root.GetPath()) if root else None,
        "up_axis": str(UsdGeom.GetStageUpAxis(stage)), "meters_per_unit": meters,
        "rest_span_m": span, "prim_count": len(prims),
        "meshes": [str(p.GetPath()) for p in prims if p.IsA(UsdGeom.Mesh)],
        "materials": [str(p.GetPath()) for p in prims if p.IsA(UsdShade.Material)],
        "joints": [str(p.GetPath()) for p in prims if p.IsA(UsdPhysics.Joint)],
        "collision_prims": [str(p.GetPath()) for p in prims if p.HasAPI(UsdPhysics.CollisionAPI)],
        "scope": "Composed package, default time, render/default bounds. Authored physics declarations only."
    }
