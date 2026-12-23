"""Независимая проверка готовой инструкции: проигрываем шаги вперёд и считаем физические ошибки.

Планировщик здесь не используется: берутся только шаги (как их увидит сборщик) и геометрия.
  blocked   деталь на своём пути установки проходит сквозь уже стоящую
  floating  в момент установки деталь (или крепёж) не касается ничего из уже стоящего
  early     болт или винт ставится раньше детали, которую он держит (и не вставлен в неё заранее)

Запуск из studio/:  .venv/bin/python tools/verify_plan.py файл.step [ещё.step ...]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import fcl
import numpy as np

from stark_studio.cad_import import read_step
from stark_studio.geometry import Z_UP_TO_Y_UP, normalize, part_geoms, shrink_mesh
from stark_studio.project import run_pipeline

STEP_MM = 1.0
TOUCH_MM = 0.8


def replay(data: dict, geoms: dict, tol: float = 0.15) -> dict[str, list[str]]:
    objs = {}
    for pid, g in geoms.items():
        if len(g.faces):
            m = fcl.BVHModel()
            v = shrink_mesh(g.world_vertices, g.faces, tol)
            m.beginModel(len(v), len(g.faces))
            m.addSubModel(v.astype(np.float64), g.faces.astype(np.int32))
            m.endModel()
            objs[pid] = fcl.CollisionObject(m, fcl.Transform())
    names = {p["id"]: p["name"] for p in data["parts"]}
    fast = {p["id"] for p in data["parts"] if "fastener" in p["tags"]}
    back = Z_UP_TO_Y_UP[:3, :3].T * 1000

    def near(a, b, pad):
        A, B = geoms[a].aabb, geoms[b].aabb
        return np.all(A[0] - pad < B[1]) and np.all(B[0] - pad < A[1])

    # что пересекается уже в собранном CAD (запрессовка, резьба), на пути не считаем ошибкой плана
    ids = [p for p in geoms if p in objs]
    ignore = {frozenset((a, b)) for i, a in enumerate(ids) for b in ids[i + 1:]
              if near(a, b, 0) and fcl.collide(objs[a], objs[b], fcl.CollisionRequest(), fcl.CollisionResult())}

    def touch(a, b):
        return near(a, b, TOUCH_MM) and a in objs and b in objs and \
            fcl.distance(objs[a], objs[b], fcl.DistanceRequest(), fcl.DistanceResult()) <= TOUCH_MM

    def path_hit(p, path, installed):
        if p not in objs or not path:
            return None
        pts = [back @ np.array(x) for x in reversed(path)]  # от собранного положения наружу
        for a, b in zip(pts, pts[1:]):
            o = leg_hit(p, a, b - a, installed)
            if o:
                return o
        return None

    def leg_hit(p, start, v, installed):
        end = float(np.linalg.norm(v))
        A = geoms[p].aabb + start
        lo, hi = np.minimum(A[0], A[0] + v), np.maximum(A[1], A[1] + v)
        cand = [o for o in installed if o != p and o in objs and frozenset((p, o)) not in ignore
                and np.all(lo < geoms[o].aabb[1]) and np.all(geoms[o].aabb[0] < hi)]
        for t in np.arange(STEP_MM, end + 1e-9, STEP_MM) if cand else ():
            off = v / end * t
            objs[p].setTransform(fcl.Transform(start + off))
            for o in cand:
                B = geoms[o].aabb
                if np.all(A[0] + off < B[1]) and np.all(B[0] < A[1] + off) and \
                        fcl.collide(objs[p], objs[o], fcl.CollisionRequest(), fcl.CollisionResult()):
                    objs[p].setTransform(fcl.Transform())
                    return o
        objs[p].setTransform(fcl.Transform())
        return None

    out: dict[str, list[str]] = {"blocked": [], "floating": [], "early": []}
    installed: set[str] = set()
    for st in data["steps"]:
        paths = dict(st["partPaths"])
        groups = [st["parts"]]
        for f in st["fasteners"]:
            paths.update(f["partPaths"])
            groups.append(f["partIds"])
        together = set(st["parts"])
        # крепёж, вставленный в деталь заранее, едет вместе с ней по тому же пути
        carried = {p for f in st["fasteners"] for p in f["partIds"]
                   if any("до установки" in c for c in st["checks"]) and paths[p] == paths[st["parts"][0]]}
        everything = set().union(*groups)
        for g in groups:
            for p in g:
                others = installed - (together if p in carried or p in together else set())
                o = path_hit(p, paths.get(p), others)
                if o:
                    out["blocked"].append(f"{st['id']} {names[p]} ← {names[o]}")
            installed |= set(g)
        for p in everything if len(installed) > len(everything) else ():
            on_table = geoms[p].aabb[0][2] <= TOUCH_MM
            if not on_table and not any(touch(p, o) for o in installed - {p}):
                out["floating"].append(f"{st['id']} {names[p]}")
        for p in everything & fast:
            holds = [o for o in geoms if o not in fast and touch(p, o)]
            if any(o not in installed for o in holds) and p not in carried:
                out["early"].append(f"{st['id']} {names[p]}")
    return out


def main(files: list[str]) -> None:
    for f in map(Path, files):
        data, _ = run_pipeline(f)
        asm = read_step(f)
        r = replay(data, part_geoms(asm, normalize(asm)))
        print("CHECK", json.dumps({"file": f"{f.parent.name}/{f.name}", "steps": len(data["steps"]), "review": data["stats"]["review"],
                          **{k: len(v) for k, v in r.items()}, "list": {k: v[:6] for k, v in r.items() if v}}, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
