"""Очки Rokid по USB-кабелю: поиск adb, список устройств, отправка пакета в Stark Player.

Передача только по кабелю через ADB (отладка по USB на очках), сеть и Wi‑Fi очков не нужны,
сервер Studio остаётся на 127.0.0.1 (NDA). Прошивка Rokid Glasses (YodaOS-Sprite) через adb
разрешает только файловые операции: `am`, `pm`, `dumpsys` и `adb install` запрещены. Поэтому
протокол файловый:

1. пакет пишется в `Android/data/app.stark.rokid/files/inbox/<имя>.stark` (через `.part` + `mv`);
2. рядом пишется сигнал `inbox/current.json` {file, sha256, sentAt};
3. открытое приложение раз в секунду проверяет сигнал, открывает пакет, сверяет sha256
   и отвечает в `files/status.json` (loadedSha или error) — Studio ждёт этот ответ.

Приложение ставится на очки заранее, официальным путём через телефон (см. player/rokid/README.md);
`install_app` пробует `adb install` для устройств, где он разрешён (Rokid Station, телефоны).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

APP_ID = "app.stark.rokid"
FILES = f"/sdcard/Android/data/{APP_ID}/files"
INBOX = f"{FILES}/inbox"
STATUS = f"{FILES}/status.json"
REPO = Path(__file__).resolve().parents[2]
CONFIRM_SEC = 12


class DeviceError(RuntimeError):
    """Понятная пользователю ошибка связи с очками (текст по-русски)."""


def find_adb() -> str | None:
    """adb: $STARK_ADB, PATH, $ANDROID_HOME / $ANDROID_SDK_ROOT, стандартные папки Android SDK."""
    env = os.environ.get("STARK_ADB")
    if env:
        return env if Path(env).is_file() else None
    found = shutil.which("adb")
    if found:
        return found
    exe = "adb.exe" if os.name == "nt" else "adb"
    roots = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"),
             Path.home() / "Android" / "Sdk", Path.home() / "Library" / "Android" / "sdk",
             Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk"]
    for r in roots:
        if r and (Path(r) / "platform-tools" / exe).is_file():
            return str(Path(r) / "platform-tools" / exe)
    return None


def _adb() -> str:
    adb = find_adb()
    if not adb:
        raise DeviceError("Не найден adb. Установите Android SDK Platform-Tools или укажите путь в STARK_ADB.")
    return adb


def _run(args: list[str], serial: str | None = None, timeout: float = 60) -> str:
    cmd = [_adb()] + (["-s", serial] if serial else []) + args
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise DeviceError(f"Очки не ответили за {int(timeout)} с. Проверьте кабель и что очки не уснули.")
    out = (r.stdout or "") + (r.stderr or "")
    if r.returncode != 0:
        raise DeviceError(f"adb {args[0]}: {out.strip() or 'ошибка ' + str(r.returncode)}")
    return out


def _shell(serial: str, cmd: str, timeout: float = 30) -> str:
    """Команда оболочки на очках; пути у нас без пробелов и кавычек, имена файлов проверены."""
    return _run(["shell", cmd], serial, timeout)


def read_status(serial: str) -> dict | None:
    """Ответ Stark Player (files/status.json) или None, если приложение ещё ни разу не запускалось."""
    out = _shell(serial, f"cat {STATUS} 2>/dev/null; true")
    try:
        return json.loads(out) if out.strip() else None
    except ValueError:
        return None      # приложение как раз переписывает файл


def list_devices() -> list[dict]:
    """Подключённые по USB устройства: serial, state (device | unauthorized | offline), model, app."""
    devs = []
    for line in _run(["devices", "-l"], timeout=15).splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2 or line.startswith("*"):
            continue
        info = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
        d = {"serial": parts[0], "state": parts[1], "model": info.get("model", "").replace("_", " "),
             "product": info.get("product", ""), "app": None}
        if d["state"] == "device":
            try:
                st = read_status(d["serial"])
                d["app"] = st.get("app") if st else None
            except DeviceError:
                pass
        devs.append(d)
    return devs


def pick_device(serial: str | None = None) -> dict:
    devs = list_devices()
    if serial:
        devs = [d for d in devs if d["serial"] == serial]
        if not devs:
            raise DeviceError(f"Устройство {serial} не подключено.")
    ready = [d for d in devs if d["state"] == "device"]
    if not ready:
        if any(d["state"] == "unauthorized" for d in devs):
            raise DeviceError("Очки подключены, но отладка не разрешена: подтвердите запрос «Разрешить отладку по USB» на очках.")
        if devs:
            raise DeviceError(f"Очки не готовы (состояние: {devs[0]['state']}). Переподключите кабель.")
        raise DeviceError("Очки не найдены. Подключите их кабелем USB и включите отладку по USB в настройках разработчика.")
    if len(ready) > 1:
        raise DeviceError("Подключено несколько устройств: " + ", ".join(d["serial"] for d in ready) + ". Укажите нужное.")
    return ready[0]


def default_apk() -> Path | None:
    """APK плеера: $STARK_ROKID_APK или самый свежий из player/rokid/dist/."""
    env = os.environ.get("STARK_ROKID_APK")
    if env:
        return Path(env)
    apks = sorted((REPO / "player" / "rokid" / "dist").glob("*.apk"), key=lambda p: p.stat().st_mtime)
    return apks[-1] if apks else None


INSTALL_HELP = ("Прошивка Rokid Glasses не разрешает ставить приложения через adb. "
                "Установите APK через приложение Rokid на телефоне (см. player/rokid/README.md), "
                "затем откройте Stark на очках один раз.")


def install_app(apk: Path | None = None, serial: str | None = None) -> dict:
    """Поставить Stark Player на очки.

    Rokid Glasses: `adb install` запрещён прошивкой («not allow package install»).
    Обход: push APK через exec-in → `sh -c "pm install"` (sh обходит ограничение).
    На обычных устройствах сначала пробуем стандартный `adb install`.
    """
    apk = Path(apk) if apk else default_apk()
    if not apk or not apk.is_file():
        raise DeviceError("Нет APK плеера. Соберите его: player/rokid/build.sh")
    dev = pick_device(serial)
    sid = dev["serial"]
    # --- попытка 1: стандартный adb install ---
    try:
        out = _run(["install", "-r", str(apk)], sid, timeout=120)
        if "Success" in out:
            return {"serial": sid, "model": dev["model"], "apk": str(apk)}
    except DeviceError as e:
        msg = str(e)
        if "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in msg:
            raise DeviceError("На устройстве стоит Stark с другой подписью: удалите его и повторите установку.")
        if "not allow" not in msg and "closed" not in msg and "не ответили" not in msg:
            raise
    # --- попытка 2: push + sh -c pm install (Rokid) ---
    remote_apk = "/data/local/tmp/_stark_install.apk"
    _push_atomic(sid, apk.read_bytes(), remote_apk)
    try:
        out = _shell(sid, f'sh -c "pm install -r -t {remote_apk}"', timeout=120)
    except DeviceError:
        raise DeviceError(INSTALL_HELP)
    if "Success" not in out:
        raise DeviceError(f"Установка не удалась: {out.strip()}")
    # подчистить
    try:
        _shell(sid, f"rm -f {remote_apk}", timeout=10)
    except DeviceError:
        pass
    return {"serial": sid, "model": dev["model"], "apk": str(apk)}


def _file_name(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "-", name, flags=re.A).strip("-.")
    return (s[:60] or "package") + ".stark"


def _has_app_dir(serial: str) -> bool:
    return "yes" in _shell(serial, f"[ -d {FILES} ] && echo yes; true")


def _launch(serial: str) -> None:
    """Вывести Stark на передний план (monkey разрешён прошивкой, am — нет). Ошибки не критичны."""
    try:
        _shell(serial, f"monkey -p {APP_ID} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1; true", timeout=20)
    except DeviceError:
        pass


def _push_atomic(serial: str, data: bytes, remote: str) -> None:
    """Записать data в remote атомарно (.part → mv).

    Rokid Glasses: sync-сервис в adbd сломан, `adb push` роняет соединение.
    Обход: `adb exec-in` пишет stdin через shell-транспорт, минуя sync.
    Если exec-in недоступен (старый adb), фолбэк на push.
    """
    part = remote + ".part"
    with tempfile.TemporaryDirectory() as d:
        local = Path(d) / "upload"
        local.write_bytes(data)
        adb = _adb()
        cmd_base = [adb, "-s", serial]
        # --- попытка 1: exec-in (обходит сломанный sync на Rokid) ---
        try:
            with open(local, "rb") as f:
                r = subprocess.run(
                    cmd_base + ["exec-in", f"cat > {part}"],
                    stdin=f, capture_output=True, timeout=300,
                )
            if r.returncode == 0:
                _shell(serial, f"mv -f {part} {remote}")
                return
        except (subprocess.TimeoutExpired, OSError):
            pass
        # --- попытка 2: классический push (работает на обычных устройствах) ---
        _run(["push", str(local), part], serial, timeout=300)
    _shell(serial, f"mv -f {part} {remote}")


def push_link(serial: str, pairing: dict) -> None:
    """Сопряжение для Wi‑Fi по кабелю: `inbox/link.json` {urls, token} вместо сканирования QR.

    Приложение подхватывает файл при следующем опросе, запоминает адрес Studio и удаляет его.
    """
    _shell(serial, f"mkdir -p {INBOX}")
    _push_atomic(serial, json.dumps(pairing).encode(), f"{INBOX}/link.json")


def send_package(blob: bytes, name: str, serial: str | None = None, confirm_sec: float = CONFIRM_SEC) -> dict:
    """Отправить пакет .stark на очки по кабелю; ждать, пока Stark Player его откроет."""
    dev = pick_device(serial)
    sid = dev["serial"]
    if not _has_app_dir(sid):
        _launch(sid)            # установлен, но ни разу не открыт: первый запуск создаст папку
        for _ in range(8):
            time.sleep(0.5)
            if _has_app_dir(sid):
                break
        else:
            raise DeviceError("На очках нет Stark или он ещё ни разу не открывался. " + INSTALL_HELP)
    fname = _file_name(name)
    sha = hashlib.sha256(blob).hexdigest()
    t0 = time.time()
    _shell(sid, f"mkdir -p {INBOX}")
    _push_atomic(sid, blob, f"{INBOX}/{fname}")
    signal = {"file": fname, "sha256": sha, "sentAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "studio": "stark-studio 0.1"}
    _push_atomic(sid, json.dumps(signal).encode(), f"{INBOX}/current.json")
    push_sec = round(time.time() - t0, 2)
    _launch(sid)

    opened, deadline = False, time.time() + confirm_sec
    while time.time() < deadline:
        st = read_status(sid) or {}
        if st.get("loadedSha") == sha:
            opened = True
            break
        if st.get("requestSha") == sha and st.get("error"):
            raise DeviceError(f"Очки не открыли пакет: {st['error']}")
        time.sleep(0.5)
    return {"serial": sid, "model": dev["model"], "file": fname, "sha256": sha, "size": len(blob),
            "pushSec": push_sec, "opened": opened}
