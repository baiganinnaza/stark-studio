"""Отправка на очки по USB: настоящий конвейер + поддельный adb.

Поддельный adb ведёт себя как Rokid Glasses: память очков — папка, `adb install` запрещён,
а «приложение» отвечает на сигнал current.json записью status.json (как Stark Player).
"""
import hashlib
import json
import sys
import zipfile

import pytest

from stark_studio import device as D
from stark_studio import project as P

FAKE_ADB = r'''
import hashlib, json, os, re, shutil, sys
from pathlib import Path
a = sys.argv[1:]
if a[:1] == ["-s"]:
    a = a[2:]
with open(os.environ["FAKE_ADB_LOG"], "a") as f:
    f.write(json.dumps(a) + "\n")
root = Path(os.environ["FAKE_ADB_ROOT"])
dev = lambda p: root / p.lstrip("/")
FILES = "/sdcard/Android/data/app.stark.rokid/files"
app = os.environ.get("FAKE_ADB_APP", "")          # "" нет | "installed" ни разу не открыт | "ok" | "broken"
if app == "ok" or app == "broken":
    dev(FILES).mkdir(parents=True, exist_ok=True)
state = os.environ.get("FAKE_ADB_STATE", "device")
if a[:1] == ["devices"]:
    print("List of devices attached")
    print(f"RKG0001  {state} usb:1-1 product:glasses model:RG_glasses device:glasses transport_id:1")
elif a[:1] == ["install"]:
    print("Performing Streamed Install")
    print("adb: failed to install x.apk: error: not allow package install!", file=sys.stderr)
    sys.exit(1)
elif a[:1] == ["exec-in"]:                         # обход сломанного sync на Rokid: cat > файл
    m = re.fullmatch(r"cat > (\S+)", a[1])
    if not m:
        sys.exit(1)
    dev(m.group(1)).parent.mkdir(parents=True, exist_ok=True)
    dev(m.group(1)).write_bytes(sys.stdin.buffer.read())
elif a[:1] == ["push"]:
    dev(a[2]).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(a[1], dev(a[2]))
    print("1 file pushed")
elif a[:1] == ["shell"]:
    c = a[1]
    if c.startswith("cat "):
        p = dev(c.split()[1])
        if p.is_file():
            sys.stdout.write(p.read_text())
    elif c.startswith("[ -d "):
        if dev(c.split()[2]).is_dir():
            print("yes")
    elif c.startswith("mkdir -p "):
        dev(c.split()[2]).mkdir(parents=True, exist_ok=True)
    elif c.startswith("mv -f "):
        src, dst = c.split()[2:4]
        os.replace(dev(src), dev(dst))
        if dst.endswith("/current.json") and app in ("ok", "broken"):      # «приложение» видит сигнал
            sig = json.loads(dev(dst).read_text())
            sha = hashlib.sha256((dev(dst).parent / sig["file"]).read_bytes()).hexdigest()
            st = {"app": "0.2.0", "requestSha": sig["sha256"],
                  "loadedSha": sha if app == "ok" else None, "error": None if app == "ok" else "Пакет не открылся"}
            dev(FILES + "/status.json").write_text(json.dumps(st))
    elif "pm install" in c:                         # прошивка Rokid не даёт ставить пакеты и через pm
        print("Failure: not allow package install!", file=sys.stderr)
        sys.exit(1)
    elif c.startswith("monkey ") and app == "installed":
        dev(FILES).mkdir(parents=True, exist_ok=True)
        dev(FILES + "/status.json").write_text(json.dumps({"app": "0.2.0", "loadedSha": None}))
'''


@pytest.fixture()
def adb(tmp_path, monkeypatch):
    script = tmp_path / "adb"
    script.write_text(f"#!{sys.executable}\n{FAKE_ADB}")
    script.chmod(0o755)
    monkeypatch.setenv("STARK_ADB", str(script))
    monkeypatch.setenv("FAKE_ADB_LOG", str(tmp_path / "adb.log"))
    monkeypatch.setenv("FAKE_ADB_ROOT", str(tmp_path / "glasses"))
    monkeypatch.setenv("FAKE_ADB_APP", "ok")

    def calls():
        return [json.loads(x) for x in (tmp_path / "adb.log").read_text().splitlines()]
    return tmp_path / "glasses", calls


