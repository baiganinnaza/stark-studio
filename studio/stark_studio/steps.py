"""Из плана разборки получить шаги сборки в формате steps.json (.stark v1)."""
from __future__ import annotations

import re

import numpy as np

from .geometry import Z_UP_TO_Y_UP
from .planner import PlanResult

R_GLTF = Z_UP_TO_Y_UP[:3, :3]
PRELOAD_CHECK = "Крепёж вставить в деталь до установки: потом к нему не подобраться"


def base_name(name: str) -> str:
    """'Болт M6x58:3' -> 'Болт M6x58'."""
    return re.sub(r"([:#]\d+|_\d+)$", "", name).strip()


def part_list(pids: list[str], names: dict[str, str]) -> list[str]:
    """'Кронштейн:3', 'Кронштейн:4' → ['Кронштейн ×2']: одинаковые детали одной строкой с количеством."""
    counts: dict[str, int] = {}
    for p in pids:
        n = base_name(names.get(p, p))
        counts[n] = counts.get(n, 0) + 1
    return [n if c == 1 else f"{n} ×{c}" for n, c in counts.items()]


def insert_path(direction_mm_world: np.ndarray, dist_mm: float) -> list[list[float]]:
    """Путь установки в координатах glTF (метры, Y вверх) как смещения от итоговой позиции."""
    v = R_GLTF @ (np.asarray(direction_mm_world) * dist_mm) * 0.001
    return [[round(float(x), 5) for x in v], [0.0, 0.0, 0.0]]


def bent_insert_path(way_mm_world: list[np.ndarray]) -> list[list[float]]:
    """Путь с поворотом: way — смещения при извлечении [поворот, конец], установка идёт в обратную сторону."""
    return [[round(float(x), 5) for x in R_GLTF @ np.asarray(w) * 0.001] for w in reversed(way_mm_world)] + [[0.0, 0.0, 0.0]]


def build_steps(plan: PlanResult, names: dict[str, str], tags: dict[str, list[str]]) -> list[dict]:
    groups = list(reversed(plan.removals))
    steps: list[dict] = []
    for g in groups:
        dirs = getattr(g, "per_part_dir", {}) or {}
        paths = {}
        for pid in g.part_ids:
            d = dirs.get(pid, g.direction)
            way = getattr(g, "per_part_path", {}).get(pid)
            paths[pid] = bent_insert_path(way) if way else insert_path(d, g.distances[pid]) if d is not None else None
        is_fast = all("fastener" in tags.get(p, []) for p in g.part_ids)
        if is_fast:
            target = None
            touching = set().union(*[plan.contacts.get(p, set()) for p in g.part_ids])
            for st in reversed(steps):
                if all("fastener" in tags.get(p, []) for p in st["parts"]):
                    continue  # отдельный шаг крепежа (гайки): смотрим дальше, на деталь, к которой он относится
                # планировщик ставит крепёж сразу за его деталью; более ранний шаг означал бы закрытый путь
                if set(st["parts"]) & touching:
                    target = st
                break
            fname = base_name(names[g.part_ids[0]])
            if target is not None and any(f["name"] != fname for f in target["fasteners"]):
                # второй вид крепежа (болты, потом гайки) отдельным шагом: на очках не больше одного действия
                target = None
            if target is not None:
                if g.review:
                    target["review"] = "; ".join(dict.fromkeys(filter(None, (target.get("review"), g.review))))
                same = next((f for f in target["fasteners"] if f["name"] == base_name(names[g.part_ids[0]])), None)
                if getattr(g, "preload", False) and PRELOAD_CHECK not in target["checks"]:
                    target["checks"].append(PRELOAD_CHECK)
                if same is not None:
                    same["partIds"] += list(g.part_ids)
                    same["qty"] = len(same["partIds"])
                    same["partPaths"].update(paths)
                    continue
                target["fasteners"].append({
                    "partIds": list(g.part_ids),
                    "name": base_name(names[g.part_ids[0]]),
                    "qty": len(g.part_ids),
                    "torqueNm": None,
                    "partPaths": paths,
                })
                continue
        steps.append({
            "parts": list(g.part_ids),
            "fasteners": [],
            "insertPath": paths[g.part_ids[0]],
            "partPaths": paths,
            "tool": "",
            "checks": [],
            "camera": {"focus": g.part_ids[0], "explode": 0.0},
            "review": g.review,
            "title": "",
        })
        if getattr(g, "group", False):  # узел из разных деталей, найденный по графу блокировки
            steps[-1]["unit"] = " + ".join(dict.fromkeys(base_name(names[p]) for p in g.part_ids))
    renumber(steps, names)
    return steps


def default_title(step: dict, names: dict[str, str]) -> str:
    if step.get("unit"):  # подсборка целиком (например, покупной сервопривод)
        t = f"Установить узел: {step['unit']}"
    else:
        t = "Установить: " + ", ".join(part_list(step["parts"], names))
    for f in step.get("fasteners", []):
        t += f", закрепить {f['name']} ×{f['qty']}"
    return t


def renumber(steps: list[dict], names: dict[str, str]) -> None:
    """id шагов идут по порядку (S01, S02...), а hintKey постоянный, чтобы подсказки не терялись при перестановке."""
    used = {st["hintKey"] for st in steps if st.get("hintKey")}
    n = 1
    for i, st in enumerate(steps, 1):
        st["id"] = f"S{i:02d}"
        if not st.get("hintKey"):
            while f"H{n:03d}" in used:
                n += 1
            st["hintKey"] = f"H{n:03d}"
            used.add(st["hintKey"])
        if not st.get("title") or st.get("autoTitle", True):
            st["title"] = default_title(st, names)
            st["autoTitle"] = True
