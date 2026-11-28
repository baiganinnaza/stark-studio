"""Отправка на очки по USB: настоящий конвейер + поддельный adb, который пишет «память очков» в папку."""
import hashlib
import json
import sys
import zipfile

import pytest

from stark_studio import device as D
from stark_studio import project as P

FAKE_ADB = r'''
import json, os, shutil, sys
from pathlib import Path
a = sys.argv[1:]
if a[:1] == ["-s"]:
    a = a[2:]
with open(os.environ["FAKE_ADB_LOG"], "a") as f:
    f.write(json.dumps(a) + "\n")
root = Path(os.environ["FAKE_ADB_ROOT"])
dev = lambda p: root / p.lstrip("/")
state = os.environ.get("FAKE_ADB_STATE", "device")
if a[:1] == ["devices"]:
    print("List of devices attached")
    print(f"RKG0001  {state} usb:1-1 product:glasses model:Rokid_Glasses device:rk transport_id:1")
elif a[:3] == ["shell", "dumpsys", "package"]:
    print("    versionName=0.2.0" if os.environ.get("FAKE_ADB_APP") else "")
elif a[:1] == ["push"]:
    dev(a[2]).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(a[1], dev(a[2]))
    print("1 file pushed")
elif a[:2] == ["shell", "mkdir"]:
    dev(a[-1]).mkdir(parents=True, exist_ok=True)
elif a[:2] == ["shell", "mv"]:
    os.replace(dev(a[-2]), dev(a[-1]))
elif a[:3] == ["shell", "am", "start"]:
    print("Starting: Intent { cmp=app.stark.rokid/.MainActivity }")
elif a[:1] == ["install"]:
    print("Performing Streamed Install\nSuccess")
'''


@pytest.fixture()
def adb(tmp_path, monkeypatch):
    script = tmp_path / "adb"
    script.write_text(f"#!{sys.executable}\n{FAKE_ADB}")
    script.chmod(0o755)
    monkeypatch.setenv("STARK_ADB", str(script))
    monkeypatch.setenv("FAKE_ADB_LOG", str(tmp_path / "adb.log"))
    monkeypatch.setenv("FAKE_ADB_ROOT", str(tmp_path / "glasses"))
    monkeypatch.setenv("FAKE_ADB_APP", "1")

    def calls():
        return [json.loads(x) for x in (tmp_path / "adb.log").read_text().splitlines()]
    return tmp_path / "glasses", calls


def test_send_project_to_glasses(proj, adb):
    root, calls = adb
    blob, errors, _ = P.export(proj["id"])
    assert not errors
    r = D.send_package(blob, proj["id"], None)
    assert r["model"] == "Rokid Glasses" and r["file"].endswith(".stark")
    on_glasses = root / D.INBOX.lstrip("/") / r["file"]
    assert hashlib.sha256(on_glasses.read_bytes()).hexdigest() == r["sha256"]
    assert not on_glasses.with_name(r["file"] + ".part").exists()      # недописанный файл не остаётся
    assert "steps.json" in zipfile.ZipFile(on_glasses).namelist()
    last = calls()[-1]                                                  # открыть пакет с проверкой sha256
    assert last[:3] == ["shell", "am", "start"] and D.ACTION_OPEN in last
    assert last[last.index("file") + 1] == r["file"] and last[last.index("sha256") + 1] == r["sha256"]


def test_glasses_errors_are_clear(proj, adb, monkeypatch):
    monkeypatch.delenv("FAKE_ADB_APP")
    with pytest.raises(D.DeviceError, match="нет приложения Stark"):
        D.send_package(b"x", "p", None)
    monkeypatch.setenv("FAKE_ADB_STATE", "unauthorized")
    with pytest.raises(D.DeviceError, match="отладку по USB"):
        D.send_package(b"x", "p", None)


def test_glasses_http_api(proj, adb):
    from fastapi.testclient import TestClient
    from stark_studio.server import app
    c = TestClient(app)
    g = c.get("/api/glasses").json()
    assert g["devices"][0]["app"] == "0.2.0"
    r = c.post(f"/api/projects/{proj['id']}/glasses", json={"serial": "RKG0001"})
    assert r.status_code == 200 and r.json()["size"] > 1000
    assert c.post(f"/api/projects/{proj['id']}/glasses", json={"serial": "OTHER"}).status_code == 409


def test_install_app(adb, tmp_path):
    apk = tmp_path / "stark-rokid.apk"
    apk.write_bytes(b"PK")
    assert D.install_app(apk)["app"] == "0.2.0"
