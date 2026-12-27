"""Физика сборки: устоит ли недособранное изделие под собственным весом и что придётся держать рукой.

Идея проверки взята из ASAP (Tian и др., 2024) и AssembleX (von Arx и др., 2026), но вместо покадровой
симуляции решается задача равновесия (линейное программирование): есть ли такие силы в точках касания
(только отталкивание плюс трение), которые уравновешивают вес каждой детали. Это на порядки быстрее
и не зависит от шага симуляции.

Допущения (важно понимать, чему верить):
  * детали жёсткие, плотность у всех одинаковая (материала в STEP обычно нет);
  * затянутый крепёж жёстко связывает всё, чего касается; болт, у которого есть гайка, — только вместе с ней;
  * пары, пересекающиеся в CAD (запрессовка, резьба, зацепление), считаются скреплёнными;
  * в посадке с зазором трения нет: шестерня, надетая на вал с зазором, ничем не удерживается;
  * равновесие — необходимое, но не достаточное условие: толчок рукой не проверяется.
"""
from __future__ import annotations

import re

import numpy as np
from scipy.optimize import linprog
from scipy.sparse import coo_matrix

from .geometry import PartGeom, relative_key

MU = 0.2             # трение сталь по стали без смазки, с запасом вниз
CONTACT_GAP = 0.5    # мм: ближе этого поверхности считаются опирающимися друг на друга
SLIP_GAP = 0.05      # мм: зазор больше этого — посадка свободная, трения нет
MAX_POINTS = 12      # точек касания на пару деталей
SAMPLES = 128
HELD = 0.01          # доля веса детали, которую «держит рука»: меньше — погрешность сеток
NUT_RE = re.compile(r"(гайк|\bnut)", re.IGNORECASE)


def _triangles_in(g: PartGeom, box: np.ndarray) -> np.ndarray:
    t = g.world_vertices[g.faces]
    return t[np.all(t.min(1) <= box[1], axis=1) & np.all(t.max(1) >= box[0], axis=1)]


