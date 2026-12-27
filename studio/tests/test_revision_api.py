"""Publication and concurrency regressions; a tiny real GLB isolates the web/persistence contract."""
from concurrent.futures import ThreadPoolExecutor
import io
import json
import zipfile

import pytest
import trimesh
from fastapi.testclient import TestClient
from stark_studio import project as P, revisions as R
from stark_studio.server import app


@pytest.fixture
def draft(ws):
    d = P.project_dir("сборка")
    d.mkdir()
    scene = trimesh.Scene()
    parts, steps = [], []
    for i in range(2):
        k = f"P{i}"
        scene.add_geometry(trimesh.creation.box(), node_name=k, geom_name=k)
        parts.append(dict(id=k, name=k, qty=1, tags=[]))
        steps.append(dict(id=f"S{i+1:02}",hintKey=f"H{i}",parts=[k],title=k,autoTitle=False,
                          fasteners=[],checks=[],review="Проверить посадку" if not i else None))
    (d/"model.glb").write_bytes(scene.export(file_type="glb"))
    data = dict(id=d.name, name="Сборка", parts=parts, steps=steps, stats={},
                hints={"ru":{"H0":"Проверьте опору", "H1":"Добавьте втулку"}})
    P.save(data)
    return TestClient(app), f"/api/projects/{d.name}", data

APPROVE = {"label":"Смена 1", "approved_by":"Ирина"}
ACK = {"reason":"Проверено на учебной сборке", "reviewer":"Ирина"}


def acknowledge(client, url, data):
    data["steps"][0]["reviewResolution"] = ACK.copy()
    response=client.put(url+"/steps",json={"steps":data["steps"],"expected_version":data["draftVersion"]})
    assert response.status_code == 200, response.text
    return response.json()


def test_gated_publication_and_frozen_artifacts(draft):
    c,u,data = draft
    assert c.post(u+"/publish",json=APPROVE).status_code == 422
    updated = acknowledge(c,u,data)
    assert updated["steps"][0]["reviewResolution"]["issue"] == "Проверить посадку"
    r = c.post(u+"/publish",json={**APPROVE,"expected_version":updated["draftVersion"]})
    assert r.status_code == 200,r.text
    rev=r.json()
    assert c.get(u+"/revisions").json() == [rev]
    base=u+"/revisions/"+rev["revision"]
    snap=c.get(base).json()
    assert snap["publication"] == rev
    glb=c.get(base+"/model.glb").content
    blob=c.get(base+"/export").content
    pdf=c.get(base+"/pdf").content
    assert pdf.startswith(b"%PDF-")
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        assert z.read("model.glb")==glb
        assert json.loads(z.read("manifest.json"))["publication"]==rev
        assert json.loads(z.read("steps.json"))["steps"][0]["reviewResolution"]["reviewer"]=="Ирина"
    assert c.patch(u,json={"name":"Новый черновик"}).status_code == 200
    assert c.get(base).json()==snap and c.get(base+"/export").content==blob
    assert c.get(base+"/pdf").content == pdf
    assert c.delete(u).status_code==409
    assert c.get(u+"/revisions/not-a-revision").status_code==404
    assert c.get(u+"/export").status_code==200  # Unicode download filename


def test_step_changes_cannot_silence_planner_or_reuse_old_approval(draft):
    c,u,data = draft
    data["steps"][0]["review"]=None
    saved=c.put(u+"/steps",json={"steps":data["steps"]}).json()
    assert saved["steps"][0]["review"] and c.post(u+"/publish",json=APPROVE).status_code==422
    saved=acknowledge(c,u,saved)
    changed=saved["steps"]
    changed[0]["tool"]="Линейка"
    changed[0]["reviewResolution"]["context"]="client-supplied"
    saved=c.put(u+"/steps",json={"steps":changed}).json()
    assert not saved["steps"][0].get("reviewResolution")
    assert c.post(u+"/publish",json=APPROVE).status_code==422
    fresh=acknowledge(c,u,saved)
    assert c.post(u+"/publish",json=APPROVE).status_code==200
    fresh["steps"].reverse()
    order=c.put(u+"/steps",json={"steps":fresh["steps"]}).json()["steps"]
    assert not order[1].get("reviewResolution")


def test_gate_missing_duplicate_unknown_parts_stale_hints_and_blank_instructions(draft):
    c,u,data = draft
    s=acknowledge(c,u,data)["steps"]
    for altered in ([s[0]], [s[0],dict(s[1],parts=["P0"])],
                    [s[0],dict(s[1],parts=["unknown"])], [s[0],dict(s[1],hintStale=True)]):
        assert c.put(u+"/steps",json={"steps":altered}).status_code==200
        assert c.post(u+"/publish",json=APPROVE).status_code==422
    assert c.put(u+"/steps",json={"steps":s,"hints":{"ru":{}}}).status_code==200
    assert c.post(u+"/publish",json=APPROVE).status_code==422
    assert c.put(u+"/steps",json={"steps":[{"parts":42}]}).status_code==422
    assert c.put(u+"/steps",json={"steps":[s[0],s[0]]}).status_code==422


