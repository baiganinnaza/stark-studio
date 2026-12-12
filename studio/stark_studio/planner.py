"""Планировщик v0: «сборка через разборку» с проверкой столкновений (FCL).

Повторяем, пока есть детали: ищем детали, которые можно вынуть по прямой без столкновений,
выбираем по правилам (крепёж → верхние → мелкие), вынимаем. Порядок разборки в обратную
сторону = порядок сборки, направление извлечения в обратную сторону = путь установки.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import fcl
import numpy as np

from .geometry import PartGeom, shrink_mesh

AXES = [np.array(v, float) for v in ([0, 0, 1], [1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, -1])]


@dataclass
class Removal:
    part_ids: list[str]
    direction: np.ndarray | None      # мир (мм, Z вверх); None = не вынимается
    distances: dict[str, float]       # на сколько мм вынуть деталь, чтобы она стала свободной
    review: str | None = None         # причина ручной проверки


@dataclass
class PlanResult:
    removals: list[Removal]           # порядок разборки
    interferences: list[tuple[str, str]] = field(default_factory=list)
    contacts: dict[str, set[str]] = field(default_factory=dict)


class CollisionWorld:
    def __init__(self, geoms: dict[str, PartGeom], tol: float):
        self.geoms = geoms
        self.ignore: set[frozenset] = set()
        self.objs = {}
        for pid, g in geoms.items():
            if len(g.faces) == 0:
                continue
            v = shrink_mesh(g.world_vertices, g.faces, tol)
            m = fcl.BVHModel()
            m.beginModel(len(v), len(g.faces))
            m.addSubModel(v.astype(np.float64), g.faces.astype(np.int32))
            m.endModel()
            self.objs[pid] = fcl.CollisionObject(m, fcl.Transform())
        # AABB всех деталей массивами: широкая фаза считается numpy-векторно, а не циклом по парам
        self.ids = list(geoms)
        self.index = {pid: i for i, pid in enumerate(self.ids)}
        self.lo = np.array([geoms[pid].aabb[0] for pid in self.ids], float).reshape(-1, 3)
        self.hi = np.array([geoms[pid].aabb[1] for pid in self.ids], float).reshape(-1, 3)

    def overlapping(self, box: np.ndarray, idx: np.ndarray, eps: float = 0.0) -> np.ndarray:
        """Какие из деталей idx пересекают коробку box (2,3) — как _aabb_overlap, но сразу для всех."""
        if len(idx) == 0:
            return idx
        lo, hi = self.lo[idx], self.hi[idx]
        m = np.all(box[0] < hi - eps, axis=1) & np.all(lo < box[1] - eps, axis=1)
        return idx[m]

    def collide(self, a: str, offset: np.ndarray, b: str) -> bool:
        oa, ob = self.objs.get(a), self.objs.get(b)
        if oa is None or ob is None:
            return False
        oa.setTransform(fcl.Transform(offset.astype(np.float64)))
        req, res = fcl.CollisionRequest(), fcl.CollisionResult()
        hit = fcl.collide(oa, ob, req, res) > 0
        oa.setTransform(fcl.Transform())
        return hit


    def distance(self, a: str, b: str) -> float:
        oa, ob = self.objs.get(a), self.objs.get(b)
        if oa is None or ob is None:
            return float("inf")
        req, res = fcl.DistanceRequest(), fcl.DistanceResult()
        return float(fcl.distance(oa, ob, req, res))


def contact_graph(world: "CollisionWorld", gap: float) -> dict[str, set[str]]:
    """Какие детали касаются друг друга (расстояние между сетками ≤ gap мм)."""
    ids = world.ids
    adj = {a: set() for a in ids}
    pad = np.array([[-gap] * 3, [gap] * 3])
    for i, a in enumerate(ids):
        near = world.overlapping(world.geoms[a].aabb + pad, np.arange(i + 1, len(ids)))
        for j in near:
            b = ids[j]
            if world.distance(a, b) <= gap:
                adj[a].add(b)
                adj[b].add(a)
    return adj


def _aabb_overlap(a: np.ndarray, b: np.ndarray, eps: float = 0.0) -> bool:
    return bool(np.all(a[0] < b[1] - eps) and np.all(b[0] < a[1] - eps))


def _escape_distance(ga: PartGeom, lo: np.ndarray, hi: np.ndarray, d: np.ndarray, margin: float) -> float:
    """Насколько сдвинуть деталь по d, чтобы её AABB ушёл от AABB деталей (lo, hi) — массивы (k,3)."""
    if len(lo) == 0:
        return margin
    a_min = float(np.dot(np.where(d > 0, ga.aabb[0], ga.aabb[1]), d))
    b_max = np.where(d > 0, hi, lo) @ d
    return max(float(b_max.max()) - a_min, 0.0) + margin


NEAR_PAD = 1.0  # мм: детали ближе этого к габариту детали считаются «соседями», от которых её надо увести


def _corridor(world: "CollisionWorld", pid: str, rest: np.ndarray, d: np.ndarray, margin: float) -> float:
    """Дистанция извлечения: увести деталь по d, пока её AABB не выйдет из AABB соседей (кто её касается
    или охватывает), плюс запас.

    Раньше деталь надо было увести за габарит ВСЕХ деталей на пути. В большой сборке (несколько модулей
    на плите) болт, который выкручивается вбок, «проезжал» сквозь соседний модуль в 100 мм от него
    и считался заблокированным, поэтому порядок шагов ломался (болты ставились раньше корпуса).
    Столкновения по самому пути по-прежнему проверяются со всеми деталями.
    """
    ga = world.geoms[pid]
    near = world.overlapping(ga.aabb + np.array([[-NEAR_PAD] * 3, [NEAR_PAD] * 3]), rest)
    return _escape_distance(ga, world.lo[near], world.hi[near], d, margin)


def removable(world: CollisionWorld, pid: str, remaining: list[str], d: np.ndarray,
              margin: float = 5.0, blocker: list | None = None, full: bool = False) -> float | None:
    """Возвращает дистанцию извлечения (мм) или None, если по направлению d деталь упирается.

    blocker (список) получает деталь, в которую упёрлись: пока она на месте, ответ не изменится.
    full: увести за габарит всех remaining, а не только соседей.
    """
    ga = world.geoms[pid]
    rest = np.array([world.index[o] for o in remaining if o != pid], dtype=np.int64)
    if len(rest) == 0:
        return margin
    dist = _escape_distance(ga, world.lo[rest], world.hi[rest], d, margin) if full else _corridor(world, pid, rest, d, margin)
    # широкая фаза: кто вообще попадает в заметаемый объём
    swept = np.array([np.minimum(ga.aabb[0], ga.aabb[0] + d * dist), np.maximum(ga.aabb[1], ga.aabb[1] + d * dist)])
    # пары, которые пересекаются уже в собранном виде (зацепление шестерён, запрессовка, неточный CAD),
    # между собой не проверяем: иначе ни одну из них нельзя снять. Такие шаги помечаются «проверить».
    cand = world.overlapping(swept, rest, 1e-6)
    if world.ignore and len(cand):
        cand = np.array([j for j in cand if frozenset((pid, world.ids[j])) not in world.ignore], dtype=np.int64)
    if len(cand) == 0:
        return dist
    thin = min(float(np.min(ga.extents)), float(np.min(world.hi[cand] - world.lo[cand])))
    step = float(np.clip(thin / 3.0, 0.5, 10.0))
    n = int(np.ceil(dist / step))
    if n > 600:
        n, step = 600, dist / 600
    for i in range(1, n + 1):
        off = d * (i * step)
        for j in world.overlapping(ga.aabb + off, cand):
            o = world.ids[j]
            if world.collide(pid, off, o):
                if blocker is not None:
                    blocker.append(o)
                return None
    return dist


GROUP_REVIEW = "узел: собрать заранее, ставится целиком"


def _blocked(world: CollisionWorld, a: str, b: str, d: np.ndarray) -> bool:
    """Мешает ли b детали a уйти по d (ребро a→b графа блокировки по направлению d).

    Дистанция полная: узел уводится за габарит всего, что снаружи, поэтому мешает и далёкая b на пути.
    """
    return removable(world, a, [a, b], d, full=True) is None


def free_group(world: CollisionWorld, remaining: list[str], dirs_for, up: np.ndarray
               ) -> tuple[list[str], np.ndarray, dict[str, float]] | None:
    """Наименьшая группа деталей, которая выходит по прямой целиком, когда по одной не выходит никто.

    Граф блокировки по направлению d (Wilson & Latombe, 1994): ребро a→b, если b мешает a уйти по d.
    Группа = a и всё, до чего из a можно дойти по рёбрам: снаружи её ничто не держит, значит она
    выходит по d как одно целое. В сборке это узел, который собирают отдельно и ставят целиком
    (например, стержни с зажимами, которые защёлкиваются в раму).
    """
    limit = max(2, len(remaining) // 2)  # больше половины оставшегося — это уже не узел, а основание
    best = None
    cache: dict[tuple, bool] = {}  # рёбра графа общие для всех стартовых деталей

    def blocked(x, y, d):
        k = (x, y, tuple(np.round(d, 3)))
        if k not in cache:
            cache[k] = _blocked(world, x, y, d)
        return cache[k]

    for p in remaining:
        for d in dirs_for(p):
            if d @ up < -0.99:
                continue  # вниз сквозь стол узлы не вынимаем
            group, frontier = {p}, [p]
            while frontier and group is not None:
                x = frontier.pop()
                for y in remaining:
                    if y not in group and blocked(x, y, d):
                        group.add(y)
                        frontier.append(y)
                        if len(group) > limit:
                            group = None
                            break
            if group is None or len(group) < 2:
                continue
            top = max(float(world.geoms[g].aabb[1] @ up) for g in group)
            key = (len(group), -round(top, 1))
            if best is None or key < best[0]:
                best = (key, sorted(group), d)
    if best is None:
        return None
    _, group, d = best
    # узел уводим за габарит всего, что осталось снаружи: путь узла целиком на столкновения не проверяется
    outside = np.array([world.index[o] for o in remaining if o not in group], dtype=np.int64)
    dists = {g: _escape_distance(world.geoms[g], world.lo[outside], world.hi[outside], d, 5.0) for g in group}
    dist = max(dists.values())
    return group, d, {g: dist for g in group}


def symmetry_axis(g: PartGeom) -> np.ndarray | None:
    """Ось вращательной симметрии (болт, гайка, шайба): главная ось инерции с «непохожим» моментом."""
    import trimesh
    try:
        m = trimesh.Trimesh(g.world_vertices, g.faces, process=False)
        c, v = m.principal_inertia_components, m.principal_inertia_vectors
        if not np.all(np.isfinite(c)) or np.max(np.abs(c)) == 0:
            raise ValueError
        best, gap = None, 0.0
        for i in range(3):
            j, k = [x for x in range(3) if x != i]
            if abs(c[j] - c[k]) < 0.1 * max(abs(c[j]), 1e-9):
                g_ = min(abs(c[i] - c[j]), abs(c[i] - c[k])) / max(abs(c).max(), 1e-9)
                if g_ > gap:
                    best, gap = v[i], g_
        if best is not None and gap > 0.02:
            a = np.asarray(best, float)
            # прилипаем к мировой оси, если почти совпадает
            k = np.argmax(np.abs(a))
            if abs(a[k]) > 0.99:
                a = np.eye(3)[k] * np.sign(a[k])
            return a / np.linalg.norm(a)
    except Exception:
        pass
    # запасной путь по габаритам: две стороны почти равны (шестигранник: до 1.16 раза), третья отличается
    e = np.asarray(g.extents, float)
    for i in range(3):
        j, k = [x for x in range(3) if x != i]
        lo, hi = sorted((e[j], e[k]))
        if hi <= 1.3 * lo and (e[i] > 1.5 * hi or e[i] < 0.6 * lo):
            return np.eye(3)[i]
    return None


def _shape_signature(g: PartGeom) -> tuple:
    return (len(g.faces), tuple(np.round(np.sort(g.extents), 1)), round(g.volume, 0))


def plan(geoms: dict[str, PartGeom], tags: dict[str, list[str]], local_dirs: dict[str, list[np.ndarray]] | None = None,
         tol: float = 0.15, up=np.array([0, 0, 1.0])) -> PlanResult:
    world = CollisionWorld(geoms, tol)
    remaining = [pid for pid in geoms]
    result = PlanResult(removals=[])

    # интерференции в исходной модели (запрессовка, ошибки CAD)
    for i, a in enumerate(world.ids):
        for j in world.overlapping(geoms[a].aabb, np.arange(i + 1, len(world.ids))):
            b = world.ids[j]
            if world.collide(a, np.zeros(3), b):
                result.interferences.append((a, b))
    interfering = {x for pair in result.interferences for x in pair}
    world.ignore = {frozenset(p) for p in result.interferences}

    sig = {pid: _shape_signature(g) for pid, g in geoms.items()}

    # граф касаний: после снятия детали остальные не должны «висеть в воздухе»
    # (в порядке сборки каждая деталь опирается на уже установленные)
    adj = contact_graph(world, gap=2 * tol + 0.5)
    result.contacts = adj

    def stays_connected(removed: set[str], rest: list[str]) -> bool:
        nodes = [r for r in rest if r not in removed and "fastener" not in tags.get(r, [])]
        if len(nodes) <= 1:
            return True
        seen, stack = {nodes[0]}, [nodes[0]]
        allowed = set(nodes)
        while stack:
            x = stack.pop()
            for y in adj[x]:
                if y in allowed and y not in seen:
                    seen.add(y)
                    stack.append(y)
        return len(seen) == len(nodes)

    sym = {pid: symmetry_axis(geoms[pid]) for pid in geoms if "fastener" in tags.get(pid, [])}

    dirs_cache: dict[str, list[np.ndarray]] = {}

    def dirs_for(pid):
        if pid not in dirs_cache:
            dirs_cache[pid] = _dirs_for(pid)
        return dirs_cache[pid]

    def _dirs_for(pid):
        ds = list(AXES)
        if pid in sym and sym[pid] is not None:
            # крепёж снимается вдоль своей оси (болт вверх из отверстия, гайка с болта)
            a = sym[pid]
            pair = [a, -a] if a @ up >= 0 else [-a, a]
            ds = pair + [x for x in ds if all(np.linalg.norm(x - y) > 1e-3 for y in pair)]
        for v in (local_dirs or {}).get(pid, []):
            v = v / (np.linalg.norm(v) + 1e-12)
            for s in (v, -v):
                if all(np.linalg.norm(s - x) > 1e-3 for x in ds):
                    ds.insert(len(ds) - 1, s)  # перед -Z: вниз (в стол) в последнюю очередь
        return ds

    # Кэш «деталь упирается в X по направлению d»: пока X на месте, проверять заново незачем
    # (детали только убираются, путь может лишь освободиться). Без кэша на 400 деталях
    # одни и те же столкновения пересчитывались сотни раз.
    blocked_by: dict[tuple[str, tuple], str] = {}
    remaining_set = set(remaining)

    def try_remove(pid, d):
        key = (pid, tuple(np.round(d, 6)))
        b = blocked_by.get(key)
        if b is not None and b in remaining_set:
            return None
        hit: list[str] = []
        dist = removable(world, pid, remaining, d, blocker=hit)
        if dist is None and hit:
            blocked_by[key] = hit[0]
        return dist

    while remaining:
        free: dict[str, tuple[np.ndarray, float]] = {}
        for pid in remaining:
            for d in dirs_for(pid):
                if len(remaining) > 1 and d @ up < -0.99 and pid not in sym:
                    # вниз сквозь стол можно только крепежу (гайки снизу) или если больше никак
                    continue
                dist = try_remove(pid, d)
                if dist is not None:
                    free[pid] = (d, dist)
                    break
        if not free:
            # пробуем «вниз», потом сдаёмся и помечаем на ручную проверку
            for pid in remaining:
                dist = try_remove(pid, -up)
                if dist is not None:
                    free[pid] = (-up, dist)
        if not free:
            # по одной не выходит никто: ищем узел, который выходит целиком (граф блокировки)
            grp = free_group(world, remaining, dirs_for, up)
            if grp is not None:
                members, d, dists = grp
                rev = "интерференция в CAD" if any(p in interfering for p in members) else GROUP_REVIEW
                result.removals.append(Removal(members, d, dists, review=rev))
                result.removals[-1].per_part_dir = {p: d for p in members}  # type: ignore[attr-defined]
                result.removals[-1].group = True  # type: ignore[attr-defined]
                for p in members:
                    remaining.remove(p)
                    remaining_set.discard(p)  # иначе кэш blocked_by считает ушедший узел препятствием
                continue
            top = max(remaining, key=lambda p: geoms[p].aabb[1] @ up)
            reason = "интерференция в CAD" if top in interfering else "не вынимается по прямой"
            result.removals.append(Removal([top], None, {top: 0.0}, review=reason))
            remaining.remove(top)
            remaining_set.discard(top)
            continue

        def encloses(pid):
            # корпус, внутри которого ещё есть детали: снимаем позже, ставим раньше содержимого
            box = geoms[pid].aabb
            for o in remaining:
                if o == pid or "fastener" in tags.get(o, []) or geoms[o].volume >= geoms[pid].volume:
                    continue
                ob = geoms[o].aabb
                if np.all(ob[0] >= box[0] - 0.5) and np.all(ob[1] <= box[1] + 0.5):
                    return True
            return False

        def score(pid):
            g = geoms[pid]
            fast = "fastener" in tags.get(pid, [])
            e = np.sort(g.extents)
            elongated = e[2] >= 1.8 * e[1]
            # сначала гайки/шайбы, потом болты (резьбу планировщик не видит), потом детали
            return (0 if fast else 1, (1 if elongated else 0) if fast else 0,
                    0 if stays_connected({pid}, remaining) else 1,
                    1 if encloses(pid) else 0,
                    -round(float(g.aabb[1] @ up), 1), g.volume)

        best = min(free, key=score)
        d_best = free[best][0]
        def local(pid, d):
            axes = (local_dirs or {}).get(pid)
            if not axes:
                return np.round(d, 2)
            return np.round(np.array([a / (np.linalg.norm(a) + 1e-12) @ d for a in axes]), 2)

        group = [best]
        for pid, (d, dist) in free.items():
            if pid == best or sig[pid] != sig[best]:
                continue
            # одинаковые детали в один шаг, если снимаются в одну сторону (в мире или в своей системе координат)
            # (зеркальные детали: противоположные направления в мире, одинаковые в своей системе)
            same_dir = np.allclose(np.round(d, 2), np.round(d_best, 2)) or (
                np.allclose(np.round(d, 2), -np.round(d_best, 2)) and np.allclose(local(pid, d), local(best, d_best)))
            if same_dir:
                group.append(pid)
        group.sort()
        dists = {pid: free[pid][1] for pid in group}
        rev = None
        if any(p in interfering for p in group):
            rev = "интерференция в CAD"
        result.removals.append(Removal(group, d_best if len({tuple(np.round(free[p][0], 3)) for p in group}) == 1 else None,
                                       dists, review=rev))
        # направления каждой детали сохраняем отдельно
        result.removals[-1].per_part_dir = {p: free[p][0] for p in group}  # type: ignore[attr-defined]
        for p in group:
            remaining.remove(p)
            remaining_set.discard(p)
    return result
