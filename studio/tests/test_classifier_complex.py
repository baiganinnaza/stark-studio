"""Classification regressions found in public civilian manufacturing CAD."""
from types import SimpleNamespace

import numpy as np
import pytest

from stark_studio.classify import classify, is_fastener_name
from stark_studio.geometry import PartGeom


@pytest.mark.parametrize("name", [
    "M3x6 - ISO7380 v1:1", "M3x6 - ISO7380 v1:16",
    "M5x12 ISO 7380-1", "ISO-7380-2", "DIN912",
    "Mounting screw M4", "Hex Socket Cap Screw", "DIN 934 Nut M4",
    "Broaching Nut M3 (kf2-m3-et)", "Болт M6:2",
])
def test_standard_and_named_fasteners(name):
    assert is_fastener_name(name)


@pytest.mark.parametrize("name", [
    "Rear screw support", "Lead screw and handwheel",
    "RearScrewSupport", "Screw mount", "nut housing", "bolt bracket",
    "Bracket for ISO7380", "Screw support DIN 912", "Screw carrier plate",
    "Hex Spacer F/F Threaded M3 (parametric)", "Rubber Foot M4",
    "Panel Mount connector pin", "Опора винта", "Кронштейн под болт",
    "ISO73800", "XISO7380",
])
def test_structure_and_unsupported_standard_not_fastener(name):
    assert not is_fastener_name(name)


@pytest.mark.parametrize("name", [
    "Rear screw support", "RearScrewSupport", "Bolt mounting plate",
    "VFD Enclosure Base v26", "Hex Spacer F/F Threaded M3 (parametric)",
    "Rubber Foot M4", "Lead screw and handwheel", "Корпус гайки", "Screw bracket ISO7380",
])
def test_structural_name_overrides_elongated_geometry(name):
    # Deliberately screw-like proportions: a geometry-only fallback would classify it.
    def geom(pid, lower, upper):
        box = np.array([lower, upper], float)
        ext = box[1] - box[0]
        return PartGeom(pid, np.zeros((0, 3)), np.zeros((0, 3), int),
                        box, float(np.prod(ext)), ext)
    parts = [SimpleNamespace(id="A", name=name), SimpleNamespace(id="B", name="стенд"),
             SimpleNamespace(id="C", name="M3x6 - ISO7380 v1:1")]
    geoms = {"A": geom("A", (0, 0, 0), (4, 4, 10)), "B": geom("B", (-100, -100, 0), (100, 100, 10)),
             "C": geom("C", (0, 0, 15), (5, 5, 19))}
    assert classify(parts, geoms)["A"] == []
    assert classify(parts, geoms)["C"] == ["fastener"]
