"""Нормализация сборки, сетки для коллизий и упрощённые сетки для очков."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import trimesh

from .cad_import import CadAssembly

# Перевод CAD (Z вверх, мм) в glTF (Y вверх, метры): (x, y, z) -> (x, z, -y)
Z_UP_TO_Y_UP = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], dtype=float)
UP_AXES = {"Z": np.eye(4), "Y": np.array([[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]], float)}


@dataclass
class PartGeom:
    id: str
    world_vertices: np.ndarray  # мм, нормализованная сборка (Z вверх, стоит на z=0)
    faces: np.ndarray
    aabb: np.ndarray            # (2,3)
    volume: float
    extents: np.ndarray
    com: np.ndarray | None = None  # центр масс, мм (None: взять центр габарита)
    shape: str | None = None       # одинаковые детали: общая форма и своя поза (для повторного использования расчётов)
    pose: np.ndarray | None = None

    @property
    def center(self) -> np.ndarray:
        return self.com if self.com is not None else self.aabb.mean(0)


def relative_key(a: PartGeom, b: PartGeom) -> tuple | None:
    """Ключ пары «форма a, форма b, взаимная поза»: у одинаковых модулей он общий, геометрия считается один раз."""
    if a.pose is None or b.pose is None:
        return None
    rel = np.linalg.inv(a.pose) @ b.pose
    return (a.shape, b.shape, tuple(np.round(rel[:3], 4).ravel() + 0.0))


def normalize(asm: CadAssembly, up_axis: str = "Z") -> np.ndarray:
    """Матрица, которая приводит сборку к Z вверх, центр XY в 0 и дно на z=0 (мм)."""
    if not isinstance(up_axis, str) or up_axis.upper() not in UP_AXES:
        raise ValueError("Ось вверх должна быть Y или Z")
    pre = UP_AXES[up_axis.upper()]
    # Keep only one transformed mesh in memory; sharing a shape across many
    # instances must not require another full copy of the expanded assembly.
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    for p in asm.parts:
        v = asm.shapes[p.shape_key].vertices
        if len(v):
            xyz = trimesh.transform_points(v, pre @ p.transform)
            lo, hi = np.minimum(lo, xyz.min(0)), np.maximum(hi, xyz.max(0))
    if not np.isfinite(lo).all() or not np.isfinite(hi).all():
        raise ValueError("Нет конечных координат для нормализации сборки")
    t = np.eye(4)
    t[:3, 3] = [-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2]]
    return t @ pre


def part_geoms(asm: CadAssembly, norm: np.ndarray) -> dict[str, PartGeom]:
    out = {}
    for p in asm.parts:
        s = asm.shapes[p.shape_key]
        v = trimesh.transform_points(s.vertices, norm @ p.transform) if len(s.vertices) else s.vertices
        m = trimesh.Trimesh(v, s.faces, process=True)
        if len(m.vertices) == 0 or m.extents is None:
            # деталь без граней (только кривые/точки): нулевая геометрия, в коллизиях не участвует
            out[p.id] = PartGeom(id=p.id, world_vertices=np.zeros((0, 3)), faces=np.zeros((0, 3), dtype=int),
                                 aabb=np.zeros((2, 3)), volume=0.0, extents=np.zeros(3))
            continue
        com = None
        try:
            closed = m.is_volume
            vol = abs(float(m.volume)) if closed else float(np.prod(m.extents))
            com = np.asarray(m.center_mass if closed else m.centroid, float)
        except Exception:
            vol = float(np.prod(m.extents))
        if com is not None and not np.all(np.isfinite(com)):
            com = None
        out[p.id] = PartGeom(id=p.id, world_vertices=np.asarray(m.vertices), faces=np.asarray(m.faces),
                             aabb=np.array(m.bounds), volume=vol, extents=np.asarray(m.extents), com=com,
                             shape=p.shape_key, pose=norm @ p.transform)
    return out


def shrink_mesh(vertices: np.ndarray, faces: np.ndarray, tol: float) -> np.ndarray:
    """Сжать сетку на tol мм внутрь по нормалям вершин: касание граней не считается столкновением."""
    m = trimesh.Trimesh(vertices, faces, process=False)
    return vertices - m.vertex_normals * tol


def simplify_shapes(asm: CadAssembly, fastener_keys: set[str], budget: int = 200_000) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Упростить уникальные сетки так, чтобы вся сборка (с экземплярами) влезла в бюджет треугольников.

    Крепёж упрощается в 4 раза сильнее остальных деталей.
    """
    counts = {}
    for p in asm.parts:
        counts[p.shape_key] = counts.get(p.shape_key, 0) + 1
    total = sum(len(asm.shapes[k].faces) * n for k, n in counts.items())
    result = {k: (s.vertices, s.faces) for k, s in asm.shapes.items()}
    if total <= budget:
        return result
    weight = {k: (0.25 if k in fastener_keys else 1.0) for k in counts}
    weighted = sum(len(asm.shapes[k].faces) * n * weight[k] for k, n in counts.items())
    ratio = budget / weighted
    for k, s in asm.shapes.items():
        target = max(12, int(len(s.faces) * min(1.0, ratio * weight[k])))
        if target >= len(s.faces):
            continue
        m = trimesh.Trimesh(s.vertices, s.faces, process=True)
        try:
            ms = m.simplify_quadric_decimation(face_count=target)
            result[k] = (np.asarray(ms.vertices), np.asarray(ms.faces))
        except Exception:
            pass  # без fast_simplification оставляем как есть, валидатор предупредит
    return result
