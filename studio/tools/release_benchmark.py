"""Benchmark the complete local import, planner and preview export on two known fixtures."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import statistics
import tempfile
import time
from importlib.metadata import version
from pathlib import Path

from stark_studio import project as projects
from stark_studio.samples import write_stand_step


def measure(path, repeat):
    rows = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        result = projects.create_project(path, path.name)
        blob, errors, warnings = projects.export(result["id"])
        if errors or not blob:
            raise RuntimeError(f"Demo draft export failed: {errors}")
        elapsed = time.perf_counter() - t0
        st = result["stats"]
        rows.append({"wallSec": round(elapsed, 4), "parts": st["parts"], "steps": st["steps"],
                     "triangles": st["triangles"], "warnings": len(warnings), "review": st["review"],
                     "phaseSec": st.get("timings"), "archiveBytes": len(blob)})
    return {"fixture": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "runs": rows,
            "medianWallSec": round(statistics.median(x["wallSec"] for x in rows), 4)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repeat", type=int, default=3, choices=range(1, 11), metavar="1-10")
    ap.add_argument("--json-out", type=Path)
    args = ap.parse_args()
    rows = []
    with tempfile.TemporaryDirectory(prefix="stark-benchmark-") as folder:
        os.environ["STARK_WORKSPACE"] = str(Path(folder) / "projects")
        fixtures = [Path(__file__).resolve().parents[2] / "samples" / "gearbox_module.step",
                    write_stand_step(Path(folder) / "stand_2x1.step", 2, 1)]
        for path in fixtures:
            rows.append(measure(path, args.repeat))
    report = {"scope": "in-process, warm libraries, each run creates a fresh draft and exports .stark; "
              "excludes fixture generation, browser rendering and PDF", "os": platform.platform(),
              "architecture": platform.machine(), "python": platform.python_version(),
              "libraries": {n: version(n) for n in ("cadquery-ocp", "trimesh", "python-fcl", "numpy", "scipy")},
              "fixtures": rows}
    output = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        args.json_out.write_text(output + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
