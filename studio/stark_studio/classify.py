"""Классификация деталей: крепёж (болты, винты, гайки, шайбы) по имени и форме."""
from __future__ import annotations

import re

import numpy as np

from .geometry import PartGeom

# Match actual part words, not English fragments ("spinner", "donut") or
# a bare thread spec embedded in a component name ("Shaft M6").
FASTENER_RE = re.compile(
    r"(?<![^\W_])(?:болт[а-яё]*|винт[а-яё]*|гайк[а-яё]*|шайб[а-яё]*|шпильк[а-яё]*|"
    r"закл[её]пк[а-яё]*|саморез[а-яё]*|штифт[а-яё]*|"
    r"(?:bolt|screw|nut|washer|rivet|stud|pin)s?)(?![^\W_])|"
    r"(?<![^\W_])(?:din[ -]?(?:912|933|931|934|125|7991|7984)|"
    r"iso[ -]?(?:4762|4017|4014|4032|7089|10642|7380))(?![^\W_])",
    re.IGNORECASE,
)
THREAD_NAME_RE = re.compile(r"[мm]\d{1,2}(?:[.,]\d+)?(?:\s*[xх×]\s*\d+(?:[.,]\d+)?){0,2}(?::\d+)?", re.I)
NOT_FASTENER_RE = re.compile(r"(вал|ось|shaft|axle|spindle|шпиндел|ролик|roller|rod|штанг|тяг)", re.I)
# Explicit part names whose function is not fastening, even where named after a screw.
NON_HARDWARE = re.compile(r"(?:lead|ball|feed|worm)[ _-]?screw|screw[ _-]?(?:driver|conveyor|pump)|"
                          r"ходовой[ _-]винт|винт[ _-]ходовой|винтов(?:ой|ая|ое)", re.I)


# Structural and interface nouns denote distinct components, not the fastener
# they carry. A screw support or bolt mounting plate remains structural even
# if it is small and elongated or incorporates a standard number.
# "mounting screw" is not blocked: match whole nouns, never substrings.
STRUCTURAL_RE = re.compile(
    r"(?<![^\W_])(?:supports?|housings?|brackets?|plates?|bases?|enclosures?|covers?|mounts?|"
    r"holders?|blocks?|adapters?|bearings?|bushings?|spacers?|connectors?|couplers?|handles?|feet|foot|"
    r"опор[а-яё]*|корпус[а-яё]*|кронштейн[а-яё]*|пластин[а-яё]*|плит[а-яё]*|держател[а-яё]*|"
    r"крышк[а-яё]*|основани[а-яё]*|подшипник[а-яё]*|втулк[а-яё]*|разъ[её]м[а-яё]*)(?![^\W_])",
    re.I,
)


def _normalized_name(name: str | None) -> str:
    # Split common CAD CamelCase names: HexSocketCapScrew -> Hex Socket Cap Screw.
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", (name or "").strip())


def is_fastener_name(name: str) -> bool:
    n = _normalized_name(name)
    if NON_HARDWARE.search(n) or STRUCTURAL_RE.search(n):
        return False
    return bool(FASTENER_RE.search(n) or THREAD_NAME_RE.fullmatch(n))


def is_fastener_shape(g: PartGeom, assembly_diag: float) -> bool:
    """Маленькая вытянутая деталь (длина ≥ 2 диаметра, < 12% размера сборки)."""
    e = np.sort(g.extents)
    if not np.all(np.isfinite(e)) or e[0] <= 0:
        return False
    small = e[2] < 0.12 * assembly_diag
    elongated = e[2] >= 2.0 * e[1] and abs(e[1] - e[0]) < 0.25 * e[1] + 1e-6
    return bool(small and elongated)


def classify(parts, geoms: dict[str, PartGeom]) -> dict[str, list[str]]:
    if not geoms:
        return {}
    lo = np.min([g.aabb[0] for g in geoms.values()], axis=0)
    hi = np.max([g.aabb[1] for g in geoms.values()], axis=0)
    diag = float(np.linalg.norm(hi - lo))
    tags = {}
    for p in parts:
        t = []
        n = _normalized_name(p.name)
        if NON_HARDWARE.search(n) or STRUCTURAL_RE.search(n):
            tags[p.id] = t
            continue
        if is_fastener_name(n) or (is_fastener_shape(geoms[p.id], diag) and not NOT_FASTENER_RE.search(n)):
            t.append("fastener")
        tags[p.id] = t
    return tags
