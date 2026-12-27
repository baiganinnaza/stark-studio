"""Exercise the real local Studio HTTP entrypoint with a synthetic fixture only.

Run from a source checkout after installing ./studio[dev]. No customer input, existing
server or persistent workspace can be supplied; the QA approval is for this fixture alone.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

import httpx

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "samples" / "gearbox_module.step"


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def good(response):
    if not 200 <= response.status_code < 300:
        raise RuntimeError(f"{response.request.method} {response.request.url.path}: "
                           f"{response.status_code}: {response.text[:800]}")
    return response


def verify(client, step_path=FIXTURE):
    good(client.get("/"))
    with step_path.open("rb") as stream:
        project = good(client.post("/api/projects",
            files={"file": ("demo-gearbox.step", stream, "application/octet-stream")},
            data={"up_axis": "Z"})).json()
    base = "/api/projects/" + quote(project["id"], safe="")
    check(len(project["parts"]) == 17, "demo fixture must contain 17 part instances")
    steps, hints = project["steps"], project["hints"]
    check(steps and len(steps) == project["stats"]["steps"], "inconsistent step count")
    key = steps[0]["hintKey"]
    # A deliberately incomplete draft is editable, but must never become a publication.
    good(client.put(base + "/steps", json={"steps": steps, "hints": {**hints, "ru": {**hints["ru"], key: ""}},
                                          "expected_version": project["draftVersion"]}))
    project = good(client.get(base)).json()
    approval = {"label": "QA-fixture", "approved_by": "Synthetic release test"}
    blocked = client.post(base + "/publish", json={**approval, "expected_version": project["draftVersion"]})
    check(blocked.status_code == 422, f"blank instruction gate returned {blocked.status_code}, expected 422")
    check(good(client.get(base + "/revisions")).json() == [], "failed publication created a revision")
    # Simulation of human edits only on a known, shipped synthetic demo (not arbitrary input).
    hints["ru"][key] = "Учебный пример: проверьте основание."
    for step in steps:
        if step.get("review"):
            step["reviewResolution"] = {"reviewer": "Synthetic release test",
                "reason": "Учебный стенд: замечание проверено только для теста маршрута публикации."}
    good(client.put(base + "/steps", json={"steps": steps, "hints": hints, "expected_version": project["draftVersion"]}))
    project = good(client.get(base)).json()
    meta = good(client.post(base + "/publish", json={**approval, "expected_version": project["draftVersion"]})).json()
    rev = meta["revision"]
    history = good(client.get(base + "/revisions")).json()
    check(any(row["revision"] == rev for row in history), "revision missing from history")
    fixed = base + "/revisions/" + quote(rev, safe="")
    snapshot = good(client.get(fixed)).json()
    check(snapshot["publication"]["revision"] == rev and snapshot["hints"]["ru"][key] == hints["ru"][key],
          "published instruction or revision differs from approved draft")
    check(good(client.get("/player.html", params={"project": project["id"], "revision": rev})).headers[
          "content-type"].startswith("text/html"), "player did not return HTML")
    mesh = good(client.get(fixed + "/model.glb")).content
    check(mesh.startswith(b"glTF"), "published mesh is not GLB")
    archive = good(client.get(fixed + "/export")).content
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        check(not zf.testzip() and zf.read("model.glb") == mesh, "archive differs from the snapshot")
        check(json.loads(zf.read("hints/ru.json"))[key] == hints["ru"][key], "archive lost the approved hint")
    pdf = good(client.get(fixed + "/pdf")).content
    check(pdf.startswith(b"%PDF-") and b"%%EOF" in pdf[-80:], "incomplete PDF")
    draft = good(client.get(base)).json()
    draft["hints"]["ru"][key] = "Следующая правка только в черновике."
    good(client.put(base + "/steps", json={"steps": draft["steps"], "hints": draft["hints"],
                                          "expected_version": draft["draftVersion"]}))
    check(good(client.get(fixed)).json() == snapshot, "published JSON changed after editing draft")
    check(good(client.get(fixed + "/model.glb")).content == mesh, "published GLB changed")
    check(good(client.get(fixed + "/pdf")).content == pdf, "published PDF changed")
    check(good(client.get(fixed + "/export")).content == archive, "published archive changed")
    return {"fixture": "gearbox_module.step", "parts": len(project["parts"]), "steps": len(steps),
            "revision": rev, "gate_status": blocked.status_code, "model_bytes": len(mesh),
            "pdf_bytes": len(pdf), "package_bytes": len(archive), "immutable_snapshot": True}


@contextmanager
def isolated_server(workdir):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = os.environ.copy()
    env.update({"STARK_WORKSPACE": str(workdir / "projects"), "PYTHONPATH": str(ROOT / "studio"),
                "PYTHONIOENCODING": "utf-8", "ANTHROPIC_API_KEY": "", "OPENROUTER_API_KEY": "",
                "ANTHROPIC_AUTH_TOKEN": ""})
    with (workdir / "server.log").open("w", encoding="utf-8") as log:
        proc = subprocess.Popen([sys.executable, "-m", "stark_studio.cli", "serve", "--host",
                                 "127.0.0.1", "--port", str(port)], stdout=log, stderr=subprocess.STDOUT,
                                env=env, cwd=workdir)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=180, trust_env=False) as client:
                deadline = time.monotonic() + 60
                while True:
                    try:
                        if proc.poll() is None and client.get("/api/projects", timeout=1).status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    if proc.poll() is not None or time.monotonic() >= deadline:
                        log.flush()
                        raise RuntimeError("Studio failed to start:\n" +
                            (workdir / "server.log").read_text(encoding="utf-8", errors="replace")[-1800:])
                    time.sleep(.15)
                yield client
        finally:
            proc.terminate()
            try:
                proc.wait(8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="stark-qa-") as d:
        with isolated_server(Path(d)) as client:
            result = verify(client)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
