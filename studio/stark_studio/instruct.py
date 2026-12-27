"""Из готовых шагов — то, что нужно сборщику: чем крутить, подлезет ли ключ, что придержать, откуда подводить.

Все выводы сделаны из геометрии и названий на этом компьютере. Ничего не выдумывается: если размер или
стандарт крепежа из названия не ясен, инструмент остаётся пустым и его вписывает инженер.
"""
from __future__ import annotations

import re

import fcl
import numpy as np

from .geometry import PartGeom, shrink_mesh
from .physics import Physics
from .planner import PlanResult
from .steps import PRELOAD_CHECK, base_name

# размер под ключ S по диаметру резьбы
HEX_SOCKET = {1.6: 1.5, 2: 1.5, 2.5: 2, 3: 2.5, 4: 3, 5: 4, 6: 5, 8: 6, 10: 8, 12: 10, 16: 14, 20: 17}        # ISO 4762, DIN 912
HEX_COUNTERSUNK = {3: 2, 4: 2.5, 5: 3, 6: 4, 8: 5, 10: 6, 12: 8, 16: 10, 20: 12}                              # ISO 10642, DIN 7991
HEX_HEAD = {1.6: 3.2, 2: 4, 2.5: 5, 3: 5.5, 4: 7, 5: 8, 6: 10, 8: 13, 10: 16, 12: 18, 16: 24, 20: 30}         # ISO 4014/4017/4032
HEX_HEAD_DIN = HEX_HEAD | {10: 17, 12: 19}                                                                    # DIN 931/933/934
PHILLIPS = {1.6: 0, 2: 1, 2.5: 1, 3: 1, 4: 2, 5: 2, 6: 3, 8: 4}                                               # ISO 7045/7046, DIN 965/7985
KEY_ARM = {1.5: 14, 2: 16, 2.5: 18, 3: 20, 4: 25, 5: 28, 6: 32, 8: 36, 10: 40, 12: 45, 14: 56, 17: 63}        # короткое плечо ключа, ISO 2936

STANDARDS = [
    (re.compile(r"(?<![A-Za-z])(?:iso\W*4762|din\W*912)\b", re.I), "key", HEX_SOCKET),
    (re.compile(r"(?<![A-Za-z])(?:iso\W*10642|din\W*7991)\b", re.I), "key", HEX_COUNTERSUNK),
    (re.compile(r"(?<![A-Za-z])(?:din\W*93[134])\b", re.I), "wrench", HEX_HEAD_DIN),
    (re.compile(r"(?<![A-Za-z])(?:iso\W*(?:4014|4017|4032))\b", re.I), "wrench", HEX_HEAD),
    (re.compile(r"(?<![A-Za-z])(?:iso\W*704[56]|din\W*(?:965|7985))(?:\W*[12])?\b", re.I), "ph", PHILLIPS),
]
SIZE_RE = re.compile(r"(?<![A-Za-zА-Яа-я0-9])[MМ]\s?(\d{1,2}(?:[.,]\d)?)(?![\d])", re.I)  # латинская и русская М
STANDARD_WORDS = re.compile(r"\b(?:din|iso|en)\b", re.I)

HOLD = "Придержите: деталь ещё не закреплена"
HOLD_AFTER = "Держите до закрепления: сама не устоит"
BELOW = "Устанавливается снизу: поднимите или переверните узел"
LOOSE = "В модели деталь ничем не зафиксирована: проверьте крепление"
BENT = "Заводится с поворотом: следуйте анимации"
NO_ACCESS = "к головке не подвести ключ"


def tool_for(name: str) -> tuple[str, float] | None:
    """(инструмент, размер) по обозначению крепежа. None, если стандарт или резьба не распознаны."""
    m = SIZE_RE.search(name or "")
    if not m:
        return None
    d = float(m.group(1).replace(",", "."))
    for rx, kind, table in STANDARDS:
        if rx.search(name) and d in table:
            return kind, table[d]
    return None


def tool_name(kind: str, size: float) -> str:
    s = f"{size:g}".replace(".", ",")
    return {"key": f"Шестигранник {s} мм", "wrench": f"Ключ {s} мм", "ph": f"Крестовая отвёртка PH{s}"}[kind]


def _rotation_to(axis: np.ndarray) -> np.ndarray:
    z = axis / np.linalg.norm(axis)
    x = np.cross([0, 1.0, 0] if abs(z[1]) < 0.9 else [1.0, 0, 0], z)
    x /= np.linalg.norm(x)
    return np.column_stack([x, np.cross(z, x), z])


