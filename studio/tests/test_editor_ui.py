"""Кнопки редактора в настоящем браузере: передача на очки (Wi‑Fi, QR, кабель) и экспорт.

Сервер настоящий, «очки» поддельные: по Wi‑Fi это HTTP-клиент протокола spec/stark-link-v1.md,
по кабелю — тот же поддельный adb, что и в test_glasses.py.

Нужны `pip install playwright` и Chromium: `playwright install chromium-headless-shell`
или путь к готовому браузеру в STARK_TEST_BROWSER. Без них тесты пропускаются.
"""
import hashlib
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest

from stark_studio import device as D
from stark_studio import link as L
from stark_studio import project as P
from stark_studio.package import read_stark
from test_glasses import adb  # noqa: F401  (фикстура)

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(executable_path=os.environ.get("STARK_TEST_BROWSER") or None,
                                  args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        except sync_api.Error as e:
            pytest.skip(f"нет браузера для тестов редактора: {str(e).splitlines()[0]}")
        yield b
        b.close()


@pytest.fixture()
def hub(tmp_path, monkeypatch):
    """Передача по Wi‑Fi выключена; порт свободный, чтобы не мешать запущенной Studio."""
    monkeypatch.setenv("STARK_LINK_ADVERTISE", "127.0.0.1")
    (tmp_path / "link").mkdir()
    h = L.LinkHub(state_dir=tmp_path / "link")
    h.port, h.host = 0, "127.0.0.1"
    monkeypatch.setattr(L, "hub", h)
    yield h
    h.stop()


@pytest.fixture()
def no_adb(monkeypatch):
    monkeypatch.setattr(D, "list_devices", lambda: [])


@pytest.fixture()
def server(hub):
    import uvicorn
    from stark_studio.server import app
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    srv = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    th = threading.Thread(target=srv.run, kwargs={"sockets": [s]}, daemon=True)
    th.start()
    while not srv.started:
        assert th.is_alive()
        time.sleep(0.01)
    yield f"http://127.0.0.1:{s.getsockname()[1]}"
    srv.should_exit = True
    th.join(10)


class Ui:
    """Действия инженера. Разметка редактора известна только этому классу."""

    def __init__(self, page, base, pid):
        self.page, self.errors = page, []
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        page.add_init_script(f"localStorage.setItem('stark.lastProject', {json.dumps(pid)})")
        page.goto(f"{base}/#p={pid}")
        page.wait_for_selector("#stepList > *")
        self.idle()

    def idle(self):
        self.page.wait_for_selector("#busy", state="hidden")

    def status(self, pattern):
        self.page.wait_for_function("p => new RegExp(p).test(document.getElementById('status').textContent)", arg=pattern)
        self.idle()
        return self.page.text_content("#status")

    def set_hint(self, step, text):
        self.page.click(f"#stepList > :nth-child({step})")
        self.page.fill("#detail textarea >> nth=0", text)

    def send(self):
        self.page.click("#glassesBtn")

    def export(self):
        with self.page.expect_download() as d:
            self.page.click("#exportBtn")
        return d.value

    def open_link(self):
        if not self.page.is_visible("#linkDlg"):
            self.page.click("#linkBtn")

    def close_link(self):
        self.page.click("#linkDlg .x")

    def start_link(self):
        self.open_link()
        self.page.click("#linkStart")
        self.page.wait_for_function("() => { const i = document.getElementById('qrImg'); return i.complete && i.naturalWidth > 0; }")
        self.idle()
        return self.page.text_content("#pairUrl")

    def reset_link(self):
        old = self.page.text_content("#pairUrl")
        self.page.click("#linkReset")
        self.page.wait_for_function("u => document.getElementById('pairUrl').textContent !== u", arg=old)
        return self.page.text_content("#pairUrl")


@pytest.fixture()
def ui(browser, server, proj):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True, reduced_motion="reduce")
    u = Ui(ctx.new_page(), server, proj["id"])
    yield u
    ctx.close()
    assert not u.errors, u.errors


