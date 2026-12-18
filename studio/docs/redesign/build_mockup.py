"""Собрать самодостаточный макет: mockup.src.html + three.js + модель + шрифты + иконки -> mockup.html.

Запуск: python build_mockup.py <папка @fontsource/ibm-plex-sans> <папка lucide-static> <логотип.svg>
"""
from __future__ import annotations

import base64
import json
import random
import re
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
VENDOR = ROOT / "studio/stark_studio/editor/vendor"
SAMPLE = ROOT / "samples/gearbox_module.stark"


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def fonts(plex: Path) -> str:
    out = []
    for w in (400, 500, 600):
        css = (plex / f"{w}.css").read_text("utf-8")
        for block in re.findall(r"@font-face \{.*?\}", css, re.S):
            m = re.search(r"files/(ibm-plex-sans-(latin|cyrillic|cyrillic-ext)-\d+-normal\.woff2)", block)
            if m:
                src = f"url(data:font/woff2;base64,{b64((plex / 'files' / m[1]).read_bytes())}) format('woff2')"
                out.append(re.sub(r"src:.*?;", lambda _: f"src: {src};", block, flags=re.S))
    return "\n".join(out)


def sprite(lucide: Path, html: str) -> str:
    names = set(re.findall(r'href="#i-([a-z0-9-]+)"', html)) | set(re.findall(r"ico\('([a-z0-9-]+)'\)", html))
    names |= {"play", "pause", "circle-check", "triangle-alert", "message-square-warning", "box", "wrench"}
    syms = []
    for n in sorted(names):
        svg = (lucide / "icons" / f"{n}.svg").read_text("utf-8")
        syms.append(f'<symbol id="i-{n}" viewBox="0 0 24 24">{re.search(r"<svg.*?>(.*)</svg>", svg, re.S)[1].strip()}</symbol>')
    return '<svg hidden style="display:none">' + "".join(syms) + "</svg>"


def importmap() -> str:
    def mod(p: str) -> str:
        js = (VENDOR / p).read_text("utf-8").replace("'../utils/BufferGeometryUtils.js'", "'three/addons/utils/BufferGeometryUtils.js'")
        return "data:text/javascript;base64," + b64(js.encode())
    return json.dumps({"imports": {"three": mod("three.module.min.js"), **{
        f"three/addons/{a}": mod(f"addons/{a}")
        for a in ("controls/OrbitControls.js", "loaders/GLTFLoader.js", "utils/BufferGeometryUtils.js")}}})


def data(z: zipfile.ZipFile) -> str:
    d = json.loads(z.read("steps.json"))
    steps = d["steps"]
    hints = {"ru": json.loads(z.read("hints/ru.json")), "kk": {}, "en": {}}
    # показательные состояния: у настоящего примера проблем нет
    steps[2]["review"] = "Вал не вынимается по прямой. Проверьте путь установки."
    steps[5].update(tool="Шестигранник 3 мм", checks=["Кронштейны прилегают к основанию"])
    steps[5]["fasteners"][0]["torqueNm"] = 2.5
    steps[6]["demoHint"] = {"ru": "Наденьте крышку и затяните 4 болта M6 крест-накрест"}
    hints["ru"].update(H006="Поставьте два кронштейна и закрепите болтами M4, по два на каждый")
    hints["en"].update(H006="Fit both brackets and fasten with M4 bolts, two each")
    del hints["ru"]["H007"]
    return json.dumps({"parts": d["parts"], "steps": steps, "hints": hints}, ensure_ascii=False).replace("</", "<\\/")


def fake_qr() -> str:
    """Рисунок, похожий на QR: намеренно не считывается, чтобы макет нельзя было спутать с рабочим кодом."""
    rnd, n, cells = random.Random(4), 29, []
    for y in range(n):
        for x in range(n):
            if not any(x in range(a, a + 8) and y in range(b, b + 8) for a, b in ((0, 0), (n - 8, 0), (0, n - 8))) and rnd.random() < .47:
                cells.append(f"M{x} {y}h1v1h-1z")
    eyes = "".join(f'<path fill-rule="evenodd" d="M{a} {b}h7v7h-7zM{a+1} {b+1}v5h5v-5zM{a+2} {b+2}h3v3h-3z"/>' for a, b in ((0, 0), (n - 7, 0), (0, n - 7)))
    return f'<svg viewBox="0 0 {n} {n}" shape-rendering="crispEdges" role="img" aria-label="Пример QR-кода">{eyes}<path d="{"".join(cells)}"/></svg>'


def main() -> None:
    plex, lucide, logo_file = map(Path, sys.argv[1:4])
    html = (HERE / "mockup.src.html").read_text("utf-8")
    logo = logo_file.read_text("utf-8")
    mark = re.search(r'<path transform="scale.*?/>', logo, re.S)[0]
    fav = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="-16 -44 188 188"><rect x="-16" y="-44" width="188" height="188" fill="#000"/>'
           f'<g fill="#fff">{mark}</g></svg>')
    z = zipfile.ZipFile(SAMPLE)
    parts = {"FAVICON": b64(fav.encode()), "FONTS": fonts(plex), "IMPORTMAP": importmap(), "SPRITE": sprite(lucide, html),
             "QR": fake_qr(), "DATA": data(z), "GLB": b64(z.read("model.glb")), "LOGO": logo.replace("<svg ", '<svg class="logo" ', 1)}
    for k, v in parts.items():
        html = html.replace(f"@@{k}@@", v)
    out = HERE / "mockup.html"
    out.write_text(html, "utf-8")
    print(out, round(len(html) / 1024), "КБ")


if __name__ == "__main__":
    main()
