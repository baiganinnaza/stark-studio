"""Планировщик 1.0: равновесие под весом, порядок крепежа, доступ ключа, честные подсказки."""
import sys
from pathlib import Path

import numpy as np
import pytest
import trimesh
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf

from stark_studio import hints as H
from stark_studio import instruct as I
from stark_studio import project as P
from stark_studio import samples as S
from stark_studio.cad_import import read_step
from stark_studio.geometry import PartGeom, normalize, part_geoms
from stark_studio.physics import Physics

sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))
from verify_plan import replay  # noqa: E402


def _geom(pid, size, at):
    m = trimesh.creation.box(size, trimesh.transformations.translation_matrix(at))
    return PartGeom(pid, np.asarray(m.vertices), np.asarray(m.faces), np.array(m.bounds), float(m.volume),
                    np.asarray(m.extents), com=np.asarray(m.center_mass))


def _physics(geoms, contacts, tags=None, inter=(), names=None):
    adj = {p: set() for p in geoms}
    for a, b in contacts:
        adj[a].add(b)
        adj[b].add(a)
    return Physics(geoms, tags or {}, adj, list(inter), names)


def _box(x, y, z, dx, dy, dz):
    return BRepPrimAPI_MakeBox(gp_Pnt(x, y, z), dx, dy, dz).Shape()


def _cyl(x, y, z, r, h):
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y, z), gp_Dir(0, 0, 1)), r, h).Shape()


def _cut(a, *tools):
    for t in tools:
        a = BRepAlgoAPI_Cut(a, t).Shape()
    return a


def _bolt(x, y, z, r, length, head_r, head_h):
    return BRepAlgoAPI_Fuse(_cyl(x, y, z, r, length), _cyl(x, y, z + length, head_r, head_h)).Shape()


@pytest.fixture()
def build(ws, tmp_path, monkeypatch):
    """Собрать STEP из [(имя, форма)] и прогнать конвейер. → (проект, имена, проверка проигрыванием)."""
    def make(shapes):
        monkeypatch.setattr(S, "build_shapes", lambda: [(n, s, (0.5, 0.5, 0.5), [gp_Trsf()]) for n, s in shapes])
        f = S.write_sample_step(tmp_path / "case.step")
        d = P.create_project(f, "case.step")
        asm = read_step(f)
        return d, {p["id"]: p["name"] for p in d["parts"]}, replay(d, part_geoms(asm, normalize(asm)))
    return make


@pytest.mark.parametrize("x, falls", [(0, set()), (24, set()), (26, {"top"}), (60, {"top"})])
def test_overhang_falls_when_mass_centre_leaves_support(x, falls):
    # опора до x = 25: плита длиной 60 стоит, пока её центр масс над опорой
    g = {"base": _geom("base", (50, 50, 20), (0, 0, 10)), "top": _geom("top", (60, 20, 10), (x, 0, 25))}
    contacts = [("base", "top")] if x < 55 else []
    # грузная плита не должна утащить за собой основание: оно прикручено к столу весом
    g["base"].volume *= 100
    assert _physics(g, contacts).unsupported(g) == falls


def test_bolt_holds_an_overhang_only_with_its_nut():
    g = {"base": _geom("base", (50, 50, 20), (0, 0, 10)), "arm": _geom("arm", (80, 20, 10), (35, 0, 25)),
         "bolt": _geom("bolt", (4, 4, 40), (15, 0, 20)), "nut": _geom("nut", (8, 8, 3), (15, 0, 31.5))}
    g["base"].volume *= 100
    tags = {"bolt": ["fastener"], "nut": ["fastener"]}
    ph = _physics(g, [("base", "arm"), ("bolt", "base"), ("bolt", "arm"), ("nut", "bolt"), ("nut", "arm")], tags,
                  names={"bolt": "Болт M4", "nut": "Гайка M4"})
    assert "arm" in ph.unsupported({"base", "arm"})
    assert "arm" in ph.unsupported({"base", "arm", "bolt"})
    assert ph.unsupported(g) == set()


def test_loose_gear_is_reported(proj):
    # в тестовой сборке шестерня надета на вал с зазором 0,2 мм и висит в воздухе: шпонки в модели нет
    gear = next(s for s in proj["steps"] if "Шестерня" in s["title"])
    assert I.LOOSE in gear["checks"] and not gear["review"]
    assert len(proj["stats"]["physics"]["loose"]) == 1
    cover = next(s for s in proj["steps"] if "Крышка" in s["title"])
    assert cover["tool"] == "Шестигранник 5 мм" and I.HOLD not in cover["checks"]
    bracket = next(s for s in proj["steps"] if s["title"].startswith("Установить: Кронштейн"))
    assert bracket["tool"] == "Шестигранник 3 мм" and I.HOLD in bracket["checks"]  # на стенке держится только болтами


def test_sample_replays_without_physical_errors(proj, sample_step):
    asm = read_step(sample_step)
    assert replay(proj, part_geoms(asm, normalize(asm))) == {"blocked": [], "floating": [], "early": []}