def test_send_project_to_glasses(proj, adb):
    root, calls = adb
    blob, errors, _ = P.export(proj["id"])
    assert not errors
    r = D.send_package(blob, proj["id"], None)
    assert r["opened"] and r["model"] == "RG glasses" and r["file"].endswith(".stark")
    inbox = root / D.INBOX.lstrip("/")
    assert hashlib.sha256((inbox / r["file"]).read_bytes()).hexdigest() == r["sha256"]
    assert not list(inbox.glob("*.part"))                               # недописанных файлов не остаётся
    assert "steps.json" in zipfile.ZipFile(inbox / r["file"]).namelist()
    assert json.loads((inbox / "current.json").read_text())["sha256"] == r["sha256"]
    shell = [c[1] for c in calls() if c[0] == "shell"]
    assert not any(c.split()[0] in ("am", "pm", "cmd", "dumpsys") for c in shell)   # прошивка их запрещает


def test_first_launch_and_errors(proj, adb, monkeypatch):
    monkeypatch.setenv("FAKE_ADB_APP", "installed")                    # стоит, но ни разу не открыт
    r = D.send_package(b"PK-not-really", "p", None, confirm_sec=0.6)
    assert not r["opened"]                                             # приложение не ответило — не ошибка
    monkeypatch.setenv("FAKE_ADB_APP", "broken")
    with pytest.raises(D.DeviceError, match="не открыли пакет"):
        D.send_package(b"x", "p", None)
    monkeypatch.setenv("FAKE_ADB_APP", "")
    monkeypatch.setenv("FAKE_ADB_ROOT", str(adb[0].parent / "empty"))
    with pytest.raises(D.DeviceError, match="нет Stark"):
        D.send_package(b"x", "p", None)
    monkeypatch.setenv("FAKE_ADB_STATE", "unauthorized")
    with pytest.raises(D.DeviceError, match="отладку по USB"):
        D.send_package(b"x", "p", None)


def test_install_blocked_by_firmware(adb, tmp_path):
    apk = tmp_path / "stark-rokid.apk"
    apk.write_bytes(b"PK")
    with pytest.raises(D.DeviceError, match="через приложение Rokid на телефоне"):
        D.install_app(apk)


def test_glasses_http_api(proj, adb):
    from fastapi.testclient import TestClient
    from stark_studio.server import app
    c = TestClient(app)
    assert c.get("/api/glasses").json()["devices"][0]["state"] == "device"
    r = c.post(f"/api/projects/{proj['id']}/glasses", json={"serial": "RKG0001"})
    assert r.status_code == 200 and r.json()["opened"] and r.json()["size"] > 1000
    assert c.get("/api/glasses").json()["devices"][0]["app"] == "0.2.0"
    assert c.post(f"/api/projects/{proj['id']}/glasses", json={"serial": "OTHER"}).status_code == 409


def test_usb_send_pairs_wifi(proj, adb, tmp_path, monkeypatch):
    """Передача по Wi‑Fi включена: отправка по кабелю заодно кладёт на очки адрес Studio и токен."""
    from fastapi.testclient import TestClient
    from stark_studio import link as L
    from stark_studio.server import app
    root, _ = adb
    monkeypatch.setenv("STARK_LINK_ADVERTISE", "192.168.1.10")
    h = L.LinkHub(state_dir=tmp_path / "link")
    (tmp_path / "link").mkdir()
    monkeypatch.setattr(L, "hub", h)
    c = TestClient(app)
    link_file = root / D.INBOX.lstrip("/") / "link.json"
    r = c.post(f"/api/projects/{proj['id']}/glasses", json={})
    assert r.status_code == 200 and "linkPaired" not in r.json() and not link_file.exists()  # Wi‑Fi выключен
    h.start(port=0, host="127.0.0.1")
    try:
        r = c.post(f"/api/projects/{proj['id']}/glasses", json={})
        assert r.status_code == 200 and r.json()["linkPaired"] is True
        j = json.loads(link_file.read_text())
        assert j == {"urls": [f"http://192.168.1.10:{h.port}"], "token": h.token, "protocol": 1}
    finally:
        h.stop()
