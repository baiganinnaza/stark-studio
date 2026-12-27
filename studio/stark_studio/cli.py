"""Командная строка: stark-studio serve | process | sample | glasses."""
from __future__ import annotations

import argparse
import json
import sys
import os
from pathlib import Path


def load_dotenv() -> None:
    """Подхватить `.env` (из текущей папки и из корня репозитория) без python-dotenv.

    Уже заданные переменные окружения не перезаписываются, пустые значения пропускаются.
    Значения ключей нигде не печатаются.
    """
    for path in (Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"):
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.removeprefix("export ").partition("=")
            key, value = key.strip(), value.strip().strip("\"'")
            if key and value and key not in os.environ:
                os.environ[key] = value


def main(argv=None):
    load_dotenv()
    ap = argparse.ArgumentParser(prog="stark-studio", description="Локальные инструкции: STEP → черновик → проверка → публикация")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="запустить веб-редактор")
    s.add_argument("--host", default="127.0.0.1", help="по умолчанию только этот компьютер (NDA)")
    s.add_argument("--port", type=int, default=8040)
    s.add_argument("--link", action="store_true", help="сразу включить передачу на очки по Wi‑Fi (порт 8041)")
    p = sub.add_parser("process", help="STEP → черновой .stark, не утверждённый выпуск")
    p.add_argument("step")
    p.add_argument("-o", "--out")
    p.add_argument("--up", default="Z", choices=["Z", "Y"])
    p.add_argument("--llm", action="store_true", help="подсказки через LLM (нужен ANTHROPIC_API_KEY или OPENROUTER_API_KEY)")
    g = sub.add_parser("sample", help="записать тестовую STEP-сборку")
    g.add_argument("out", nargs="?", default="gearbox_module.step")
    g.add_argument("--stand", metavar="NxM", help="большой стенд из N×M модулей (6x4 = 385 деталей)")
    gl = sub.add_parser("glasses", help="очки Rokid по USB: devices | install | send")
    gsub = gl.add_subparsers(dest="gcmd", required=True)
    gsub.add_parser("devices", help="подключённые очки и версия Stark на них")
    gi = gsub.add_parser("install", help="поставить Stark Player через adb (если прошивка разрешает)")
    gi.add_argument("apk", nargs="?", help="по умолчанию свежий APK из player/rokid/dist/")
    gs = gsub.add_parser("send", help="отправить пакет на очки и открыть его")
    gs.add_argument("target", help="файл .stark или id проекта Studio")
    for x in (gi, gs):
        x.add_argument("-s", "--serial", help="если подключено несколько устройств")
    a = ap.parse_args(argv)

    if a.cmd == "serve":
        import uvicorn
        print(f"Stark Studio: http://{a.host}:{a.port}")
        if a.link:
            from .link import hub
            hub.start()
            for u in hub.base_urls():
                print(f"Передача на очки по Wi‑Fi: {hub.pair_url(u)}")
        uvicorn.run("stark_studio.server:app", host=a.host, port=a.port)
    elif a.cmd == "sample":
        if a.stand:
            from .samples import write_stand_step
            nx, ny = (int(x) for x in a.stand.lower().split("x"))
            print(write_stand_step(a.out, nx, ny))
        else:
            from .samples import write_sample_step
            print(write_sample_step(a.out))
    elif a.cmd == "glasses":
        sys.exit(_glasses(a))
    elif a.cmd == "process":
        from . import project as P
        data = P.create_project(Path(a.step), Path(a.step).name, a.up)
        if a.llm:
            data, src = P.regenerate_hints(data["id"], "ru", use_llm=True)
            print("подсказки:", src, file=sys.stderr)
        blob, errors, warnings = P.export(data["id"])
        for w in warnings:
            print("предупреждение:", w, file=sys.stderr)
        if errors:
            print("\n".join(errors), file=sys.stderr)
            sys.exit(1)
        out = Path(a.out or Path(a.step).with_suffix(".stark").name)
        out.write_bytes(blob)
        print(json.dumps({"out": str(out), **{k: data["stats"][k] for k in ("parts", "steps", "triangles", "review")}}, ensure_ascii=False))


def _glasses(a) -> int:
    from . import device as D
    try:
        if a.gcmd == "devices":
            devs = D.list_devices()
            if not devs:
                print("Очки не найдены: подключите кабель и включите отладку по USB.")
            for d in devs:
                print(f"{d['serial']}\t{d['state']}\t{d['model'] or '?'}\tStark: {d['app'] or 'не установлен'}")
        elif a.gcmd == "install":
            r = D.install_app(Path(a.apk) if a.apk else None, a.serial)
            print(f"Stark установлен на {r['model'] or r['serial']}: откройте его на очках")
        elif a.gcmd == "send":
            t = Path(a.target)
            if t.suffix == ".stark" and t.is_file():
                blob, name = t.read_bytes(), t.stem
            else:
                from . import project as P
                blob, errors, warnings = P.export(a.target)
                for w in warnings:
                    print("предупреждение:", w, file=sys.stderr)
                if errors:
                    print("\n".join(errors), file=sys.stderr)
                    return 1
                name = a.target
            r = D.send_package(blob, name, a.serial)
            where = r["model"] or r["serial"]
            print(f"Отправлено на {where}: {r['file']} ({r['size'] // 1024} КБ, {r['pushSec']} с)")
            if r["opened"]:
                print("Открыто на очках.")
            else:
                print("Пакет на очках, но Stark его пока не открыл: откройте Stark на очках, он подхватит пакет сам.")
    except (D.DeviceError, FileNotFoundError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    main()
