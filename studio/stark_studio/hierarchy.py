"""Иерархическое планирование по дереву CAD: подсборка ставится одним узлом, если так план лучше.

Покупные изделия (сервопривод, мотор, камера) приходят в CAD подсборкой из многих тел, часто
пересекающихся между собой. Плоский план пытается разобрать их на части, и половина шагов уходит
на «проверить». Подсборки в CAD при этом не всегда совпадают с реальными узлами (в AS1 болт и гайка
лежат в одной подсборке, а между ними плита), поэтому объединение не обязательное, а проверяемое:
строим план с подсборкой как одной деталью и оставляем объединение, только если шагов «проверить»
стало меньше («генерируй и проверяй»). Сам цикл планировщика (planner.plan) не меняется.
"""
from __future__ import annotations

import numpy as np

from .cad_import import CadAssembly
from .geometry import PartGeom
from .planner import Memo, PlanResult, Removal, plan
from .steps import base_name, renumber

FORCED = "не вынимается по прямой"


def candidate_units(asm: CadAssembly) -> dict[tuple[str, ...], tuple[str, list[str]]]:
    """Экземпляры подсборок любого уровня: ключ = префикс PartInstance.units, значение = (имя, детали)."""
    n = len(asm.parts)
    out: dict[tuple[str, ...], tuple[str, list[str]]] = {}
    for p in asm.parts:
        for k in range(1, len(p.units)):  # последний элемент units = сама деталь
            name = p.path[k] if k < len(p.path) else ""
            out.setdefault(tuple(p.units[:k]), (name, []))[1].append(p.id)
    # подсборка из одной детали ничего не меняет, подсборка из всех = вся сборка
    return {k: v for k, v in out.items() if 2 <= len(v[1]) < n}


def _merge(geoms: dict[str, PartGeom], members: list[str], uid: str) -> PartGeom:
    gs = [geoms[m] for m in members]
    verts, faces, off = [], [], 0
    for g in gs:
        verts.append(g.world_vertices)
        faces.append(np.asarray(g.faces).reshape(-1, 3) + off)
        off += len(g.world_vertices)
    aabb = np.array([np.min([g.aabb[0] for g in gs], axis=0), np.max([g.aabb[1] for g in gs], axis=0)])
    return PartGeom(id=uid, world_vertices=np.vstack(verts), faces=np.vstack(faces).astype(np.int64),
                    aabb=aabb, volume=float(sum(g.volume for g in gs)), extents=aabb[1] - aabb[0],
                    com=np.average([g.center for g in gs], axis=0, weights=[max(g.volume, 1e-6) for g in gs]))


def _expand(pr: PlanResult, units: dict[str, list[str]]) -> PlanResult:
    """Вернуть план к исходным деталям: узел U превращается в список его деталей."""
    def ex(ids):
        return [m for i in ids for m in units.get(i, [i])]

    removals = []
    for r in pr.removals:
        nr = Removal(ex(r.part_ids), r.direction,
                     {m: r.distances[i] for i in r.part_ids for m in units.get(i, [i])}, review=r.review)
        ppd = getattr(r, "per_part_dir", None)
        if ppd is not None:
            nr.per_part_dir = {m: ppd[i] for i in r.part_ids if i in ppd for m in units.get(i, [i])}  # type: ignore[attr-defined]
        way = getattr(r, "per_part_path", None)
        if way:
            nr.per_part_path = {m: way[i] for i in r.part_ids if i in way for m in units.get(i, [i])}  # type: ignore[attr-defined]
        if getattr(r, "group", False):
            nr.group = True  # type: ignore[attr-defined]
        if getattr(r, "preload", False):
            nr.preload = True  # type: ignore[attr-defined]
        removals.append(nr)
    interferences = [(units.get(a, [a])[0], units.get(b, [b])[0]) for a, b in pr.interferences]
    contacts: dict[str, set[str]] = {}
    for k, vs in pr.contacts.items():
        around = set(ex(vs))
        for m in units.get(k, [k]):
            contacts[m] = around | (set(units[k]) - {m} if k in units else set())
    return PlanResult(removals, interferences, contacts)


