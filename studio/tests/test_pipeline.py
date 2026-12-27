import io
import json
import zipfile
from pathlib import Path

import pytest

from stark_studio import project as P
from stark_studio.package import glb_node_names
from stark_studio.samples import write_sample_step


def order(proj):
    n = {p["id"]: p["name"] for p in proj["parts"]}
    return [n[s["parts"][0]].split(":")[0] for s in proj["steps"]]


def test_import_tree(proj):
    names = [p["name"] for p in proj["parts"]]
    assert len(names) == 17
    assert "Основание" in names and "Крышка корпуса" in names  # кириллица из STEP читается
    assert proj["stats"]["uniqueShapes"] == 10                  # болты = экземпляры одной сетки
    fast = [p for p in proj["parts"] if "fastener" in p["tags"]]
    assert len(fast) == 8


def test_assembly_order_is_physical(proj):
    o = order(proj)
    assert o[0] == "Основание"
    assert o.index("Подшипник 6201") < o.index("Вал") < o.index("Шестерня Z40")
    # корпус-рамка ставится раньше своего содержимого или после, но всегда до крышки
    assert o.index("Корпус") < o.index("Крышка корпуса") and o.index("Шестерня Z40") < o.index("Крышка корпуса")
    assert o.index("Крышка корпуса") < o.index("Маховик")
    assert o.index("Корпус") < o.index("Кронштейн")
    assert proj["stats"]["interferences"] == []


def test_fasteners_attached_to_their_part(proj):
    n = {p["id"]: p["name"] for p in proj["parts"]}
    by_main = {n[s["parts"][0]].split(":")[0]: s for s in proj["steps"]}
    cover = by_main["Крышка корпуса"]
    assert [f["qty"] for f in cover["fasteners"]] == [4] and "M6" in cover["fasteners"][0]["name"]
    bracket = by_main["Кронштейн"]
    assert len(bracket["parts"]) == 2 and bracket["fasteners"][0]["qty"] == 4
    # болты M4 ставятся горизонтально (по ±X), а не сверху
    for path in bracket["fasteners"][0]["partPaths"].values():
        start = path[0]
        assert abs(start[0]) > 0.03 and abs(start[1]) < 1e-6


def test_insert_paths_point_up_for_vertical_parts(proj):
    for s in proj["steps"]:
        assert s["insertPath"][1] == [0.0, 0.0, 0.0]
    housing = next(s for s in proj["steps"] if "Корпус" in s["title"])
    assert housing["insertPath"][0][1] >= 0.04  # glTF Y вверх, метры


def test_export_stark(proj):
    blob, errors, warnings = P.export(proj["id"])
    assert errors == []
    z = zipfile.ZipFile(io.BytesIO(blob))
    assert {"manifest.json", "model.glb", "steps.json", "hints/ru.json"} <= set(z.namelist())
    steps = json.loads(z.read("steps.json"))
    assert steps["formatVersion"] == 1
    nodes = glb_node_names(z.read("model.glb"))
    assert {p["id"] for p in steps["parts"]} <= nodes
    hints = json.loads(z.read("hints/ru.json"))
    assert all(len(hints[s["hintKey"]]) <= 80 for s in steps["steps"])


def test_edit_reorder_keeps_hints(proj):
    steps = proj["steps"]
    hints = proj["hints"]
    last_key = steps[-1]["hintKey"]
    hints["ru"][last_key] = "Наденьте маховик на вал"
    steps = [steps[-1]] + steps[:-1]
    data = P.update_steps(proj["id"], steps, hints)
    assert data["steps"][0]["id"] == "S01" and data["steps"][0]["hintKey"] == last_key
    assert data["hints"]["ru"][last_key] == "Наденьте маховик на вал"


def test_validation_blocks_missing_hint(proj):
    hints = proj["hints"]
    hints["ru"][proj["steps"][0]["hintKey"]] = ""
    P.update_steps(proj["id"], proj["steps"], hints)
    blob, errors, _ = P.export(proj["id"])
    assert blob is None and any("подсказки" in e for e in errors)


def test_http_api(ws, sample_step):
    from fastapi.testclient import TestClient
    from stark_studio.server import app
    c = TestClient(app)
    with open(sample_step, "rb") as f:
        r = c.post("/api/projects", files={"file": ("gearbox.step", f, "application/octet-stream")})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert c.get(f"/api/projects/{pid}/model.glb").status_code == 200
    r = c.post(f"/api/projects/{pid}/hints", json={"lang": "kk"})
    assert r.json()["source"] == "template"
    r = c.get(f"/api/projects/{pid}/export")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert c.get("/").status_code == 200
    assert c.get("/api/projects/../etc").status_code == 404


