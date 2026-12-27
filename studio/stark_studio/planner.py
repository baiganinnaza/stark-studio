"""Планировщик v1: «сборка через разборку» с проверкой столкновений (FCL) и равновесия (physics.py).

Повторяем, пока есть детали: ищем детали, которые можно вынуть по прямой без столкновений,
выбираем по правилам (крепёж → остальное не падает → верхние → мелкие), вынимаем. Порядок разборки
в обратную сторону = порядок сборки, направление извлечения в обратную сторону = путь установки.
В конце крепёж ставится сразу за деталью, которую он держит, если к нему ещё есть путь.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import fcl
import numpy as np

from .geometry import PartGeom, relative_key, shrink_mesh
from .physics import Physics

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
    world: CollisionWorld | None = field(default=None, repr=False, compare=False)


class Memo:
    """Геометрия, которая не меняется между прогонами плана одной сборки (hierarchy пробует узлы много раз).

    Ключи — id деталей; у объединённых узлов id уникален для состава, поэтому записи не путаются.
    """

    def __init__(self):
        self.models: dict[tuple, object] = {}  # immutable local-coordinate FCL mesh per CAD definition
        self.origins: dict[str, np.ndarray] = {}
        self.objs: dict[str, object] = {}
        self.hit: dict[tuple, bool] = {}                  # пересекаются ли в собранном виде
        self.near: dict[tuple, bool] = {}                 # касаются ли
        self.rel: dict[tuple[str, str], tuple | None] = {}  # взаимная поза пары
        self.sweeps: dict[tuple, tuple | None] = {}       # уже проверенные пути, в том числе у копий модуля
        self.edges: dict[tuple, bool] = {}                # (x, y, d): мешает ли y узлу с x уйти по d
        self.sym: dict[str, np.ndarray | None] = {}
        self.points: dict[tuple[str, str], tuple] = {}    # точки касания для physics


class CollisionWorld:
    def __init__(self, geoms: dict[str, PartGeom], tol: float, memo: Memo | None = None):
        self.geoms, self.tol = geoms, tol
        self.memo = memo or Memo()
        self.ignore: set[frozenset] = set()
        self.objs = {}
        for pid, g in geoms.items():
            if len(g.faces) == 0:
                continue
            if pid in self.memo.objs:
                self.objs[pid] = self.memo.objs[pid]
                continue
            # A rigid STEP definition has one tessellation. Instances need independent
            # transforms, not independent normal calculations and BVH trees. Non-rigid
            # or reflected transforms use the original world-space mesh.
            pose = g.pose
            rigid = (g.shape is not None and pose is not None
                     and np.allclose(pose[:3, :3].T @ pose[:3, :3], np.eye(3), rtol=0, atol=1e-9)
                     and np.linalg.det(pose[:3, :3]) > 0)
            rot, origin = (pose[:3, :3], pose[:3, 3]) if rigid else (np.eye(3), np.zeros(3))
            key = (g.shape, tol) if rigid else None
            m = self.memo.models.get(key)
            if m is None:
                v = (g.world_vertices - origin) @ rot if rigid else g.world_vertices
                v = shrink_mesh(v, g.faces, tol)
                m = fcl.BVHModel()
                m.beginModel(len(g.faces), len(v))
                m.addSubModel(v.astype(np.float64), g.faces.astype(np.int32))
                m.endModel()
                if key is not None:
                    self.memo.models[key] = m
            self.memo.origins[pid] = np.array(origin, dtype=np.float64)
            self.objs[pid] = self.memo.objs[pid] = fcl.CollisionObject(m, fcl.Transform(rot, origin))
        # AABB всех деталей массивами: широкая фаза считается numpy-векторно, а не циклом по парам
        self.ids = list(geoms)
        self.index = {pid: i for i, pid in enumerate(self.ids)}
        self.lo = np.array([geoms[pid].aabb[0] for pid in self.ids], float).reshape(-1, 3)
        self.hi = np.array([geoms[pid].aabb[1] for pid in self.ids], float).reshape(-1, 3)

    def rel(self, a: str, b: str) -> tuple | None:
        k = (a, b)
        if k not in self.memo.rel:
            self.memo.rel[k] = relative_key(self.geoms[a], self.geoms[b])
        return self.memo.rel[k]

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
        origin = self.memo.origins[a]
        oa.setTranslation(origin + offset)
        req, res = fcl.CollisionRequest(), fcl.CollisionResult()
        try:
            return fcl.collide(oa, ob, req, res) > 0
        finally:
            oa.setTranslation(origin)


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
            k = world.rel(a, b) or (a, b)
            if k not in world.memo.near:
                world.memo.near[k] = world.distance(a, b) <= gap
            if world.memo.near[k]:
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
    o = sweep(world, pid, cand, d, dist)
    if o is None:
        return dist
    if blocker is not None:
        blocker.append(o)
    return None


MAX_PAIR_PROBES = 16_384
FINE_MM = 1.0  # шаг окончательной проверки пути


def sweep(world: CollisionWorld, pid: str, cand: np.ndarray, d: np.ndarray, dist: float,
          start: np.ndarray | None = None) -> str | None:
    """Провести деталь по d на dist мм мимо деталей cand (индексы). Возвращает блокирующую деталь либо деталь, для которой исчерпан бюджет проверки.

    Проверяем середину, концы и сетку внутри интервала пересечения габаритов каждой пары.
    Это дискретная проверка треугольных сеток, не доказательство непрерывного движения.
    start: откуда начинать (смещение от собранного положения) — для второго отрезка пути с поворотом.
    """
    if not len(cand):
        return None
    ga = world.geoms[pid]
    at = np.zeros(3) if start is None else start
    # Clip each pair to the exact time interval in which both AABBs overlap.
    # Avoid both endpoint overshoot and a global (distance x part count) matrix.
    lo, hi = world.lo[cand], world.hi[cand]
    entry = np.zeros(len(cand))
    leave = np.full(len(cand), float(dist))
    offset_box = ga.aabb + at
    for axis, speed in enumerate(d):
        if speed == 0:
            outside = (lo[:, axis] >= offset_box[1, axis]) | (hi[:, axis] <= offset_box[0, axis])
            leave[outside] = -1
        else:
            t0 = (lo[:, axis] - offset_box[1, axis]) / speed
            t1 = (hi[:, axis] - offset_box[0, axis]) / speed
            entry = np.maximum(entry, np.minimum(t0, t1))
            leave = np.minimum(leave, np.maximum(t0, t1))
    keep = leave > entry
    if not np.any(keep):
        return None
    cand, entry, leave = cand[keep], entry[keep], leave[keep]
    near = {world.rel(pid, world.ids[j]): world.ids[j] for j in cand}
    key = None
    if None not in near and ga.pose is not None:
        local = tuple(np.round(d @ ga.pose[:3, :3], 8) + 0.0)
        key = (ga.shape, local, round(dist, 8), tuple(np.round(at @ ga.pose[:3, :3], 8) + 0.0), tuple(sorted(near)))
        if key in world.memo.sweeps:
            hit = world.memo.sweeps[key]
            return near[hit] if hit is not None else None
    found = None
    # Keep probes bounded even for an accidentally kilometre-sized STEP model.
    # An interval above budget is NOT accepted as clear.
    for j, t0, t1 in zip(cand, entry, leave):
        other = world.ids[j]
        width = t1 - t0
        mid = t0 + 0.5 * width
        thin = min(float(min(ga.extents)), float(min(world.hi[j] - world.lo[j])))
        spacing = min(FINE_MM, max(thin / 3, 0.05))
        if width > spacing * MAX_PAIR_PROBES or world.collide(pid, at + d * mid, other):
            found = other
            break
        intervals = max(1, int(np.ceil(width / spacing)))
        # Test exact endpoints, never a point beyond the requested segment.
        if any(world.collide(pid, at + d * t, other)
               for t in np.linspace(t0, t1, intervals + 1) if t > 0 and t != mid):
            found = other
            break
    if key is not None:
        world.memo.sweeps[key] = world.rel(pid, found) if found else None
    return found


def bent_path(world: CollisionWorld, pid: str, remaining: list[str], dirs: list[np.ndarray], up: np.ndarray,
              hits: set[str]) -> list[np.ndarray] | None:
    """Путь из двух отрезков: «приподнять и вывести вбок», когда по прямой деталь не выходит.

    Возвращает смещения от собранного положения [поворот, конец] или None. В hits попадают все, в кого
    упёрлись: пока ни одна из этих деталей не ушла, искать заново бесполезно.
    """
    g = world.geoms[pid]
    rest = np.array([world.index[o] for o in remaining if o != pid and frozenset((pid, o)) not in world.ignore], dtype=np.int64)
    pad = np.array([[-NEAR_PAD] * 3, [NEAR_PAD] * 3])
    around = world.overlapping(g.aabb + pad, rest)

    def leg(start, d, dist):
        a = g.aabb + start
        end = d * dist
        cand = world.overlapping(np.array([a[0] + np.minimum(end, 0), a[1] + np.maximum(end, 0)]), rest, 1e-6)
        hit = sweep(world, pid, cand, d, dist, start) if len(cand) else None
        if hit is not None:
            hits.add(hit)
        return hit is None

    for d1 in dirs:
        if d1 @ up < -0.99:
            continue
        # на сколько можно сдвинуть по d1: удвоение, затем деление пополам
        free, bad = 0.0, None
        x = BEND_MM
        reach = float(np.abs(d1) @ g.extents) + 2 * BEND_MM
        while bad is None and free < reach:
            if leg(np.zeros(3), d1, x):
                free, x = x, 2 * x
            else:
                bad = x
        while bad is not None and free and bad - free > BEND_MM / 2:
            x = (free + bad) / 2
            free, bad = (x, bad) if leg(np.zeros(3), d1, x) else (free, x)
        if not free:
            continue
        for t in np.unique(np.round(np.linspace(min(BEND_MM, free), free, 6), 2)):  # сначала самый короткий подъём
            start = d1 * t
            near = np.union1d(around, world.overlapping(g.aabb + start + pad, rest))
            for d2 in dirs:
                if abs(d1 @ d2) > 0.5 or d2 @ up < -0.99:
                    continue
                dist = _escape_distance(g, world.lo[near], world.hi[near], d2, 5.0) - min(float(start @ d2), 0.0)
                if leg(start, d2, dist):
                    return [start, start + d2 * dist]
    return None


BEND_MM = 2.0  # с такого сдвига начинаем искать, где повернуть
BOLTED = "деталь держит крепёж, который стоит раньше неё"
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
    alive = np.zeros(len(world.ids), bool)
    alive[[world.index[p] for p in remaining]] = True
    edges = world.memo.edges  # ребро зависит только от пары деталей, поэтому живёт весь план и все его прогоны
    rows: dict[tuple, list[str]] = {}

    def row(x, d, dk):
        """Кто из оставшихся задет габаритом x на пути по d: только эти пары проверяет FCL."""
        k = (x, dk)
        if k not in rows:
            g = world.geoms[x]
            a_min = float(np.where(d > 0, g.aabb[0], g.aabb[1]) @ d)
            dist = np.maximum(np.where(d > 0, world.hi, world.lo) @ d - a_min, 0.0) + 5.0
            end = d[None] * dist[:, None]
            lo, hi = g.aabb[0] + np.minimum(end, 0), g.aabb[1] + np.maximum(end, 0)
            m = alive & np.all(lo < world.hi - 1e-6, axis=1) & np.all(world.lo < hi - 1e-6, axis=1)
            m[world.index[x]] = False
            rows[k] = [world.ids[j] for j in np.nonzero(m)[0]]
        return rows[k]

    def blocked(x, y, d, dk):
        k = (x, y, dk)
        if k not in edges:
            edges[k] = _blocked(world, x, y, d)
        return edges[k]

    for p in remaining:
        for d in dirs_for(p):
            if d @ up < -0.99:
                continue  # вниз сквозь стол узлы не вынимаем
            dk = tuple(np.round(d, 3))
            cap = min(limit, best[0][0]) if best else limit  # группа больше найденной уже не нужна
            group, frontier = {p}, [p]
            while frontier and group is not None:
                x = frontier.pop()
                for y in row(x, d, dk):
                    if y not in group and blocked(x, y, d, dk):
                        group.add(y)
                        frontier.append(y)
                        if len(group) > cap:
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


HOLD_TRIES = 8  # сколько лучших кандидатов проверить на равновесие, прежде чем выбрать наименее плохого


def _cut_vertices(nodes: list[str], adj: dict[str, set[str]]) -> set[str]:
    """Точки сочленения графа касаний (Тарьян): детали, без которых остальное распадается на куски."""
    allowed = set(nodes)
    num: dict[str, int] = {}
    low: dict[str, int] = {}
    cut: set[str] = set()
    for r in nodes:
        if r in num:
            continue
        num[r] = low[r] = len(num)
        kids = 0
        stack = [(r, None, iter(adj[r]))]
        while stack:
            x, parent, it = stack[-1]
            for y in it:
                if y not in allowed or y == parent:
                    continue
                if y in num:
                    low[x] = min(low[x], num[y])
                else:
                    num[y] = low[y] = len(num)
                    kids += x == r
                    stack.append((y, x, iter(adj[y])))
                    break
            else:
                stack.pop()
                if parent is not None:
                    low[parent] = min(low[parent], low[x])
                    if parent != r and low[x] >= num[parent]:
                        cut.add(parent)
        if kids > 1:
            cut.add(r)
    return cut


def plan(geoms: dict[str, PartGeom], tags: dict[str, list[str]], local_dirs: dict[str, list[np.ndarray]] | None = None,
         tol: float = 0.15, up=np.array([0, 0, 1.0]), names: dict[str, str] | None = None,
         memo: Memo | None = None) -> PlanResult:
    empty = [p for p, g in geoms.items() if not len(g.faces)]
    if not geoms or empty:
        raise ValueError("Нельзя проверить траекторию: нет граней " + ", ".join(empty[:8]))
    if not np.isfinite(tol) or tol < 0:
        raise ValueError("Допуск коллизий должен быть конечным и неотрицательным")
    world = CollisionWorld(geoms, tol, memo)
    memo = world.memo
    remaining = [pid for pid in geoms]
    result = PlanResult(removals=[], world=world)
    fast = {pid for pid in geoms if "fastener" in tags.get(pid, [])}

    # интерференции в исходной модели (запрессовка, ошибки CAD)
    for i, a in enumerate(world.ids):
        for j in world.overlapping(geoms[a].aabb, np.arange(i + 1, len(world.ids))):
            b = world.ids[j]
            k = world.rel(a, b) or (a, b)
            if k not in memo.hit:
                memo.hit[k] = world.collide(a, np.zeros(3), b)
            if memo.hit[k]:
                result.interferences.append((a, b))
    interfering = {x for pair in result.interferences for x in pair}
    world.ignore = {frozenset(p) for p in result.interferences}

    # Equal extents and polygon count do not make different catalog parts interchangeable.
    sig = {pid: (_shape_signature(g), g.shape or "", pid in fast) for pid, g in geoms.items()}

    # граф касаний: после снятия детали остальные не должны «висеть в воздухе»
    # (в порядке сборки каждая деталь опирается на уже установленные)
    adj = contact_graph(world, gap=2 * tol + 0.5)
    result.contacts = adj
    physics = Physics(geoms, tags, adj, result.interferences, names, points=memo.points)

    for pid in fast:
        if pid not in memo.sym:
            memo.sym[pid] = symmetry_axis(geoms[pid])
    sym = {pid: memo.sym[pid] for pid in geoms if pid in fast}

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

    # Детали только убираются, поэтому путь может лишь освободиться. Отсюда два правила:
    # свободное направление остаётся свободным, а занятое проверяем снова, только когда ушла деталь,
    # в которую упёрлись. Столкновения каждой пары (деталь, направление) считаются считаные разы за весь план.
    remaining_set = set(remaining)
    state: dict[tuple[str, tuple], str | None] = {}   # None = свободно, иначе кто мешает
    waiting: dict[str, set[str]] = {}                 # кто ждёт ухода детали
    dirty = set(remaining)
    free: dict[str, np.ndarray] = {}

    def is_free(pid, d) -> bool:
        key = (pid, tuple(np.round(d, 6)))
        if key in state and (state[key] is None or state[key] in remaining_set):
            if state[key] is not None:
                waiting.setdefault(state[key], set()).add(pid)
            return state[key] is None
        hit: list[str] = []
        ok = removable(world, pid, remaining, d, blocker=hit) is not None
        state[key] = None if ok else hit[0]
        if not ok:
            waiting.setdefault(hit[0], set()).add(pid)
        return ok

    def take(pids):
        for p in pids:
            remaining.remove(p)
            remaining_set.discard(p)
            enclosed_alive[:] -= inside[:, world.index[p]]
            free.pop(p, None)
            dirty.discard(p)
        for p in pids:
            dirty.update(q for q in waiting.pop(p, ()) if q in remaining_set)

    # корпус, внутри которого ещё есть детали: снимаем позже, ставим раньше содержимого
    vol = np.array([geoms[p].volume for p in world.ids])
    solid = np.array([p not in fast for p in world.ids], bool)
    inside = np.zeros((len(world.ids), len(world.ids)), bool)
    for i in range(len(world.ids)):
        inside[i] = solid & (vol < vol[i]) & np.all(world.lo >= world.lo[i] - 0.5, axis=1) \
            & np.all(world.hi <= world.hi[i] + 0.5, axis=1)
        inside[i, i] = False
    enclosed_alive = inside.sum(axis=1)

    def local(pid, d):
        axes = (local_dirs or {}).get(pid)
        if not axes:
            return np.round(d, 2)
        return np.round(np.array([a / (np.linalg.norm(a) + 1e-12) @ d for a in axes]), 2)

    def alike(best, pool) -> list[str]:
        """Одинаковые детали в один шаг, если снимаются в одну сторону (в мире или в своей системе координат).
        Зеркальные детали: противоположные направления в мире, одинаковые в своей системе."""
        d_best = np.round(pool[best], 2)
        out = [best]
        for pid, d in pool.items():
            if pid == best or sig[pid] != sig[best]:
                continue
            r = np.round(d, 2)
            if np.allclose(r, d_best) or (np.allclose(r, -d_best) and np.allclose(local(pid, d), local(best, pool[best]))):
                out.append(pid)
        return sorted(out)

    def falls(gone) -> int:
        """Сколько деталей упадёт, если снять gone (сверх тех, что не держатся и в готовом изделии)."""
        rest = physics.with_fasteners(remaining_set - set(gone))
        return len(physics.unsupported(rest) - physics.loose)

    no_bend: dict[str, set[str]] = {}       # где поворот уже искали: в кого упирались
    bends: dict[str, list[np.ndarray]] = {}  # найденные пути с поворотом

    def bent(pids) -> dict[str, np.ndarray]:
        """Детали, которые выходят с одним поворотом: {деталь: направление первого отрезка}."""
        out = {}
        for p in pids:
            if p not in bends:
                if p in no_bend and no_bend[p] <= remaining_set:
                    continue
                no_bend[p] = set()
                way = bent_path(world, p, remaining, dirs_for(p), up, no_bend[p])
                if way is None:
                    continue
                bends[p] = way
            out[p] = bends[p][0] / np.linalg.norm(bends[p][0])
        return out

    def bolted(pids) -> bool:
        """Держит ли pids ещё не снятый крепёж. Резьбы в сетках нет, поэтому геометрия разрешила бы стянуть
        деталь с винта, а на деле винт сначала надо выкрутить."""
        gone = set(pids)
        for f in set().union(*[adj[p] for p in gone]) & fast & remaining_set - gone:
            if any(o in remaining_set and o not in fast and o not in gone for o in adj[f]):
                return True
        return False

    last: set[str] = set()  # соседи только что снятой детали: сборщику удобнее продолжать рядом
    while remaining:
        for pid in sorted(dirty, key=world.index.__getitem__):
            for d in dirs_for(pid):
                if len(remaining) > 1 and d @ up < -0.99 and pid not in sym:
                    # вниз сквозь стол можно только крепежу (гайки снизу) или если больше никак
                    continue
                if is_free(pid, d):
                    free[pid] = d
                    break
        dirty.clear()
        pool = free
        turned = False
        if not any(p in fast or not bolted([p]) for p in pool):
            # по прямой никто не выходит (или выходит только то, что ещё прикручено): пробуем с поворотом
            ways = bent([p for p in remaining if p in fast or not bolted([p])])
            if ways:
                pool, turned = ways, True
        if not pool:
            # пробуем «вниз», потом сдаёмся и помечаем на ручную проверку
            pool = {pid: -up for pid in remaining if is_free(pid, -up)}
        if not pool or not any(p in fast or not bolted([p]) for p in pool):
            # по одной не выходит никто: ищем узел, который выходит целиком (граф блокировки)
            grp = free_group(world, remaining, dirs_for, up)
            if grp is not None and pool and bolted(grp[0]):
                grp = None
        else:
            grp = None
        if grp is not None or not pool:
            if grp is not None:
                members, d, dists = grp
                rev = "интерференция в CAD" if any(p in interfering for p in members) else GROUP_REVIEW
                result.removals.append(Removal(members, d, dists, review=rev))
                result.removals[-1].per_part_dir = {p: d for p in members}  # type: ignore[attr-defined]
                result.removals[-1].group = True  # type: ignore[attr-defined]
            else:
                top = max(remaining, key=lambda p: geoms[p].aabb[1] @ up)
                members = [top]
                reason = "интерференция в CAD" if top in interfering else "не вынимается по прямой"
                result.removals.append(Removal([top], None, {top: 0.0}, review=reason))
            take(members)
            continue

        nodes = [r for r in remaining if r not in fast]
        cut = _cut_vertices(nodes, adj)
        full = enclosed_alive > 0

        def score(pid):
            g = geoms[pid]
            e = np.sort(g.extents)
            if pid in fast:
                # сначала гайки/шайбы, потом болты (резьбу планировщик не видит), потом детали
                connected = True
                kind = (0, 1 if e[2] >= 1.8 * e[1] else 0)
            else:
                connected = pid not in cut
                kind = (1, 0)
            return (*kind, 1 if pid not in fast and bolted([pid]) else 0, 0 if connected else 1, 1 if full[world.index[pid]] else 0,
                    -round(float(g.aabb[1] @ up), 1), 0 if pid in last else 1, g.volume)

        order = sorted(pool, key=lambda pid: (score(pid), world.index[pid]))
        group = alike(order[0], pool) if not turned else [order[0]]
        if order[0] not in fast and len(nodes) > 1:
            # равновесие: первая по правилам деталь, без которой остальное стоит само
            best = None
            tried: set[str] = set()
            for pid in order:
                if pid in tried:
                    continue
                if tried and (best[0] == 0 or len(tried) >= HOLD_TRIES or bolted([pid]) and not bolted([order[0]])):
                    break  # прикрученную деталь ради равновесия вперёд не пускаем
                cand = alike(pid, pool) if not turned else [pid]
                tried.add(pid)
                n = falls(cand)
                if best is None or n < best[0]:
                    best = (n, cand)
            group = best[1]
        dirs = {p: pool[p] for p in group}
        dists = {}
        for p in group:
            rest = np.array([world.index[o] for o in remaining if o != p], dtype=np.int64)
            if turned:
                dists[p] = float(np.linalg.norm(bends[p][0]))
            else:
                dists[p] = _corridor(world, p, rest, dirs[p], 5.0) if len(rest) else 5.0
        rev = "интерференция в CAD" if any(p in interfering for p in group) else \
            BOLTED if group[0] not in fast and bolted(group) else None
        same = len({tuple(np.round(d, 3)) for d in dirs.values()}) == 1
        result.removals.append(Removal(group, dirs[group[0]] if same else None, dists, review=rev))
        # направления каждой детали сохраняем отдельно
        result.removals[-1].per_part_dir = dirs  # type: ignore[attr-defined]
        if turned:
            result.removals[-1].per_part_path = {p: bends[p] for p in group}  # type: ignore[attr-defined]
        last = set().union(*[adj[p] for p in group])
        take(group)
    result.removals = place_fasteners(world, result, fast, sig, dirs_for, interfering)
    return result


def place_fasteners(world: CollisionWorld, pr: PlanResult, fast: set[str], sig: dict, dirs_for, interfering: set[str]
                    ) -> list[Removal]:
    """Крепёж ставится сразу после последней детали, которую он держит, — если путь к нему ещё открыт.

    Разборка снимает весь доступный крепёж первым, а запертый — когда до него дойдёт очередь. Обратный
    порядок поэтому ставит болты то в самом конце, то раньше детали, которую они держат. Здесь каждому
    болту ищется самое раннее место, где: стоят все его детали, он сам проходит и не мешает следующим.
    """
    asm = list(reversed(pr.removals))
    slot_of = {p: i for i, r in enumerate(asm) for p in r.part_ids}
    is_main = [getattr(r, "group", False) or not all(p in fast for p in r.part_ids) for r in asm]
    movable = {p for i, r in enumerate(asm) if not is_main[i] and r.review != "не вынимается по прямой" for p in r.part_ids}
    installed_main = lambda i: [p for k in range(i + 1) if is_main[k] for p in asm[k].part_ids]  # noqa: E731
    dirs: dict[str, np.ndarray] = {}
    dists: dict[str, float] = {}
    slot = dict(slot_of)

    def hits(p: str, d: np.ndarray, dist: float, others, start=None) -> bool:
        """Заденет ли p на своём пути кого-то из others."""
        idx = np.array([world.index[o] for o in others if o != p and frozenset((p, o)) not in world.ignore], dtype=np.int64)
        a = world.geoms[p].aabb + (0 if start is None else start)
        end = d * dist
        idx = world.overlapping(np.array([a[0] + np.minimum(end, 0), a[1] + np.maximum(end, 0)]), idx, 1e-6)
        return len(idx) > 0 and sweep(world, p, idx, d, dist, start) is not None

    # заметаемые габариты всех деталей по порядку сборки: отсев сразу по всем следующим шагам
    paths = []
    for k, r in enumerate(asm):
        for p in r.part_ids:
            way = getattr(r, "per_part_path", {}).get(p)
            d = getattr(r, "per_part_dir", {}).get(p)
            if way is not None:
                v = way[1] - way[0]
                paths.append((k, p, d, r.distances[p], np.zeros(3)))
                paths.append((k, p, v / np.linalg.norm(v), float(np.linalg.norm(v)), way[0]))
            elif d is not None:
                paths.append((k, p, d, max(r.distances[p], 5.0), np.zeros(3)))
    at = np.array([k for k, *_ in paths], dtype=np.int64)
    ends = np.array([d * x for _, _, d, x, _ in paths], float).reshape(-1, 3)
    begins = np.array([b for *_, b in paths], float).reshape(-1, 3)
    pi = np.array([world.index[p] for _, p, *_ in paths], dtype=np.int64)
    path_lo, path_hi = world.lo[pi] + begins + np.minimum(ends, 0), world.hi[pi] + begins + np.maximum(ends, 0)

    def blocks_later(f: str, i: int) -> int | None:
        """Последний шаг после i, деталь которого не проходит мимо f (None: никому не мешает)."""
        a = world.geoms[f].aabb
        near = (at > i) & np.all(path_lo < a[1] - 1e-6, axis=1) & np.all(a[0] < path_hi - 1e-6, axis=1)
        for q in np.nonzero(near)[0][::-1]:
            k, p, d, x, b = paths[q]
            if p == f or p in dirs or (long(f) and p in movable and not long(p) and p not in strict):
                continue  # гайке путь подберётся заново, когда болт уже стоит
            if hits(p, d, x, [f], b):
                return k
        return None

    def long(f: str) -> bool:
        e = np.sort(world.geoms[f].extents)
        return bool(e[2] >= 1.8 * e[1])

    order = sorted(movable, key=lambda p: (not long(p), slot_of[p], p))  # болты, затем гайки и шайбы
    def place():
        dirs.clear()
        dists.clear()
        slot.update(slot_of)
        for f in order:
            need = [slot_of[o] for o in pr.contacts.get(f, ()) if o not in movable]
            if need and not long(f):  # гайку накручивают на болт, который уже стоит
                need += [slot[o] for o in pr.contacts.get(f, ()) if o in movable and long(o)]
            if not need:
                continue
            first = max(need)
            for i in range(first, len(asm)):
                there = installed_main(i) + [o for o in order if o != f and slot[o] <= i]
                hit = next(((d, x) for d in dirs_for(f) if (x := removable(world, f, there + [f], d)) is not None), None)
                if hit is None:
                    break  # дальше деталей только больше: путь уже не откроется
                k = blocks_later(f, i)
                if k is None:
                    slot[f], dirs[f], dists[f] = i, hit[0], hit[1]
                    break
            # места нет: остаётся там, где его нашла разборка (этот путь уже проверен)

    strict: set[str] = set()  # гайки, которым болт закрыл путь: их место из разборки важнее
    while True:
        place()
        stuck = set()
        for n in movable - set(dirs) - strict:
            i = slot_of[n]
            before = [o for o in dirs if slot[o] <= i]
            d = getattr(asm[i], "per_part_dir", {}).get(n)
            if not long(n) and d is not None and hits(n, d, max(asm[i].distances[n], 5.0), before):
                stuck.add(n)
        if not stuck:
            break
        strict |= stuck

    # Запертый крепёж: винт, головку которого закроет деталь, ставящаяся позже. Сам по себе он стоять
    # не может (ни одной его детали ещё нет), поэтому его вставляют в эту деталь заранее и ставят вместе.
    preload: dict[int, list[str]] = {}
    for f in order:
        if f in dirs:
            continue
        touch = pr.contacts.get(f, set())
        if any(slot[o] < slot[f] for o in touch):
            continue
        for k in range(slot[f] + 1, len(asm)):
            carrier = next((p for p in asm[k].part_ids if p in touch), None) if is_main[k] else None
            if carrier is None:
                continue
            d = getattr(asm[k], "per_part_dir", {}).get(carrier)
            there = [o for o in slot if slot[o] < k and o != f and o not in preload.get(k, [])]
            if d is not None and not hits(f, d, max(asm[k].distances[carrier], 5.0), there):
                dirs[f], dists[f], slot[f] = d, asm[k].distances[carrier], k
                preload.setdefault(k, []).append(f)
            break

    out: list[Removal] = []
    for i, r in enumerate(asm):
        if is_main[i]:
            out.append(r)
        else:
            keep = [p for p in r.part_ids if p not in dirs]
            if keep:
                nr = Removal(keep, r.direction, {p: r.distances[p] for p in keep}, review=r.review)
                nr.per_part_dir = {p: d for p, d in getattr(r, "per_part_dir", {}).items() if p in keep}  # type: ignore[attr-defined]
                nr.per_part_path = {p: w for p, w in getattr(r, "per_part_path", {}).items() if p in keep}  # type: ignore[attr-defined]
                out.append(nr)
        here: dict[tuple, list[str]] = {}
        for f in order:
            if f in dirs and slot[f] == i:
                here.setdefault((f not in preload.get(i, []), not long(f), sig[f]), []).append(f)
        # вставленные заранее, болты, потом гайки и шайбы; внутри — порядок разборки
        for s in sorted(here, key=lambda s: (s[0], s[1], min(slot_of[f] for f in here[s]))):
            ps = sorted(here[s])
            nr = Removal(ps, dirs[ps[0]] if len({tuple(np.round(dirs[p], 3)) for p in ps}) == 1 else None,
                         {p: dists[p] for p in ps}, review="интерференция в CAD" if interfering & set(ps) else None)
            nr.per_part_dir = {p: dirs[p] for p in ps}  # type: ignore[attr-defined]
            nr.preload = not s[0]  # type: ignore[attr-defined]
            out.append(nr)
    show_length(out, hits)
    return list(reversed(out))


MIN_SHOW_MM = 40.0  # чтобы анимация установки была заметна на очках


def show_length(asm: list[Removal], hits) -> None:
    """Удлинить короткие пути до MIN_SHOW_MM, но только пока деталь не заденет соседей: путь видит сборщик."""
    installed: list[str] = []
    for i, r in enumerate(asm):
        # Preserve already checked distances for a single rigid unit, including screws
        # preloaded in its carrier. Independent visual extension can shear a rigid unit
        # or send a preloaded screw through an obstacle the carrier itself clears.
        next_is_preload = i + 1 < len(asm) and getattr(asm[i + 1], "preload", False)
        if next_is_preload or getattr(r, "preload", False) or getattr(r, "group", False):
            installed.extend(r.part_ids)
            continue
        for p, d in getattr(r, "per_part_dir", {}).items():
            x = r.distances[p]
            if p in getattr(r, "per_part_path", {}):
                continue  # путь с поворотом: первый отрезок удлинять нельзя
            for want in (MIN_SHOW_MM, 0.75 * MIN_SHOW_MM, 0.5 * MIN_SHOW_MM):
                if x < want and not hits(p, d, want, installed):
                    r.distances[p] = want
                    break
        installed.extend(r.part_ids)