def test_hidden_screw_goes_in_with_the_part_that_covers_it(build):
    """Винт прижимает планку к плите, а сверху его закрывает кожух: сначала планка с винтом, потом кожух."""
    plate = _cut(_box(-40, -40, 0, 80, 80, 10), _cyl(0, 0, 2, 2.2, 9))
    bar = _cut(_box(-20, -10, 10, 40, 20, 6), _cyl(0, 0, 9, 2.2, 8))
    shroud = _cut(_box(-30, -30, 10, 60, 60, 30), _box(-25, -25, 9, 50, 50, 21))
    d, n, bad = build([("Плита", plate), ("Планка", bar), ("Кожух", shroud), ("Винт M4x14 DIN 912", _bolt(0, 0, 2.5, 2, 13.5, 3.5, 4))])
    got = [([n[p] for p in s["parts"]], [f["name"] for f in s["fasteners"]]) for s in d["steps"]]
    assert got == [(["Плита"], []), (["Планка"], ["Винт M4x14 DIN 912"]), (["Кожух"], [])], got
    assert not any(bad.values()), bad


def test_no_room_for_the_key_is_flagged(build):
    """Над головкой винта полка в 12 мм: винт длиной 6 мм вынуть можно, а плечо ключа (20 мм) не влезает."""
    plate = _cut(_box(-40, -40, 0, 80, 80, 20), _cyl(0, 0, 14.9, 2.2, 6))
    bar = _cut(_box(-10, -10, 20, 20, 20, 2), _cyl(0, 0, 19, 2.2, 4))
    shelf = BRepAlgoAPI_Fuse(_box(-40, -40, 20, 10, 80, 18), _box(-40, -40, 38, 80, 80, 5)).Shape()
    frame = BRepAlgoAPI_Fuse(plate, shelf).Shape()
    d, n, _ = build([("Рама", frame), ("Планка", bar), ("Винт M4x6 DIN 912", _bolt(0, 0, 15, 2, 7, 3.5, 4))])
    step = next(s for s in d["steps"] if s["fasteners"])
    assert step["review"] and step["review"].startswith(I.NO_ACCESS) and "Рама" in step["review"], d["steps"]


@pytest.mark.parametrize("name, tool", [
    ("Болт M6x58 DIN 912:3", "Шестигранник 5 мм"),
    ("socket head cap screw_din_DIN 912 M2 x 8 --- 8N", "Шестигранник 1,5 мм"),
    ("Винт М8 ISO 10642", "Шестигранник 5 мм"),
    ("Гайка M10 DIN 934", "Ключ 17 мм"), ("Hexagon Nut ISO 4032 - M10", "Ключ 16 мм"),
    ("Винт M3x8 ISO 7045", "Крестовая отвёртка PH1"),
    ("Болт M6", None), ("bolt", None), ("Двигатель M42 DIN 912", None),
])
def test_tool_comes_from_the_standard_or_not_at_all(name, tool):
    t = I.tool_for(name)
    assert (I.tool_name(*t) if t else None) == tool


def test_same_file_gives_same_plan(ws, sample_step):
    a, b = (P.run_pipeline(sample_step)[0]["steps"] for _ in range(2))
    assert a == b


def test_invented_numbers_are_rejected(monkeypatch):
    steps = [{"hintKey": k, "parts": ["P1"], "tool": "Шестигранник 5 мм", "checks": [],
              "fasteners": [{"name": "Болт M6x58", "qty": 4, "torqueNm": t}]} for k, t in (("H1", None), ("H2", 9.5), ("H3", None))]
    answer = '{"H1": "Затяните 4 болта M6 моментом 12 Н·м", "H2": "Затяните 4 болта M6 моментом 9,5 Н·м", ' \
             '"H3": "Поставьте крышку, 4 болта M6, ключ 5 мм", "H9": "лишний"}'
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(H, "llm_provider", lambda: "anthropic")
    monkeypatch.setattr(H, "_ask_anthropic", lambda prompt: answer)
    got, src = H.generate_hints("Изделие", steps, {"P1": "Крышка"}, "ru", use_llm=True)
    assert src == "mixed" and set(got) == {"H1", "H2", "H3"}
    assert got["H1"].startswith("Установите: Крышка")  # выдуманный момент: вместо него шаблон
    assert "9,5" in got["H2"] and got["H3"].startswith("Поставьте крышку")


def test_part_with_a_hook_goes_in_with_a_turn(build):
    """Планка лежит в пазу под козырьком: по прямой ни вверх (козырёк), ни вбок (борта паза) не выходит.
    Надо приподнять и вывести вбок."""
    base = _cut(_box(-40, -30, 0, 80, 60, 20), _box(-15, -20, 14, 30, 40, 7))
    roof = BRepAlgoAPI_Fuse(_box(-40, -30, 20, 8, 60, 20), _box(-40, -30, 40, 80, 60, 5)).Shape()
    d, n, bad = build([("Рама", BRepAlgoAPI_Fuse(base, roof).Shape()), ("Планка", _box(-14.8, -19.8, 14, 29.6, 39.6, 8))])
    assert [[n[p] for p in s["parts"]] for s in d["steps"]] == [["Рама"], ["Планка"]]
    step = d["steps"][1]
    assert len(step["insertPath"]) == 3 and step["insertPath"][-1] == [0.0, 0.0, 0.0] and not step["review"], step
    assert step["insertPath"][1][1] > 0.005 and I.BENT in step["checks"]  # сначала над пазом, затем вниз на место
    assert not any(bad.values()), bad
