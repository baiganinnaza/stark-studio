"""CAD acceptance fixtures, including a STEP with physical units unlike the internal mm."""
from pathlib import Path

import numpy as np
import pytest
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from stark_studio.cad_import import ImportLimits, read_step
from stark_studio.classify import is_fastener_name
from stark_studio.geometry import normalize, part_geoms

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "gearbox_module.step"


def make_step(tmp_path, with_edge=False):
    w = STEPControl_Writer()
    w.Transfer(BRepPrimAPI_MakeBox(2.0, 3.0, 4.0).Shape(), STEPControl_AsIs)
    if with_edge:
        edge = BRepBuilderAPI_MakeEdge(gp_Pnt(10, 10, 10), gp_Pnt(11, 11, 11)).Shape()
        w.Transfer(edge, STEPControl_AsIs)
    path = tmp_path / "box.step"
    assert w.Write(str(path)) == IFSelect_RetDone
    return path


def test_metre_and_mm_step_agree_on_transfer_units(tmp_path):
    path = make_step(tmp_path)
    mm = read_step(path)
    data = path.read_bytes()
    assert b"SI_UNIT(.MILLI.,.METRE.)" in data
    path.write_bytes(data.replace(b"SI_UNIT(.MILLI.,.METRE.)", b"SI_UNIT($,.METRE.)"))
    metre = read_step(path)
    for a, factor in [(mm, 1), (metre, 1000)]:
        assert a.diagnostics["coordinateUnit"] == "mm"
        for axis, extents in [("Z", [2, 3, 4]), ("Y", [2, 4, 3])]:
            g = part_geoms(a, normalize(a, axis))["P001"]
            np.testing.assert_allclose(g.extents, np.array(extents) * factor)
            assert abs(g.aabb[0, 2]) < 1e-9


def test_free_edge_counted_not_a_bom_part(tmp_path):
    a = read_step(make_step(tmp_path, True))
    assert len(a.parts) == len(a.shapes) == 1
    assert a.diagnostics["skippedNonSolid"] == 1 and a.diagnostics["warnings"]


def test_instance_paths_repeated_geometry_diagnostics():
    a = read_step(SAMPLE)
    assert a.diagnostics["uniqueShapes"] == 10 and a.diagnostics["instances"] == 17
    assert (a.diagnostics["uniqueTriangles"] < a.diagnostics["instanceTriangles"]
            == sum(len(a.shapes[p.shape_key].faces) for p in a.parts))
    bolts = [p for p in a.parts if "M6" in p.name]
    assert len(bolts) == 4 and len({p.shape_key for p in bolts}) == 1
    assert len({tuple(p.units) for p in bolts}) == len({tuple(p.transform.ravel()) for p in bolts}) == 4


@pytest.mark.parametrize("limits", [
    ImportLimits(parts=2), ImportLimits(labels=2), ImportLimits(unique_triangles=1),
    ImportLimits(instance_triangles=1), ImportLimits(file_bytes=10),
])
def test_import_limits_refuse_instead_of_truncating(limits):
    with pytest.raises(ValueError, match="лимит|дерево"):
        read_step(SAMPLE, limits=limits)


def test_empty_missing_and_invalid_inputs(tmp_path):
    path = tmp_path / "broken.step"
    with pytest.raises(ValueError, match="не найден"):
        read_step(path)
    path.touch()
    with pytest.raises(ValueError, match="пуст"):
        read_step(path)
    path.write_text("Not a CAD file")
    with pytest.raises(ValueError, match="прочитать"):
        read_step(path)


@pytest.mark.parametrize("name", ["HexSocketCapScrew", "M6×20", "Болт М8", "гайка:1", "DIN-912", "socket_head_screw"])
def test_hardware_names(name):
    assert is_fastener_name(name)


@pytest.mark.parametrize("name", ["donut", "spinner", "shaft M6", "BallScrew", "screwdriver", "Шнек винтовой", "Крышка М4"])
def test_non_hardware_names(name):
    assert not is_fastener_name(name)


def test_unused_occt_nodes_are_valid_and_compacted(monkeypatch):
    from stark_studio import cad_import as C
    shape = BRepPrimAPI_MakeBox(2, 3, 4).Shape()
    expected_v, expected_f = C.tessellate(shape)
    original = C.BRep_Tool

    class UnusedNodes:
        def __init__(self, tri):
            self.tri = tri
        def NbNodes(self):
            return 4 * self.tri.NbTriangles() + self.tri.NbNodes()
        def __getattr__(self, name):
            return getattr(self.tri, name)

    class Tool:
        @staticmethod
        def Triangulation_s(face, loc):
            return UnusedNodes(original.Triangulation_s(face, loc))

    monkeypatch.setattr(C, "BRep_Tool", Tool)
    vertices, faces = C.tessellate(shape)
    np.testing.assert_allclose(vertices[faces], expected_v[expected_f])