def plan_with_units(geoms, tags, local_dirs, tol, units: dict[str, list[str]], names=None, memo=None) -> PlanResult:
    """План, в котором каждая подсборка из units — одна жёсткая деталь."""
    member_of = {m: uid for uid, ms in units.items() for m in ms}
    g2: dict[str, PartGeom] = {}
    t2: dict[str, list[str]] = {}
    ld2: dict[str, list] = {}
    for pid, g in geoms.items():  # порядок как в исходной сборке: от него зависит выбор при равенстве
        uid = member_of.get(pid)
        if uid is None:
            g2[pid], t2[pid], ld2[pid] = g, tags.get(pid, []), (local_dirs or {}).get(pid, [])
        elif uid not in g2:
            ms = units[uid]
            g2[uid] = _merge(geoms, ms, uid)
            t2[uid] = []  # узел целиком не крепёж, даже если внутри есть винт
            big = max(ms, key=lambda m: geoms[m].volume)
            ld2[uid] = (local_dirs or {}).get(big, [])
    return _expand(plan(g2, t2, local_dirs=ld2, tol=tol, names=names, memo=memo), units)


def score(pr: PlanResult) -> tuple[int, int]:
    """Чем меньше, тем лучше: (сколько деталей вынуто силой, сколько шагов «проверить»)."""
    return (sum(1 for r in pr.removals if r.review == FORCED), sum(1 for r in pr.removals if r.review))


def plan_hierarchical(asm: CadAssembly, geoms, tags, local_dirs, tol: float = 0.15
                      ) -> tuple[PlanResult, dict[str, tuple[str, list[str]]]]:
    """Плоский план, затем по очереди пробуем подсборки с проблемными шагами как один узел.

    Возвращает (план, принятые узлы {uid: (имя подсборки, детали)}).
    """
    memo = Memo()  # общая геометрия всех прогонов: сетки, касания и рёбра блокировки считаются один раз
    names = {p.id: p.name for p in asm.parts}
    best = plan(geoms, tags, local_dirs=local_dirs, tol=tol, names=names, memo=memo)
    original_world = best.world
    exact_contacts = best.contacts  # do not turn unit adjacency into false part-to-part contacts
    overlaps = best.interferences  # пары настоящих деталей: в планах с узлами вместо них стоят узлы
    if score(best) == (0, 0):
        return best, {}
    cands = candidate_units(asm)
    accepted: dict[str, tuple[str, list[str]]] = {}
    taken: set[str] = set()
    # снаружи внутрь: сначала подсборки верхнего уровня, среди них крупные
    for key in sorted(cands, key=lambda k: (len(k), -len(cands[k][1]))):
        name, ms = cands[key]
        if taken & set(ms):
            continue
        flagged = {p for r in best.removals if r.review for p in r.part_ids}
        if not flagged & set(ms):
            continue  # подсборка и так планируется без проблем
        uid = f"U:{ms[0]}:{len(ms)}"  # уникален для состава: по id живёт кэш Memo
        trial = {u: v[1] for u, v in accepted.items()} | {uid: ms}
        pr = plan_with_units(geoms, tags, local_dirs, tol, trial, names, memo)
        if score(pr) < score(best):
            best = pr
            accepted[uid] = (name, ms)
            taken |= set(ms)
    best.world = original_world
    best.contacts = exact_contacts
    best.interferences = overlaps
    return best, accepted


def label_units(steps: list[dict], units: dict[str, tuple[str, list[str]]], names: dict[str, str]) -> None:
    """Шагу, который ставит узел целиком, дать имя подсборки (поле unit только в project.json, в .stark не идёт)."""
    if not units:
        return
    for st in steps:
        parts = set(st["parts"])
        for uname, ms in units.values():
            if set(ms) <= parts:
                st["unit"] = base_name(uname) or "узел"
                check = "Подтвердите, что узел поставляется или собирается заранее: внутренние шаги не проверены"
                st["review"] = "; ".join(filter(None, (st.get("review"), check)))
                break
    renumber(steps, names)  # пересчитать автозаголовки с учётом узлов