def _normals(t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    a = np.linalg.norm(n, axis=1)
    return n / np.maximum(a, 1e-12)[:, None], a / 2


def _sample(t: np.ndarray, n: np.ndarray, area: np.ndarray, box: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Точки поверхности внутри коробки: углы треугольников (точные края граней) и равномерная выборка."""
    rng = np.random.default_rng(0)  # одинаковая сборка → одинаковый план
    c = t.mean(1, keepdims=True)
    corners = (t + (c - t) * 1e-3).reshape(-1, 3)
    cn = np.repeat(n, 3, axis=0)
    if len(corners) > 2 * SAMPLES:
        pick = rng.choice(len(corners), 2 * SAMPLES, replace=False)
        corners, cn = corners[pick], cn[pick]
    pts, nrm = [corners], [cn]
    if area.sum() > 0:
        got = 0
        for m in (SAMPLES, 32 * SAMPLES):  # грань больше коробки: добираем точек, пока не хватит
            i = rng.choice(len(t), m, p=area / area.sum())
            u = rng.random((m, 2))
            u[u.sum(1) > 1] = 1 - u[u.sum(1) > 1]
            p = t[i, 0] + u[:, :1] * (t[i, 1] - t[i, 0]) + u[:, 1:] * (t[i, 2] - t[i, 0])
            ok = np.all((p >= box[0]) & (p <= box[1]), axis=1)
            pts.append(p[ok][:SAMPLES])
            nrm.append(n[i][ok][:SAMPLES])
            got += int(ok.sum())
            if got >= SAMPLES // 4:
                break
    p, q = np.vstack(pts), np.vstack(nrm)
    ok = np.all((p >= box[0]) & (p <= box[1]), axis=1)
    return p[ok], q[ok]


def _touch(p: np.ndarray, pn: np.ndarray, t: np.ndarray, n: np.ndarray, gap: float):
    """Какие точки p (нормали pn) лежат на расстоянии ≤ gap напротив треугольников t. → (маска, зазор, нормаль t)."""
    hit = np.zeros(len(p), bool)
    dist = np.full(len(p), np.inf)
    nrm = np.zeros((len(p), 3))
    e1, e2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
    d11, d12, d22 = (e1 * e1).sum(1), (e1 * e2).sum(1), (e2 * e2).sum(1)
    den = d11 * d22 - d12 * d12
    good = den > 1e-12
    block = max(1, 2_000_000 // max(len(t), 1))
    for s in range(0, len(p), block):
        q = p[s:s + block]
        h = q @ n.T - (t[:, 0] * n).sum(1)
        cand = (np.abs(h) <= gap) & (pn[s:s + block] @ n.T < -0.9) & good
        i, j = np.nonzero(cand)
        if len(i) == 0:
            continue
        w = q[i] - t[j, 0]
        a, b = (w * e1[j]).sum(1), (w * e2[j]).sum(1)
        u = (d22[j] * a - d12[j] * b) / den[j]
        v = (d11[j] * b - d12[j] * a) / den[j]
        ok = (u >= -1e-3) & (v >= -1e-3) & (u + v <= 1 + 1e-3)
        i, j = i[ok], j[ok]
        g = h[i, j]
        for k in np.argsort(-np.abs(g)):  # последним запишется ближайший треугольник
            hit[s + i[k]], dist[s + i[k]], nrm[s + i[k]] = True, g[k], n[j[k]]
    return hit, dist, nrm


def _spread(p: np.ndarray, n: np.ndarray, k: int) -> np.ndarray:
    """k самых далёких друг от друга точек (с учётом нормали): края пятна касания, они и держат деталь."""
    if len(p) <= k:
        return np.arange(len(p))
    x = np.hstack([(p - p.mean(0)) / max(float(np.ptp(p, axis=0).max()), 1e-9), n])
    pick = [int(np.argmax((x[:, :3] ** 2).sum(1)))]
    d = ((x - x[pick[0]]) ** 2).sum(1)
    while len(pick) < k:
        pick.append(int(np.argmax(d)))
        d = np.minimum(d, ((x - x[pick[-1]]) ** 2).sum(1))
    return np.array(pick)


def contact_points(a: PartGeom, b: PartGeom, gap: float = CONTACT_GAP) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Точки касания a и b: (точки, нормали в сторону a, зазоры)."""
    empty = np.zeros((0, 3)), np.zeros((0, 3)), np.zeros(0)
    if len(a.faces) == 0 or len(b.faces) == 0:
        return empty
    box = np.array([np.maximum(a.aabb[0], b.aabb[0]) - gap, np.minimum(a.aabb[1], b.aabb[1]) + gap])
    if np.any(box[0] > box[1]):
        return empty
    ta, tb = _triangles_in(a, box), _triangles_in(b, box)
    if len(ta) == 0 or len(tb) == 0:
        return empty
    (na, aa), (nb, ab) = _normals(ta), _normals(tb)
    P, N, G = [], [], []
    p, q = _sample(ta, na, aa, box)
    if len(p):
        hit, d, n = _touch(p, q, tb, nb, gap)
        P.append(p[hit]), N.append(n[hit]), G.append(d[hit])
    p, q = _sample(tb, nb, ab, box)
    if len(p):
        hit, d, n = _touch(p, q, ta, na, gap)
        P.append(p[hit]), N.append(-n[hit]), G.append(d[hit])
    if not P or sum(map(len, P)) == 0:
        return empty
    p, n, g = np.vstack(P), np.vstack(N), np.concatenate(G)
    k = _spread(p, n, MAX_POINTS)
    return p[k], n[k], g[k]


class Physics:
    """Равновесие любого подмножества деталей сборки. Касания считаются один раз на пару."""

    def __init__(self, geoms: dict[str, PartGeom], tags: dict[str, list[str]], contacts: dict[str, set[str]],
                 interferences: list[tuple[str, str]], names: dict[str, str] | None = None,
                 points: dict | None = None):
        self.geoms, self.contacts = geoms, contacts
        self.fast = {p for p in geoms if "fastener" in tags.get(p, [])}
        self.fused = [tuple(p) for p in interferences]
        nuts = {p for p in self.fast if NUT_RE.search((names or {}).get(p, ""))}
        # болт с гайкой держит только после того, как гайка накручена
        self.nuts_of = {f: contacts.get(f, set()) & nuts for f in self.fast - nuts}
        self.base = {f: contacts.get(f, set()) - self.fast for f in self.fast}
        self._pairs: dict[tuple[str, str], tuple] = points if points is not None else {}
        self._table: dict[str, np.ndarray] = {}
        self._cache: dict[frozenset, set[str]] = {}
        self._groups: dict[tuple, set[str]] = {}
        # Готовое изделие само не стоит на столе (узел робота, снятый с руки): в CAD это не рабочая поза,
        # его держат в тисках. Тогда самая большая деталь считается закреплённой.
        self.fixture = False
        self.unverified: set[str] = set()  # never silently label a failed equilibrium solve "stable"
        full = self.unsupported(geoms)
        total = sum(g.volume for g in geoms.values())
        if full and not self.unverified and sum(geoms[p].volume for p in full) > 0.3 * total:
            self.fixture = True
            self._cache.clear()
            self._groups.clear()
            full = self.unsupported(geoms)
        self.loose = full - self.unverified  # ничем не держатся даже в готовом изделии: вопрос к модели, а не к порядку сборки

    def with_fasteners(self, mains) -> set[str]:
        """Детали mains и весь крепёж, который к этому моменту уже можно было поставить."""
        mains = set(mains) - self.fast
        return mains | {f for f, b in self.base.items() if b and b <= mains}

    def _pair(self, a: str, b: str):
        k = (a, b)
        if k not in self._pairs:
            ga, gb = self.geoms[a], self.geoms[b]
            twin = relative_key(ga, gb)
            if twin is None:
                self._pairs[k] = contact_points(ga, gb)
            else:  # такая же пара в такой же взаимной позе уже посчитана: переносим точки
                R, t = ga.pose[:3, :3], ga.pose[:3, 3]
                if twin not in self._pairs:
                    p, n, g = contact_points(ga, gb)
                    self._pairs[twin] = ((p - t) @ R, n @ R, g)
                p, n, g = self._pairs[twin]
                self._pairs[k] = (p @ R.T + t, n @ R.T, g)
        return self._pairs[k]

    def _on_table(self, a: str) -> np.ndarray:
        if a not in self._table:
            g = self.geoms[a]
            v = g.world_vertices
            low = v[v[:, 2] <= CONTACT_GAP] if len(v) else v
            self._table[a] = low[_spread(low, np.zeros_like(low), MAX_POINTS)] if len(low) else low
        return self._table[a]

    def bodies(self, parts: set[str]) -> dict[str, str]:
        """Деталь → представитель жёсткого тела (скреплено крепежом или посажено с натягом)."""
        root = {p: p for p in parts}

        def find(x):
            while root[x] != x:
                root[x] = root[root[x]]
                x = root[x]
            return x
        for a, b in self.fused:
            if a in root and b in root:
                root[find(a)] = find(b)
        for f in sorted(self.fast & parts):
            nuts = self.nuts_of.get(f, set())
            if nuts and not nuts & parts:
                continue
            for o in sorted(self.contacts.get(f, ())):
                if o in root:
                    root[find(o)] = find(f)
        return {p: find(p) for p in parts}

    def unsupported(self, parts) -> set[str]:
        """Детали, которые упадут, если их не держать. Пусто — недособранное изделие стоит само."""
        key = frozenset(p for p in parts if len(self.geoms[p].faces))
        if key not in self._cache:
            self._cache[key] = self._solve(set(key))
        return self._cache[key]

    def _solve(self, parts: set[str]) -> set[str]:
        if len(parts) <= 1:
            return set()
        body = self.bodies(parts)
        members: dict[str, list[str]] = {}
        for p in sorted(parts):
            members.setdefault(body[p], []).append(p)
        on_table = {p for p in parts if len(self._on_table(p))}
        fixed = None
        if self.fixture or not on_table:
            # до стола ничего не достаёт (опоры поставят позже): самую большую деталь держит приспособление
            fixed = body[max(sorted(parts), key=lambda p: self.geoms[p].volume)]
        # тела, не связанные касаниями, друг на друга не влияют (стол и тиски неподвижны):
        # каждая группа решается отдельно и запоминается, меняется обычно только одна
        links: dict[str, set[str]] = {r: set() for r in members if r != fixed}
        for a in parts:
            for b in sorted(self.contacts.get(a, ())):
                if b in parts and body[a] != body[b] and body[a] != fixed and body[b] != fixed:
                    links[body[a]].add(body[b])
                    links[body[b]].add(body[a])
        out: set[str] = set()
        seen: set[str] = set()
        for r in links:
            if r in seen:
                continue
            seen.add(r)
            stack, group = [r], []
            while stack:
                x = stack.pop()
                group.append(x)
                new = links[x] - seen
                seen |= new
                stack += new
            key = (frozenset(frozenset(members[x]) for x in group), frozenset(members.get(fixed, ())))
            if key not in self._groups:
                self._groups[key] = self._balance(sorted(group), members, body, fixed, on_table)
            out |= self._groups[key]
        return out

    def _balance(self, ids: list[str], members: dict[str, list[str]], body: dict[str, str], fixed: str | None,
                 on_table: set[str]) -> set[str]:
        """Кого из тел ids надо держать: минимум внешних сил, при которых все они в равновесии."""
        idx = {r: i for i, r in enumerate(ids)}
        w = np.array([sum(max(self.geoms[p].volume, 1e-6) for p in members[r]) for r in ids])
        com = np.array([sum(max(self.geoms[p].volume, 1e-6) * self.geoms[p].center for p in members[r]) for r in ids]) / w[:, None]
        size = np.array([max(float(np.linalg.norm(np.max([self.geoms[p].aabb[1] for p in members[r]], axis=0)
                                                  - np.min([self.geoms[p].aabb[0] for p in members[r]], axis=0))), 1e-3)
                         for r in ids])
        P, N, G, A, B = [], [], [], [], []

        def add(p, n, g, i, j):
            P.append(p), N.append(n), G.append(g)
            A.append(np.full(len(p), i)), B.append(np.full(len(p), j))
        parts = {p for r in ids for p in members[r]} | set(members.get(fixed, ()))
        for a in sorted(parts):
            if a in on_table and body[a] in idx:
                p = self._on_table(a)
                add(p, np.tile([0.0, 0, 1], (len(p), 1)), np.zeros(len(p)), idx[body[a]], -1)
            for b in sorted(self.contacts.get(a, ())):
                if b > a and b in parts and body[a] != body[b]:
                    p, n, g = self._pair(a, b)
                    if len(p):
                        add(p, n, g, idx.get(body[a], -1), idx.get(body[b], -1))
        nb = len(ids)
        rows, cols, vals = [], [], []
        nv = 0
        if P:
            p, n, g = np.vstack(P), np.vstack(N), np.concatenate(G)
            ia, ib = np.concatenate(A), np.concatenate(B)
            t1 = np.cross(n, np.where(np.abs(n[:, :1]) < 0.9, [[1.0, 0, 0]], [[0, 1.0, 0]]))
            t1 /= np.linalg.norm(t1, axis=1, keepdims=True)
            t2 = np.cross(n, t1)
            mu = np.where(g > SLIP_GAP, 0.0, MU)[:, None]
            gens = np.stack([n + mu * t1, n - mu * t1, n + mu * t2, n - mu * t2], axis=1)  # конус трения → пирамида
            use = np.ones(gens.shape[:2], bool)
            use[mu[:, 0] == 0, 1:] = False
            c, k = np.nonzero(use)
            f = gens[c, k]
            nv = len(c)
            for side, sgn in ((ia, 1.0), (ib, -1.0)):
                i = side[c]
                m = np.nonzero(i >= 0)[0]
                arm = np.cross(p[c[m]] - com[i[m]], f[m]) / size[i[m], None]
                wr = np.hstack([f[m], arm]) * sgn / w[i[m], None]
                scale = w[np.where(ia[c[m]] >= 0, ia[c[m]], ib[c[m]])]  # силы в долях веса: иначе числа 1e-6…1e6
                rows.append((6 * i[m][:, None] + np.arange(6)).ravel())
                cols.append(np.repeat(m, 6))
                vals.append((wr * scale[:, None]).ravel())
        eq = np.arange(6 * nb)
        rows += [eq, eq]
        cols += [nv + eq, nv + 6 * nb + eq]
        vals += [np.ones(6 * nb), -np.ones(6 * nb)]
        M = coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(6 * nb, nv + 12 * nb)).tocsr()
        rhs = np.zeros(6 * nb)
        rhs[2::6] = 1.0  # вес тела в долях самого себя
        cost = np.concatenate([np.full(nv, 1e-7), np.ones(12 * nb)])
        r = linprog(cost, A_eq=M, b_eq=rhs, bounds=(0, None), method="highs")
        if not r.success or r.x is None or not np.isfinite(r.x).all():
            unknown = {p for root in ids for p in members[root]}
            self.unverified.update(unknown)
            return unknown
        s = r.x[nv:]
        hand = (s[:6 * nb] + s[6 * nb:]).reshape(nb, 6).max(1)
        return {p for r_, h in zip(ids, hand) if h > HELD for p in members[r_]}
