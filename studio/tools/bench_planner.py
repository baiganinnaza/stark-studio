"""Замер масштабируемости планировщика на синтетических сборках.

Сборка = сетка из k копий тестового редуктора (samples.build_shapes, 17 деталей), плоская
(без подсборок), копии не касаются друг друга (шаг SPACING мм).

Режимы:
  same    копии одинаковые: планировщик снимает все одинаковые детали одним шагом,
          поэтому итераций главного цикла ~17 при любом k (оптимистичный случай);
  unique  копия i масштабирована в (1 + 0.01*i) раз: все детали разные, итераций ~N
          (ближе к реальной сборке, где детали в основном уникальные).

Запуск из studio/:
  .venv/bin/python tools/bench_planner.py unique 1 3 6 12 [--out DIR] [--profile]
Печатает одну JSON-строку на размер: время по фазам и число вызовов FCL.
"""
from __future__ import annotations

import argparse
import cProfile
import json
import math
import pstats
import tempfile
import time
from pathlib import Path

from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.gp import gp_Pnt, gp_Trsf, gp_Vec

from stark_studio import planner as PL
from stark_studio import samples as S
from stark_studio.cad_import import read_step
from stark_studio.classify import classify
from stark_studio.geometry import normalize, part_geoms
from stark_studio.hierarchy import plan_hierarchical

SPACING = 160.0  # мм; модуль ~120x90, при масштабе до 1.23 копии всё ещё не касаются


def write_grid(k: int, mode: str, path: Path) -> Path:
    cols = math.ceil(math.sqrt(k))
    orig = S.build_shapes
    base = orig()

    def offset(i):
        t = gp_Trsf()
        t.SetTranslation(gp_Vec((i % cols) * SPACING, (i // cols) * SPACING, 0))
        return t

    def grid():
        if mode == "same":
            return [(n, s, c, [offset(i).Multiplied(t) for i in range(k) for t in ts]) for n, s, c, ts in base]
        out = []
        for i in range(k):
            sc = gp_Trsf()
            sc.SetScale(gp_Pnt(0, 0, 0), 1.0 + 0.01 * i)
            for n, s, c, ts in base:
                # масштаб запекаем в форму: в STEP-размещениях масштаб не допускается
                s2 = BRepBuilderAPI_Transform(s, sc, True).Shape()
                ts2 = []
                for t in ts:  # S·t·S⁻¹: поворот тот же, сдвиг экземпляра масштабирован
                    t2 = gp_Trsf()
                    t2.SetRotation(t.GetRotation())
                    t2.SetTranslationPart(gp_Vec(t.TranslationPart().Multiplied(1.0 + 0.01 * i)))
                    ts2.append(offset(i).Multiplied(t2))
                out.append((f"{n} #{i + 1}", s2, c, ts2))
        return out

    S.build_shapes = grid
    try:
        return S.write_sample_step(path)
    finally:
        S.build_shapes = orig


class Counters:
    """Обёртки над функциями планировщика: число вызовов и суммарное время."""

    def __init__(self):
        self.n: dict[str, int] = {}
        self.t: dict[str, float] = {}

    def wrap(self, obj, name, key=None):
        key = key or name
        f = getattr(obj, name)

        def w(*a, **kw):
            t0 = time.perf_counter()
            try:
                return f(*a, **kw)
            finally:
                self.n[key] = self.n.get(key, 0) + 1
                self.t[key] = self.t.get(key, 0.0) + time.perf_counter() - t0
        setattr(obj, name, w)
        return f


def run(k: int, mode: str, out: Path, profile: bool) -> dict:
    f = write_grid(k, mode, out / f"grid_{mode}_{k}.step")
    t0 = time.perf_counter()
    asm = read_step(f)
    norm = normalize(asm, "Z")
    geoms = part_geoms(asm, norm)
    tags = classify(asm.parts, geoms)
    local_dirs = {p.id: [norm[:3, :3] @ p.transform[:3, i] for i in range(3)] for p in asm.parts}
    t1 = time.perf_counter()

    c = Counters()
    saved = [(PL.CollisionWorld, "collide", c.wrap(PL.CollisionWorld, "collide", "fcl.collide")),
             (PL.CollisionWorld, "distance", c.wrap(PL.CollisionWorld, "distance", "fcl.distance")),
             (PL, "removable", c.wrap(PL, "removable")),
             (PL, "contact_graph", c.wrap(PL, "contact_graph")),
             (PL, "free_group", c.wrap(PL, "free_group")),
             (PL, "symmetry_axis", c.wrap(PL, "symmetry_axis"))]
    prof = cProfile.Profile() if profile else None
    try:
        if prof:
            prof.enable()
        pr, _ = plan_hierarchical(asm, geoms, tags, local_dirs)
        if prof:
            prof.disable()
    finally:
        for obj, name, fn in saved:
            setattr(obj, name, fn)
    t2 = time.perf_counter()
    row = {"mode": mode, "modules": k, "parts": len(asm.parts), "iterations": len(pr.removals),
           "review": sum(1 for r in pr.removals if r.review),
           "importSec": round(t1 - t0, 2), "planSec": round(t2 - t1, 2),
           "calls": c.n, "sec": {x: round(v, 2) for x, v in c.t.items()}}
    if prof:
        pstats.Stats(prof).sort_stats("cumulative").print_stats(25)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["same", "unique"])
    ap.add_argument("sizes", nargs="+", type=int, help="число копий редуктора (17 деталей каждая)")
    ap.add_argument("--out", type=Path, default=None, help="куда класть STEP (по умолчанию временная папка)")
    ap.add_argument("--profile", action="store_true", help="cProfile для каждого размера")
    a = ap.parse_args()
    out = a.out or Path(tempfile.mkdtemp(prefix="stark-bench-"))
    out.mkdir(parents=True, exist_ok=True)
    for k in a.sizes:
        print(json.dumps(run(k, a.mode, out, a.profile), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
