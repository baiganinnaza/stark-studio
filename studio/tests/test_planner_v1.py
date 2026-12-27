"""Local pilot regression cases: no CAD/AI customer data are used."""
from types import SimpleNamespace

import numpy as np
import pytest

from stark_studio import hints as H
from stark_studio import planner as P
from stark_studio.hierarchy import label_units
from stark_studio.steps import PRELOAD_CHECK, build_steps


class SweepFixture:
    def __init__(self, low, high, hit):
        self.ids = ["probe", "obstacle"]
        self.lo = np.array([[0., 0., 0.], low])
        self.hi = np.array([[.02, 1., 1.], high])
        box = np.array([self.lo[0], self.hi[0]])
        self.geoms = {"probe": SimpleNamespace(aabb=box, extents=box[1] - box[0], pose=None)}
        self.hit, self.probes = hit, []

    def rel(self, *_):
        return None

    def collide(self, pid, at, other):
        self.probes.append(at[0])
        return self.hit(at[0])

    def sweep(self, dist=2., start=0.):
        return P.sweep(self, "probe", np.array([1]), np.array([1., 0, 0]), dist, np.array([start, 0., 0.]))


def test_thin_obstacle_between_samples():
    w = SweepFixture([.28, 0., 0.], [.30, 1., 1.], lambda x: .26 < x < .30)
    assert w.sweep() == "obstacle"


def test_sweep_is_clipped_to_requested_segment():
    w = SweepFixture([.01, 0., 0.], [2, 1., 1.], lambda x: x > 1.3)
    assert w.sweep(.3, 1.) is None
    assert min(w.probes) >= 1 and max(w.probes) == pytest.approx(1.3)


def test_long_transit_checks_only_overlap_window():
    w = SweepFixture([12345.67, 0., 0.], [12345.70, 1., 1.], lambda _: False)
    assert w.sweep(1e8) is None and len(w.probes) < 10


def test_over_budget_interval_not_reported_free():
    w = SweepFixture([1., 0., 0.], [1e6, 1., 1.], lambda _: False)
    assert w.sweep(1e6) == "obstacle" and not w.probes


@pytest.mark.parametrize("use", [None, False, 1, "true"])
def test_api_key_alone_never_sends_part_names(monkeypatch, use):
    monkeypatch.setenv("OPENROUTER_API_KEY", "demo")
    monkeypatch.setattr(H, "llm_hints", lambda *args: pytest.fail("unexpected external call"))
    s = [{"hintKey": "H1", "parts": ["p"]}]
    assert H.generate_hints("private", s, {"p": "bracket"}, "en", use) == ({"H1": "Place: bracket"}, "template")


def test_torque_must_come_from_torque_field_not_quantity_or_tool():
    facts = {"parts": ["Plate"], "tool": "5 mm", "fasteners": [{"name": "M4", "qty": 4, "torqueNm": None}]}
    for v in ["4 Н·м", "4 N m", "5 Nm", "5 newton-metres"]:
        assert not H.grounded(v, facts)
    facts["fasteners"][0]["torqueNm"] = 9.5
    assert H.grounded("Затяните 4 болта моментом 9,5 Н·м", facts)
    assert not H.grounded("Затяните: 5 Н·м", facts)
    assert not H.grounded("Затяните: -9,5 Н·м", facts)
    assert not H.grounded("Torque per standard", facts)


def test_long_hint_falls_back_without_cutting_fields():
    hint = H.template_hint({"parts": ["p"]}, {"p": "Название детали " * 9})
    assert len(hint) <= H.MAX_LEN and "перечнем" in hint
    assert not H.grounded("a" * 81, {"parts": []})


def test_inferred_rigid_unit_discloses_unchecked_internals():
    steps = [{"parts": ["a", "b"], "review": "Ранее: пересечение"}]
    label_units(steps, {"u": ("Модуль", ["a", "b"])}, {})
    assert "пересечение" in steps[0]["review"] and "внутренние шаги не проверены" in steps[0]["review"]


def test_combining_fasteners_preserves_both_review_reasons_and_preload():
    def removal(pid, reason=None, preload=False):
        d = np.array([0., 0., 1.])
        r = P.Removal([pid], d, {pid: 5.}, reason)
        r.preload = preload
        return r
    asm = [removal("plate", "замечание 1"), removal("b1"), removal("b2", "замечание 2", True)]
    names = {"plate": "Плита", "b1": "Болт:1", "b2": "Болт:2"}
    tags = {"b1": ["fastener"], "b2": ["fastener"]}
    steps = build_steps(P.PlanResult(list(reversed(asm)), contacts={"b1": {"plate"}, "b2": {"plate"}}), names, tags)
    assert len(steps) == 1 and steps[0]["fasteners"][0]["qty"] == 2
    assert PRELOAD_CHECK in steps[0]["checks"]
    assert "замечание 1" in steps[0]["review"] and "замечание 2" in steps[0]["review"]


def test_equilibrium_solver_failure_is_not_certified_as_stable(monkeypatch):
    import trimesh
    from stark_studio import physics
    from stark_studio.geometry import PartGeom
    geoms = {}
    for pid, z in (("base", 2.), ("lid", 6.)):
        m = trimesh.creation.box((10, 10, 4))
        m.apply_translation((0., 0., z))
        geoms[pid] = PartGeom(pid, m.vertices, m.faces, m.bounds, m.volume, m.extents, com=m.center_mass)
    monkeypatch.setattr(physics, "linprog", lambda *a, **kw: SimpleNamespace(success=False, x=None))
    ph = physics.Physics(geoms, {}, {"base": {"lid"}, "lid": {"base"}}, [])
    assert ph.unverified == {"base", "lid"} and not ph.fixture and not ph.loose
    assert ph.unsupported(geoms) == ph.unverified


def test_rotated_instances_share_mesh_but_not_pose():
    import trimesh
    from stark_studio.geometry import PartGeom
    geoms = {}
    for pid, angle, at in (("one", 0., (0, 0, 0)), ("two", np.pi / 2, (20, 0, 0)),
                           ("obstacle", 0., (20, 4, 0))):
        pose = trimesh.transformations.rotation_matrix(angle, (0, 0, 1))
        pose[:3, 3] = at
        shape = (10, 2, 2) if pid != "obstacle" else (2, 1, 1)
        m = trimesh.creation.box(shape, transform=pose)
        geoms[pid] = PartGeom(pid, m.vertices, m.faces, m.bounds, m.volume, m.extents,
                              shape="bar" if pid != "obstacle" else "block", pose=pose)
    w = P.CollisionWorld(geoms, tol=0.)
    assert len(w.memo.models) == 2
    assert w.objs["one"] is not w.objs["two"]
    assert w.collide("two", np.zeros(3), "obstacle")
    assert not w.collide("one", np.array([20., 0., 0.]), "obstacle")
    assert w.distance("one", "two") > 10
    assert not w.collide("two", np.array([-20., 0., 0.]), "obstacle")
    assert w.collide("two", np.zeros(3), "obstacle")  # restored translation AND rotation
