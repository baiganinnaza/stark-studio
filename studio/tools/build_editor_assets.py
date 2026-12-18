"""Иконки и шрифты редактора: из npm-пакетов в editor/icons.svg и editor/fonts/.

Редактор работает без сети и без npm, поэтому результат лежит в репозитории. Чтобы добавить иконку,
допишите её имя (https://lucide.dev/icons) в ICONS и запустите:

    npm pack @fontsource/ibm-plex-sans lucide-static   # распаковать оба архива
    python tools/build_editor_assets.py <ibm-plex-sans/package> <lucide-static/package>
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

EDITOR = Path(__file__).parents[1] / "stark_studio/editor"
WEIGHTS = (400, 500, 600)
SUBSETS = "latin|cyrillic-ext|cyrillic"  # cyrillic-ext: казахские буквы
ICONS = """
arrow-down arrow-up box check chevron-down circle-check circle-x download ellipsis eye-off file-box focus folder-open
glasses languages list-plus maximize merge message-square-warning panel-left panel-right pause pencil play
redo-2 refresh-cw rotate-3d scissors search skip-back skip-forward sparkles trash-2 triangle-alert undo-2 upload
usb video wifi wrench x
""".split()


def main() -> None:
    plex, lucide = map(Path, sys.argv[1:3])
    fonts = EDITOR / "fonts"
    fonts.mkdir(exist_ok=True)
    css = ["/* IBM Plex Sans, SIL Open Font License 1.1 (OFL.txt). Собрано tools/build_editor_assets.py */"]
    for w in WEIGHTS:
        for block in re.findall(r"@font-face \{.*?\}", (plex / f"{w}.css").read_text("utf-8"), re.S):
            m = re.search(rf"files/(ibm-plex-sans-(?:{SUBSETS})-\d+-normal\.woff2)", block)
            if m:
                shutil.copy(plex / "files" / m[1], fonts / m[1])
                css.append(re.sub(r"src:.*?;", f"src: url({m[1]}) format('woff2');", block, flags=re.S))
    (fonts / "fonts.css").write_text("\n".join(css) + "\n", "utf-8")
    shutil.copy(plex / "LICENSE", fonts / "OFL.txt")

    out = ['<svg xmlns="http://www.w3.org/2000/svg">',
           "<!-- Lucide (https://lucide.dev), лицензия ISC. Собрано tools/build_editor_assets.py -->"]
    for n in ICONS:
        body = re.search(r"<svg.*?>(.*)</svg>", (lucide / "icons" / f"{n}.svg").read_text("utf-8"), re.S)[1]
        out.append(f'<symbol id="{n}" viewBox="0 0 24 24">{" ".join(body.split())}</symbol>')
    (EDITOR / "icons.svg").write_text("\n".join(out) + "\n</svg>\n", "utf-8")


if __name__ == "__main__":
    main()