def test_rename_delete_thumb_and_partial_hints(ws, sample_step):
    from fastapi.testclient import TestClient
    from stark_studio.server import app
    c = TestClient(app)
    a, b = P.create_project(sample_step, "a.step"), P.create_project(sample_step, "b.step")
    url = f"/api/projects/{a['id']}"
    assert c.patch(url, json={"name": "  "}).status_code == 400
    assert c.patch(url, json={"name": "Редуктор  цеха 4"}).json()["name"] == "Редуктор цеха 4"
    assert P.load(a["id"])["id"] == a["id"]

    png = b"\x89PNG\r\n\x1a\n" + b"0" * 50
    assert c.put(url + "/thumb.png", content=b"<svg>").status_code == 400
    assert c.get(url + "/thumb.png").status_code == 404
    assert c.put(url + "/thumb.png", content=png).status_code == 200
    assert c.get(url + "/thumb.png").content == png

    # генерация не трогает написанное руками, если просили только пустые; keys — только выбранные шаги
    k1, k2, k3 = [s["hintKey"] for s in a["steps"][:3]]
    hints = {"ru": {**a["hints"]["ru"], k1: "Моя подсказка", k2: "", k3: "Тоже моя"}}
    c.put(url + "/steps", json={"steps": a["steps"], "hints": hints})
    row = next(p for p in c.get("/api/projects").json() if p["id"] == a["id"])
    assert row["noHint"] == 1 and row["thumb"] and row["updatedAt"]
    r = c.post(url + "/hints", json={"lang": "ru", "only_missing": True}).json()["project"]["hints"]["ru"]
    assert r[k1] == "Моя подсказка" and r[k2].startswith("Установите")
    r = c.post(url + "/hints", json={"lang": "ru", "keys": [k1]}).json()["project"]["hints"]["ru"]
    assert r[k1].startswith("Установите") and r[k3] == "Тоже моя"
    assert c.post(url + "/hints", json={"lang": "ru", "only_missing": True}).json()["source"] == "nothing"

    assert c.delete(url).status_code == 200
    assert not P.project_dir(a["id"]).exists() and c.get(url).status_code == 404
    assert [p["id"] for p in c.get("/api/projects").json()] == [b["id"]]
    assert c.delete("/api/projects/..").status_code in (404, 405) and P.workspace().exists()


def test_nuts_before_bolts_and_separate_step(ws, tmp_path):
    """Болт с гайкой снизу: в сборке сначала болт сверху, затем гайка снизу отдельным шагом."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from stark_studio import samples as S

    def cyl(z, r, h):
        return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), r, h).Shape()
    plate = BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(gp_Pnt(-30, -30, 10), 60, 60, 8).Shape(), cyl(9, 3.2, 10)).Shape()
    bracket = BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(gp_Pnt(-15, -15, 18), 30, 30, 6).Shape(), cyl(17, 3.2, 8)).Shape()
    bolt = BRepAlgoAPI_Fuse(cyl(4, 3.0, 20.5), cyl(24.5, 5, 4)).Shape()
    nut = BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(gp_Pnt(-5, -5, 5), 10, 10, 4.5).Shape(), cyl(4, 3.2, 6)).Shape()
    orig = S.build_shapes
    from OCP.gp import gp_Trsf
    S.build_shapes = lambda: [("Плита", plate, (0.6, 0.6, 0.6), [gp_Trsf()]),
                              ("Уголок", bracket, (0.2, 0.4, 0.8), [gp_Trsf()]),
                              ("Болт M6", bolt, (0.1, 0.1, 0.1), [gp_Trsf()]),
                              ("Гайка M6", nut, (0.9, 0.9, 0.1), [gp_Trsf()])]
    try:
        f = S.write_sample_step(tmp_path / "bolt_nut.step")
    finally:
        S.build_shapes = orig
    d = P.create_project(f, "bolt_nut.step")
    n = {p["id"]: p["name"] for p in d["parts"]}
    titles = [s["title"] for s in d["steps"]]
    assert [n[s["parts"][0]] for s in d["steps"]][:2] == ["Плита", "Уголок"], titles
    assert d["steps"][1]["fasteners"][0]["name"] == "Болт M6", titles
    nut_step = d["steps"][2]
    assert n[nut_step["parts"][0]] == "Гайка M6", titles
    assert nut_step["insertPath"][0][1] < 0  # гайка подводится снизу


def test_captured_part_goes_in_as_one_unit(ws, tmp_path):
    """Вкладыш заперт внутри закрытой коробки: по одной ни одна деталь не выходит, а вместе выходят.
    Планировщик находит узел по графу блокировки, а не вынимает деталь силой."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt, gp_Trsf
    from stark_studio import samples as S
    from stark_studio.planner import GROUP_REVIEW

    box = BRepAlgoAPI_Cut(BRepPrimAPI_MakeBox(gp_Pnt(-20, -20, 0), 40, 40, 20).Shape(),
                          BRepPrimAPI_MakeBox(gp_Pnt(-15, -15, 5), 30, 30, 10).Shape()).Shape()
    insert = BRepPrimAPI_MakeBox(gp_Pnt(-10, -10, 7), 20, 20, 6).Shape()
    lid = BRepPrimAPI_MakeBox(gp_Pnt(-20, -20, 20), 40, 40, 4).Shape()
    orig = S.build_shapes
    S.build_shapes = lambda: [("Коробка", box, (0.6, 0.6, 0.6), [gp_Trsf()]),
                              ("Вкладыш", insert, (0.9, 0.5, 0.1), [gp_Trsf()]),
                              ("Крышка", lid, (0.2, 0.4, 0.8), [gp_Trsf()])]
    try:
        f = S.write_sample_step(tmp_path / "captured.step")
    finally:
        S.build_shapes = orig
    d = P.create_project(f, "captured.step")
    n = {p["id"]: p["name"] for p in d["parts"]}
    titles = [s["title"] for s in d["steps"]]
    assert len(d["steps"]) == 2, titles
    unit, last = d["steps"]
    assert sorted(n[p] for p in unit["parts"]) == ["Вкладыш", "Коробка"], titles
    assert unit["review"] == GROUP_REVIEW and unit["title"].startswith("Установить узел:"), titles
    assert [n[p] for p in last["parts"]] == ["Крышка"], titles
    assert not any(s.get("review") == "не вынимается по прямой" for s in d["steps"]), titles