class Scene:
    """Столкновения простых тел (ключа) с деталями."""

    def __init__(self, geoms: dict[str, PartGeom], tol: float):
        self.geoms, self.tol, self.objs = geoms, tol, {}

    def _obj(self, pid: str):
        if pid not in self.objs:
            g = self.geoms[pid]
            m = fcl.BVHModel()
            v = shrink_mesh(g.world_vertices, g.faces, self.tol)
            m.beginModel(len(v), len(g.faces))
            m.addSubModel(v.astype(np.float64), g.faces.astype(np.int32))
            m.endModel()
            self.objs[pid] = fcl.CollisionObject(m, fcl.Transform())
        return self.objs[pid]

    def key_blocked_by(self, pid: str, axis: np.ndarray, size: float, installed) -> str | None:
        """Кто мешает вставить короткое плечо шестигранника в головку винта pid (axis — наружу от головки)."""
        g = self.geoms[pid]
        t = g.world_vertices @ axis
        top = float(t.max())
        mid = g.center + axis * (top - float(g.center @ axis))
        n = KEY_ARM.get(size, 6 * size)
        c = mid + axis * (n / 2 + 0.5)
        tool = fcl.CollisionObject(fcl.Cylinder(size / 2, n), fcl.Transform(_rotation_to(axis), c))
        half = np.abs(axis) * n / 2 + size
        for o in sorted(installed):
            a = self.geoms[o].aabb
            if o == pid or len(self.geoms[o].faces) == 0 or np.any(a[0] > c + half) or np.any(a[1] < c - half):
                continue
            if fcl.collide(tool, self._obj(o), fcl.CollisionRequest(), fcl.CollisionResult()) > 0:
                return o
        return None


def _step_parts(st: dict) -> tuple[list[str], list[str]]:
    return list(st["parts"]), [p for f in st["fasteners"] for p in f["partIds"]]


def annotate(steps: list[dict], plan: PlanResult, geoms: dict[str, PartGeom], tags: dict[str, list[str]],
             names: dict[str, str], tol: float = 0.15) -> dict:
    """Заполнить tool, checks и review шагов. Возвращает сводку проверки для stats."""
    # Planning already computed the immutable physical contact patches on this
    # tessellation. Reuse only inside this project/run with unchanged tolerance.
    world = plan.world if plan.world is not None and plan.world.geoms is geoms and plan.world.tol == tol else None
    physics = Physics(geoms, tags, plan.contacts, plan.interferences, names,
                      points=world.memo.points if world is not None else None)
    scene = Scene(geoms, tol)
    if world is not None:
        scene.objs.update(world.objs)
    dirs = {p: d for r in plan.removals for p, d in (getattr(r, "per_part_dir", None) or {}).items()}
    installed: set[str] = set()
    holds = 0
    blocked = 0
    for st in steps:
        mains, fast = _step_parts(st)
        checks: list[str] = st["checks"]
        # 1. равновесие: сразу после установки детали и после затяжки крепежа шага
        before = physics.unsupported(installed | set(mains)) - physics.loose
        after = physics.unsupported(installed | set(mains) | set(fast)) - physics.loose
        new = set(mains) | set(fast)
        if (installed | new) & physics.unverified:
            problem = "Расчёт равновесия не подтверждён: проверьте опору и оснастку"
            st["review"] = "; ".join(filter(None, (st.get("review"), problem)))
        if new & after:
            checks.append(HOLD_AFTER)
        elif new & before:
            checks.append(HOLD)
        holds += bool(new & (before | after))
        if set(mains) & physics.loose:
            checks.append(LOOSE)
        # 2. снизу: деталь подводят против силы тяжести
        if installed and any(p in dirs and dirs[p][2] < -0.9 for p in mains + fast):
            checks.append(BELOW)
        if any(p and len(p) > 2 for p in [*st["partPaths"].values(), *(x for f in st["fasteners"] for x in f["partPaths"].values())]):
            checks.append(BENT)
        installed |= new
        # 3. инструмент и место для него
        tools: list[str] = []
        screws = [p for p in mains + fast if "fastener" in tags.get(p, [])]
        for p in screws:
            t = tool_for(base_name(names[p]))
            if t is None:
                continue
            label = tool_name(*t)
            if label not in tools:
                tools.append(label)
            if t[0] == "key" and p in dirs and not st["review"] and PRELOAD_CHECK not in checks:
                who = scene.key_blocked_by(p, np.asarray(dirs[p], float), t[1], installed)
                if who is not None:
                    st["review"] = f"{NO_ACCESS}: мешает «{base_name(names[who])}»"
                    blocked += 1
        if tools and not st["tool"]:
            st["tool"] = ", ".join(tools)
    return {"hold": holds, "toolBlocked": blocked, "loose": sorted(physics.loose), "fixture": physics.fixture,
            "unverifiedSupportParts": sorted(physics.unverified),
            "validationMode": "sampled-mesh", "continuousCollisionCertified": False,
            "supportModel": "static-equilibrium", "toolAccessModel": "hex-key-envelope"}