def test_concurrent_edits_and_local_guards(draft):
    c,u,data=draft
    def save(_):
        return c.put(u+"/steps",json={"steps":data["steps"], "expected_version":data["draftVersion"]}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(save,[1,2]))==[200,409]
    assert c.post(u+"/publish",json={**APPROVE,"expected_version":0}).status_code==409
    assert c.post(u+"/hints",json={"allow_llm":"true"}).status_code==422
    assert c.post(u+"/publish",headers={"Origin":"https://elsewhere.example"},json=APPROVE).status_code==403
    assert c.put(u+"/thumb.png",content=b"too large",headers={"Content-Length":str(2**21)}).status_code==413


def test_corrupt_geometry_and_symlink_are_not_published(draft, tmp_path):
    c,u,data=draft
    p=P.project_dir(data["id"])/"model.glb"
    p.write_bytes(b"invalid")
    assert c.post(u+"/publish",json=APPROVE).status_code==422
    link=P.workspace()/"alias"
    try:
        link.symlink_to(tmp_path,target_is_directory=True)
    except OSError:
        pytest.skip("no symlink privilege")
    assert c.get("/api/projects/alias").status_code==404


def test_translation_changes_invalidate_review(draft):
    c,u,data=draft
    saved=acknowledge(c,u,data)
    payload={"steps":saved["steps"], "hints":{"en":{"H0":"Check the fit"}}}
    changed=c.put(u+"/steps",json=payload).json()
    assert not changed["steps"][0].get("reviewResolution")
    assert c.post(u+"/publish",json=APPROVE).status_code==422
    changed=acknowledge(c,u,changed)
    assert changed["steps"][0].get("reviewResolution")
    regen=c.post(u+"/hints",json={"lang":"en","keys":["H0"],"allow_llm":False}).json()["project"]
    assert not regen["steps"][0].get("reviewResolution")
    assert c.post(u+"/publish",json=APPROVE).status_code==422


def test_pdf_failure_does_not_publish_or_regenerate(draft, monkeypatch):
    from stark_studio import deliverables
    c,u,data=draft
    saved=acknowledge(c,u,data)
    def fail(*_args, **_kwargs):
        raise ValueError("fixture renderer error")
    with monkeypatch.context() as m:
        m.setattr(deliverables,"render_pdf",fail)
        assert c.post(u+"/publish",json=APPROVE).status_code==503
    assert c.get(u+"/revisions").json()==[]
    rev=c.post(u+"/publish",json=APPROVE).json()["revision"]
    folder=R.snapshot(P.project_dir(data["id"]),rev)
    (folder/"instruction.pdf").unlink()  # simulate an old prototype revision
    monkeypatch.setattr(deliverables,"render_pdf",fail)
    assert c.get(u+"/revisions/"+rev+"/pdf").status_code==404
    assert not (folder/"instruction.pdf").exists()


def test_draft_pdf_unapproved_without_revision_and_after_edit(draft):
    c,u,data = draft
    project_dir=P.project_dir(data["id"])
    assert c.get(u+"/revisions").json()==[]
    original = (project_dir/"project.json").read_bytes()
    preview=c.get(u+"/draft.pdf",params={"expected_version":data["draftVersion"]})
    assert preview.status_code==200, preview.text[:200]
    assert preview.content.startswith(b"%PDF-")
    assert "DRAFT.pdf" in preview.headers["content-disposition"]
    assert preview.headers["x-stark-status"]=="draft" and preview.headers["cache-control"]=="no-store"
    assert (project_dir/"project.json").read_bytes()==original
    assert not (project_dir/"revisions").exists()
    assert c.post(u+"/publish",json=APPROVE).status_code==422
    saved=acknowledge(c,u,data)
    rev=c.post(u+"/publish",json=APPROVE).json()["revision"]
    path=u+"/revisions/"+rev+"/pdf"
    frozen=c.get(path).content
    assert c.patch(u,json={"name":"Черновик после выпуска"}).status_code==200
    assert c.get(u+"/draft.pdf",params={"expected_version":saved["draftVersion"]}).status_code==409
    preview=c.get(u+"/draft.pdf")
    assert preview.status_code==200 and preview.content.startswith(b"%PDF-") and preview.content!=frozen
    assert c.get(path).content==frozen
    assert len(c.get(u+"/revisions").json())==1


def test_draft_pdf_can_show_missing_hint_but_not_corrupt_model(draft):
    c,u,data=draft
    data["hints"]["ru"].pop("H0")
    r=c.put(u+"/steps",json={"steps":data["steps"],"hints":data["hints"]})
    assert r.status_code==200
    assert c.get(u+"/draft.pdf").status_code==200
    assert c.post(u+"/publish",json=APPROVE).status_code==422
    (P.project_dir(data["id"])/"model.glb").write_bytes(b"not a GLB")
    result=c.get(u+"/draft.pdf")
    assert result.status_code==422
    assert "повреждены" in result.json()["detail"][0]


def test_draft_pdf_calls_only_draft_renderer(draft, monkeypatch):
    from stark_studio import deliverables
    c,u,data=draft
    # Even if a stale metadata field appeared in an older draft, discard it.
    data["publication"]={"revision":"old","approvedBy":"Old reviewer"}
    P.save(data)
    called={}
    def render(project,model,*,draft=False):
        assert draft and "publication" not in project
        called["draftVersion"]=project["draftVersion"]
        return b"%PDF-fixture"
    monkeypatch.setattr(deliverables,"render_pdf",render)
    assert c.get(u+"/draft.pdf").content==b"%PDF-fixture"
    assert called["draftVersion"]==data["draftVersion"]
    assert c.get(u+"/revisions").json()==[]