def test_openrouter_hints(proj, monkeypatch):
    """Подсказки через OpenRouter: провайдер выбирается по ключу, в запрос уходят только названия."""
    from stark_studio import hints as H

    sent = {}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        body = json.loads(req.data)
        sent.update(body=body, auth=req.headers.get("Authorization"), url=req.full_url)
        payload = json.loads(body["messages"][0]["content"].split("\n\n", 1)[1])
        answer = {s["key"]: "Подсказка OR" for s in payload}
        return Resp(json.dumps({"choices": [{"message": {"content": json.dumps(answer, ensure_ascii=False)},
                                             "finish_reason": "stop"}]}).encode())

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setattr(H.urllib.request, "urlopen", fake_urlopen)
    assert H.llm_provider() == "openrouter"
    data, src = P.regenerate_hints(proj["id"], "en", use_llm=True)
    assert src == "llm"
    assert set(data["hints"]["en"].values()) == {"Подсказка OR"}
    assert sent["auth"] == "Bearer sk-or-test" and sent["url"] == H.OPENROUTER_URL
    assert sent["body"]["model"] == H.DEFAULT_MODELS["openrouter"]
    assert "STEP" not in sent["body"]["messages"][0]["content"]  # без геометрии и файла

    monkeypatch.setenv("STARK_LLM_PROVIDER", "nope")
    _, src = P.regenerate_hints(proj["id"], "en", use_llm=True)
    assert src.startswith("template")


def test_part_is_freed_after_unit_leaves(ws, tmp_path):
    """Брусок в ванне накрыт узлом (короб с запертым вкладышем). Когда узел вышел, брусок свободен:
    кэш «упирается в X» не должен помнить детали ушедшего узла."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt, gp_Trsf
    from stark_studio import samples as S

    def block(r, z, h):
        return BRepPrimAPI_MakeBox(gp_Pnt(-r, -r, z), 2 * r, 2 * r, h).Shape()
    # ванна с закрытой полостью в дне: пока в ней вставка, сама ванна никуда не выходит
    tub = BRepAlgoAPI_Cut(BRepAlgoAPI_Cut(block(30, 0, 60), block(22, 20, 41)).Shape(), block(15, 5, 10)).Shape()
    shapes = [("Ванна", tub), ("Вставка дна", block(10, 7, 6)), ("Брусок", block(20, 20, 8)),
              ("Короб", BRepAlgoAPI_Cut(block(20, 28, 20), block(15, 33, 10)).Shape()), ("Вкладыш", block(10, 35, 6))]
    orig = S.build_shapes
    S.build_shapes = lambda: [(n, s, (0.5, 0.5, 0.5), [gp_Trsf()]) for n, s in shapes]
    try:
        f = S.write_sample_step(tmp_path / "unit_over_part.step")
    finally:
        S.build_shapes = orig
    d = P.create_project(f, "unit_over_part.step")
    n = {p["id"]: p["name"] for p in d["parts"]}
    got = [sorted(n[p] for p in s["parts"]) for s in d["steps"]]
    assert got == [["Ванна", "Вставка дна"], ["Брусок"], ["Вкладыш", "Короб"]], got
    assert not d["steps"][1].get("review"), d["steps"][1]
