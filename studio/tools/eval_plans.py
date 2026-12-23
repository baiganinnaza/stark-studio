"""Планы набора сборок в JSON: сравнить порядок шагов, пометки и время до и после правки планировщика.

Запуск из studio/:
  .venv/bin/python tools/eval_plans.py out.json файл.step [ещё.step ...]
  .venv/bin/python tools/eval_plans.py --diff старый.json новый.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from stark_studio.project import run_pipeline


def describe(path: Path) -> dict:
    t0 = time.perf_counter()
    data, _ = run_pipeline(path)
    names = {p["id"]: p["name"] for p in data["parts"]}
    steps = [{
        "parts": [f"{p} {names[p]}" for p in s["parts"]],
        "fasteners": [f"{f['name']} x{f['qty']}" for f in s["fasteners"]],
        "from": s["insertPath"][0] if s["insertPath"] else None,
        "tool": s["tool"], "checks": s["checks"], "review": s["review"],
    } for s in data["steps"]]
    return {"parts": len(names), "steps": steps, "review": data["stats"]["review"],
            "planSec": data["stats"]["timings"]["planSec"], "totalSec": round(time.perf_counter() - t0, 2)}


def show(s: dict) -> str:
    t = " + ".join(s["parts"][:4]) + (f" … ({len(s['parts'])})" if len(s["parts"]) > 4 else "")
    for k in ("fasteners", "tool", "checks", "review"):
        if s[k]:
            t += f" | {s[k]}"
    return t


def main(argv: list[str]) -> None:
    if argv[0] == "--diff":
        a, b = (json.loads(Path(x).read_text("utf-8")) for x in argv[1:3])
        for k in a:
            if k not in b:
                continue
            same = [s["parts"] for s in a[k]["steps"]] == [s["parts"] for s in b[k]["steps"]]
            print(f"{k}: порядок {'тот же' if same else 'ДРУГОЙ'}; шагов {len(a[k]['steps'])}→{len(b[k]['steps'])}, "
                  f"проверить {a[k]['review']}→{b[k]['review']}, план {a[k]['planSec']}→{b[k]['planSec']} с")
        return
    out = {}
    for f in map(Path, argv[1:]):
        r = out[f"{f.parent.name}/{f.name}"] = describe(f)
        print(f"== {f}: деталей {r['parts']}, шагов {len(r['steps'])}, проверить {r['review']}, план {r['planSec']} с")
        if len(r["steps"]) <= 60:
            for i, s in enumerate(r["steps"], 1):
                print(f"  {i:2d}. {show(s)}")
    Path(argv[0]).write_text(json.dumps(out, ensure_ascii=False, indent=1), "utf-8")


if __name__ == "__main__":
    main(sys.argv[1:])
