"""Очки Rokid по USB-кабелю: поиск adb, список устройств, установка Stark Player, отправка пакета.

Передача идёт только по кабелю через ADB (отладка по USB на очках): пакет `.stark` кладётся
в папку приложения `Android/data/app.stark.rokid/files/inbox/`, затем приложение открывается
intent'ом с именем файла и его sha256. Сеть и Wi‑Fi очков не нужны, сервер Studio остаётся
на 127.0.0.1 (NDA). Приложение ставится на очки заранее (`stark-studio glasses install`).
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

APP_ID = "app.stark.rokid"
ACTIVITY = f"{APP_ID}/.MainActivity"
ACTION_OPEN = f"{APP_ID}.OPEN_PACKAGE"
INBOX = f"/sdcard/Android/data/{APP_ID}/files/inbox"
REPO = Path(__file__).resolve().parents[2]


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
        raise DeviceError(f"adb не ответил за {int(timeout)} с ({' '.join(args[:2])}). Переподключите кабель.")
    out = (r.stdout or "") + (r.stderr or "")
    if r.returncode != 0:
        raise DeviceError(f"adb {' '.join(args[:2])}: {out.strip() or 'ошибка ' + str(r.returncode)}")
    return out


def _shell(serial: str, *args: str, timeout: float = 30) -> str:
    return _run(["shell", *args], serial, timeout)


def _am_start(serial: str, *args: str) -> str:
    """am start возвращает код 0 даже при ошибке, поэтому смотрим на текст ответа."""
    out = _shell(serial, "am", "start", *args, timeout=30)
    if "Error" in out or "Exception" in out:
        raise DeviceError(f"Stark на очках не запустился: {out.strip()}")
    return out


def app_version(serial: str) -> str | None:
    """Версия Stark Player на очках или None, если приложение не установлено."""
    out = _shell(serial, "dumpsys", "package", APP_ID)
    m = re.search(r"versionName=(\S+)", out)
    return m.group(1) if m else None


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
                d["app"] = app_version(d["serial"])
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


def install_app(apk: Path | None = None, serial: str | None = None, replace: bool = False) -> dict:
    """Поставить Stark Player на очки. replace=True удаляет старую версию с другой подписью."""
    apk = Path(apk) if apk else default_apk()
    if not apk or not apk.is_file():
        raise DeviceError("Нет APK плеера. Соберите его: player/rokid/build.sh")
    dev = pick_device(serial)
    try:
        out = _run(["install", "-r", str(apk)], dev["serial"], timeout=180)
    except DeviceError as e:
        if "INSTALL_FAILED_UPDATE_INCOMPATIBLE" not in str(e):
            raise
        if not replace:
            raise DeviceError("На очках стоит Stark с другой подписью (старая сборка). "
                              "Удалите её: stark-studio glasses install --replace (прогресс сборки на очках сбросится).")
        _run(["uninstall", APP_ID], dev["serial"], timeout=60)
        out = _run(["install", str(apk)], dev["serial"], timeout=180)
    if "Success" not in out:
        raise DeviceError(f"Установка не удалась: {out.strip()}")
    return {"serial": dev["serial"], "model": dev["model"], "apk": str(apk), "app": app_version(dev["serial"])}


def _file_name(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "-", name, flags=re.A).strip("-.")
    return (s[:60] or "package") + ".stark"


def send_package(blob: bytes, name: str, serial: str | None = None) -> dict:
    """Отправить пакет .stark на очки по кабелю и открыть его в Stark Player."""
    dev = pick_device(serial)
    sid = dev["serial"]
    if not dev["app"]:
        raise DeviceError("На очках нет приложения Stark. Установите его: stark-studio glasses install")
    fname = _file_name(name)
    sha = hashlib.sha256(blob).hexdigest()
    # первый запуск создаёт папку приложения во внешней памяти: без неё Android 11+ не даст писать
    _am_start(sid, "-W", "-n", ACTIVITY)
    _shell(sid, "mkdir", "-p", INBOX)
    with tempfile.TemporaryDirectory() as d:
        local = Path(d) / fname
        local.write_bytes(blob)
        t0 = time.time()
        _run(["push", str(local), f"{INBOX}/{fname}.part"], sid, timeout=300)
    # переименование атомарно: приложение не увидит недописанный файл
    _shell(sid, "mv", "-f", f"{INBOX}/{fname}.part", f"{INBOX}/{fname}")
    _am_start(sid, "-n", ACTIVITY, "-a", ACTION_OPEN, "--es", "file", fname, "--es", "sha256", sha)
    return {"serial": sid, "model": dev["model"], "file": fname, "sha256": sha, "size": len(blob),
            "pushSec": round(time.time() - t0, 2)}
