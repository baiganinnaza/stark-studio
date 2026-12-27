"""Publication output tests using the included civilian gearbox, without a live service."""
import io
import json
from pathlib import Path
import shutil
import struct
import subprocess
import zipfile

import pytest
from PIL import Image

from stark_studio.deliverables import _AMBER, _CYAN, _scene, _step_image, render_pdf

ROOT = Path(__file__).resolve().parents[2]
EDITOR = ROOT / "studio/stark_studio/editor"


def snapshot():
    with zipfile.ZipFile(ROOT / "samples/gearbox_module.stark") as z:
        data = json.loads(z.read("steps.json"))
        data.update(id="gear", name="Редуктор <учебный> & вал", hints={"ru":json.loads(z.read("hints/ru.json"))},
                    publication={"revision":"rev-1","label":"Пилот", "approvedBy":"Технолог", "createdAt":"2026-12-27"})
        return data, z.read("model.glb")


def test_real_geometry_and_highlight():
    p, glb = snapshot()
    scene = _scene(glb)
    s = next(s for s in p["steps"] if s.get("fasteners"))
    ids = [(pid,_CYAN) for pid in s["parts"]] + [(pid,_AMBER) for f in s["fasteners"] for pid in f["partIds"]]
    im = Image.open(_step_image(scene,ids))
    colors = im.getcolors(maxcolors=100_000)
    assert colors and sum(n for n,(r,g,b) in colors if b>r+40)>100
    assert sum(n for n,(r,g,b) in colors if r>b+40)>10
    assert _step_image(scene,[("not-present",_CYAN)]) is None


def test_draft_not_rendered():
    p, _ = snapshot()
    del p["publication"]
    with pytest.raises(ValueError, match="опубликованная"):
        render_pdf(p)


def test_pdf_images_each_step_and_embedded_font():
    p, glb = snapshot()
    pdf = render_pdf(p,glb)
    assert pdf.startswith(b"%PDF-")
    assert pdf.count(b"/Subtype /Image") >= len(p["steps"]) + 1
    assert b"/FontFile2" in pdf and b"/ToUnicode" in pdf


@pytest.mark.skipif(not shutil.which("pdftotext"), reason="optional Poppler")
def test_unicode_and_unbounded_author_text(tmp_path):
    p, _ = snapshot()
    p["steps"] = p["steps"][:1]
    p["steps"][0]["checks"] = ["Проверить зазор < 2 мм."]*100 + ["Конец проверки."]
    path = tmp_path/"output.pdf"
    path.write_bytes(render_pdf(p))
    text = subprocess.check_output(["pdftotext", "-enc", "UTF-8", str(path), "-"]).decode()
    for expected in ["Редуктор <учебный> & вал", "rev-1", "Конец проверки.", "Изображение деталей этого шага недоступно."]:
        assert expected in " ".join(text.split())
    assert " ".join(text.split()).count("Проверить зазор < 2 мм.") == 100


def test_glb_rejects_references():
    metadata = json.dumps({"buffers":[{"uri":"https://example.invalid/data.bin"}]}).encode()
    fake = struct.pack("<4s4I",b"glTF",2,20+len(metadata),len(metadata),0x4e4f534a)+metadata
    with pytest.raises(ValueError,match="external"):
        _scene(fake)


def test_player_has_no_mutating_api_or_remote_assets():
    js = (EDITOR/"player.js").read_text()
    model = (EDITOR/"player-scene.js").read_text()
    html = (EDITOR/"player.html").read_text()
    assert "/revisions/" in js and "meta?.revision !== rev" in js
    assert "/publish" not in js
    assert all(v not in html+js+model for v in ("http://","https://","innerHTML","sessionStorage","localStorage"))


def test_explicit_draft_does_not_inherit_approval(tmp_path):
    p, _ = snapshot()
    if not shutil.which("pdftotext"):
        pytest.skip("optional Poppler")
    p["sourceReference"]="https://example.invalid/assembly"
    p["sourceLicense"]="Fixture license"
    path=tmp_path/"draft.pdf"
    path.write_bytes(render_pdf(p,draft=True))
    text=subprocess.check_output(["pdftotext","-enc","UTF-8",str(path),"-"]).decode()
    assert "ОПУБЛИКОВАНО В STARK" not in text
    assert "НЕ ДЛЯ ПРОИЗВОДСТВА" in text
    assert "https://example.invalid/assembly" in text
    assert "Fixture license" in text
    assert "ГОСТ 3.1105-2011" in text
    for sheet in text.split("\f"):
        if sheet.strip(): assert "НЕ ДЛЯ ПРОИЗВОДСТВА" in sheet

def test_depth_ordering_independent_of_face_centroid():
    import numpy as np
    from stark_studio.deliverables import _rasterize_gray
    # Coincident faces at different depths: the nearer one must cover the further face.
    faces=np.array([[[0,0,1],[1,0,1],[0,1,1]],[[0,0,0],[1,0,0],[0,1,0]]],float)
    a=np.array(_rasterize_gray(faces,np.array([35,180],dtype="uint8"),100,100))
    assert (a==35).sum()>100
    assert not (a==180).any()


def test_overview_hide_requires_explicit_or_unique_cover():
    from stark_studio.deliverables import _overview_hidden_parts
    parts={"P1":{"name":"Cover:1"},"P2":{"name":"Circuit board"}}
    assert _overview_hidden_parts({},parts)==["P1"]
    assert _overview_hidden_parts({"overviewHiddenParts":[]},parts)==[]
    assert _overview_hidden_parts({"overviewHiddenParts":["invalid"]},parts)==[]
    assert _overview_hidden_parts({"overviewHiddenParts":["P2"]},parts)==["P2"]
    assert _overview_hidden_parts({},dict(parts,P3={"name":"Top cover"}))==[]
    assert _overview_hidden_parts({},dict(P1={"name":"Cover mount"},P2={"name":"Internal assembly"}))==[]