class Glasses:
    """Очки: разобрали QR и опрашивают Studio, как WifiLink в player/rokid."""

    def __init__(self, pair_url):
        self.base, self.token = re.fullmatch(r"(http://[^/]+)/s/([\w-]+)", pair_url).groups()

    def get(self, path):
        req = urllib.request.Request(self.base + path, headers={"X-Stark-Token": self.token, "X-Stark-Device": "Rokid тест".encode().decode("latin-1")})
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.read()

    def current(self):
        return json.loads(self.get("/api/v1/current"))["package"]

    def download(self, tmp_path):
        data, cur = self.get("/api/v1/current.stark"), self.current()
        assert hashlib.sha256(data).hexdigest() == cur["sha256"]
        f = tmp_path / "got.stark"
        f.write_bytes(data)
        return read_stark(f)


def test_wifi_from_qr_to_glasses(ui, hub, proj, no_adb, tmp_path):
    g = Glasses(ui.start_link())
    assert g.current() is None                                     # пока не нажали «На очки», отдавать нечего
    ui.page.wait_for_function("() => document.getElementById('linkDevices').textContent.includes('Rokid')")
    ui.close_link()

    ui.set_hint(2, "Запрессуйте подшипник")                        # правка уходит вместе с отправкой
    ui.send()
    assert "ерси" in ui.status("Wi‑Fi: версия 1|версия 1")
    pkg = g.download(tmp_path)
    assert pkg["manifest"]["productId"] == proj["id"]
    key = pkg["steps"]["steps"][1]["hintKey"]
    assert pkg["hints"]["ru"][key] == "Запрессуйте подшипник"
    assert len(pkg["steps"]["steps"]) == len(proj["steps"])

    ui.set_hint(1, "Положите основание на стол")                   # правка без отправки на очки не попадает
    time.sleep(1.5)
    assert g.current()["version"] == 1 and hub.current()[0]["version"] == 1
    ui.send()
    ui.status("версия 2")
    assert "Положите основание на стол" in g.download(tmp_path)["hints"]["ru"].values()


def test_wifi_dialog_send_reset_and_stop(ui, hub, no_adb):
    g = Glasses(ui.start_link())
    ui.page.click("#linkSend")
    ui.status("версия 1")
    assert g.current()["steps"] == 8
    g2 = Glasses(ui.reset_link())
    with pytest.raises(urllib.error.HTTPError, match="403"):      # старый QR больше не действует
        g.current()
    assert g2.current()["version"] == 1
    ui.open_link()
    ui.page.click("#linkStop")
    ui.page.wait_for_selector("#linkStart")
    assert not hub.running


def test_usb_cable(ui, hub, adb):  # noqa: F811
    root, _ = adb
    inbox = root / D.INBOX.lstrip("/")
    ui.send()
    assert "по кабелю" in ui.status("кабел")
    sig = json.loads((inbox / "current.json").read_text())
    assert hashlib.sha256((inbox / sig["file"]).read_bytes()).hexdigest() == sig["sha256"]
    assert not hub.running and hub.current()[0] is None            # кабель сам Wi‑Fi не включает


def test_usb_and_wifi_together(ui, hub, adb):  # noqa: F811
    root, _ = adb
    g = Glasses(ui.start_link())
    ui.close_link()
    ui.send()
    msg = ui.status("кабел")
    assert "Wi‑Fi" in msg and g.current()["version"] == 1
    link = json.loads((root / D.INBOX.lstrip("/") / "link.json").read_text())
    assert link["token"] == g.token                                # по кабелю очки получили и доступ по Wi‑Fi


def test_nowhere_to_send(ui, hub, no_adb):
    ui.send()
    ui.status("Не отправлено")
    ui.page.wait_for_selector("#linkDlg #linkStart")               # сразу предложено включить Wi‑Fi
    assert hub.current()[0] is None


def test_missing_hint_blocks_sending(ui, hub, no_adb):
    ui.start_link()
    ui.close_link()
    ui.set_hint(3, "")
    ui.send()
    ui.status("подсказк")
    assert hub.current()[0] is None


def test_export_file(ui, proj, tmp_path):
    ui.set_hint(1, "Основание на стол")
    d = ui.export()
    assert d.suggested_filename == f"{proj['id']}.stark"
    d.save_as(tmp_path / "x.stark")
    pkg = read_stark(tmp_path / "x.stark")
    assert "Основание на стол" in pkg["hints"]["ru"].values()
    assert P.load(proj["id"])["hints"]["ru"] == pkg["hints"]["ru"]
