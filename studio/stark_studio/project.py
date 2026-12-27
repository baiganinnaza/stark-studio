"""Проект Studio: конвейер STEP → дерево → сетки → план → шаги → подсказки, хранение на диске."""
from __future__ import annotations

import hashlib
import json
import logging
import struct
import os
import re
import shutil
import time
import uuid
from pathlib import Path

import numpy as np

from . import __version__
from . import revisions as R
from .cad_import import read_step
from .classify import classify
from .geometry import normalize, part_geoms, simplify_shapes
from .hints import LANGS, generate_hints
from .instruct import annotate
from .hierarchy import label_units, plan_hierarchical
from .package import TRI_BUDGET, build_glb, build_stark, glb_node_names, validate
from .steps import build_steps, renumber


def workspace() -> Path:
    p = Path(os.environ.get("STARK_WORKSPACE", Path.home() / ".stark-studio" / "projects"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def _slug(name: str) -> str:
    s = re.sub(r"[^\w-]+", "-", name.lower(), flags=re.U).strip("-")
    return s[:40] or "project"


def project_dir(pid: str) -> Path:
    if not isinstance(pid, str) or not re.fullmatch(r"[\w-]{1,80}", pid):
        raise ValueError("bad project id")
    return R.safe_child(workspace(), pid)


def run_pipeline(step_path: Path, up_axis: str = "Z", tol: float = 0.15) -> tuple[dict, bytes]:
    """Полный конвейер. Возвращает (данные проекта без id, model.glb)."""
    t0 = time.time()
    asm = read_step(step_path)
    norm = normalize(asm, up_axis)
    geoms = part_geoms(asm, norm)
    tags = classify(asm.parts, geoms)
    names = {p.id: p.name for p in asm.parts}

    # дополнительные направления извлечения: оси самой детали
    local_dirs = {p.id: [norm[:3, :3] @ p.transform[:3, i] for i in range(3)] for p in asm.parts}
    t1 = time.time()
    pr, units = plan_hierarchical(asm, geoms, tags, local_dirs, tol=tol)
    t2 = time.time()
    steps = build_steps(pr, names, tags)
    label_units(steps, units, names)
    physics = annotate(steps, pr, geoms, tags, names, tol)

    fastener_keys = {p.shape_key for p in asm.parts if "fastener" in tags[p.id]}
    meshes = simplify_shapes(asm, fastener_keys, TRI_BUDGET)
    glb, tri = build_glb(asm, norm, meshes)

    hints_ru, src = generate_hints(asm.name, steps, names, "ru", use_llm=False)
    parts = [{
        "id": p.id, "name": p.name, "qty": 1, "tags": tags[p.id], "shapeKey": p.shape_key,
        "color": [round(float(c), 3) for c in p.color], "path": p.path,
    } for p in asm.parts]
    data = {
        "name": asm.name,
        "importDiagnostics": getattr(asm, "diagnostics", {}),
        "upAxis": up_axis,
        "parts": parts,
        "steps": steps,
        "hints": {"ru": hints_ru, "kk": {}, "en": {}},
        "hintSource": {"ru": src},
        "stats": {
            "parts": len(parts),
            "uniqueShapes": len(asm.shapes),
            "steps": len(steps),
            "triangles": tri,
            "planner": __version__,
            "physics": physics,
            "interferences": [list(x) for x in pr.interferences],
            "review": sum(1 for s in steps if s.get("review")),
            "timings": {"importSec": round(t1 - t0, 2), "planSec": round(t2 - t1, 2), "totalSec": round(time.time() - t0, 2)},
        },
    }
    return data, glb


def create_project(step_file: Path, original_name: str | None = None, up_axis: str = "Z") -> dict:
    pid = f"{_slug(Path(original_name or step_file.name).stem)}-{uuid.uuid4().hex[:6]}"
    d = project_dir(pid)
    d.mkdir(parents=True)
    src = d / "source.step"
    try:
        shutil.copy(step_file, src)
        data, glb = run_pipeline(src, up_axis)
        data.update({"id": pid, "sourceFile": original_name or step_file.name,
                     "createdAt": R.utc(), "modelDigest":hashlib.sha256(glb).hexdigest(),
                     "reviewBaseline":R.baseline(data)})
        R.atomic(d / "model.glb", glb)
        save(data)
        return data
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise


@R.serialized
def replan(pid: str, expected_version: int | None = None) -> dict:
    """Заново посчитать шаги (правки инженера в шагах теряются, подсказки по деталям — тоже)."""
    old = load(pid)
    R.check_version(old, expected_version)
    data, glb = run_pipeline(R.safe_child(project_dir(pid), "source.step"), old.get("upAxis", "Z"))
    for k in ("id", "name", "sourceFile", "createdAt"):  # name: инженер мог переименовать
        data[k] = old[k]
    data.update(draftVersion=old.get("draftVersion", 0), reviewBaseline=R.baseline(data), modelDigest=hashlib.sha256(glb).hexdigest())
    R.atomic(R.safe_child(project_dir(pid), "model.glb"), glb)
    save(data)
    return data


def load(pid: str) -> dict:
    data = json.loads(R.safe_child(project_dir(pid), "project.json").read_bytes())
    data.setdefault("draftVersion", 0)
    return data


def save(data: dict) -> None:
    d = project_dir(data["id"])
    with R.locked(d):
        data["draftVersion"] = data.get("draftVersion", 0) + 1
        R.atomic(R.safe_child(d, "project.json"), R.dump(data))


def list_projects() -> list[dict]:
    """Проекты для стартового экрана, последние изменённые первыми."""
    out = []
    # время самого project.json, а не папки: миниатюра не должна поднимать проект в списке
    files = []
    for d in workspace().iterdir():
        if not d.is_dir() or d.is_symlink() or not re.fullmatch(r"[\w-]{1,80}", d.name):
            continue
        f = d / "project.json"
        if f.is_file() and not f.is_symlink():
            try:
                files.append((f.stat().st_mtime, f))
            except FileNotFoundError:
                pass
    for mtime, f in sorted(files, key=lambda x: x[0], reverse=True):
        try:
            j = load(f.parent.name)
        except (FileNotFoundError, ValueError):
            continue
        ru = j["hints"].get("ru", {})
        out.append({"id": j["id"], "name": j["name"], "sourceFile": j.get("sourceFile"),
                    "createdAt": j.get("createdAt"), "steps": len(j["steps"]), "parts": len(j["parts"]),
                    "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(mtime)),
                    "noHint": sum(1 for s in j["steps"] if not ru.get(s["hintKey"], "").strip()),
                    "review": sum(1 for s in j["steps"] if (s.get("review") and not s.get("reviewResolution")) or s.get("hintStale")),
                    "thumb": (f.parent / "thumb.png").exists()})
    return out


@R.serialized
def rename(pid: str, name: str) -> dict:
    """Новое название изделия; id (имя папки и файла на очках) не меняется."""
    name = " ".join(name.split())[:120]
    if not name:
        raise ValueError("Название не может быть пустым")
    data = load(pid)
    data["name"] = name
    save(data)
    return data


@R.serialized
def delete(pid: str) -> None:
    """Удалить проект с диска вместе с исходным STEP. Пакет, уже отправленный на очки, хранится отдельно (link.py)."""
    load(pid)  # удаляем только папку с проектом
    if R.list_revisions(project_dir(pid)):
        raise R.Conflict("Нельзя удалить проект с опубликованными версиями")
    shutil.rmtree(project_dir(pid))


@R.serialized
def update_steps(pid: str, steps: list[dict], hints: dict[str, dict[str, str]] | None, expected_version: int | None = None) -> dict:
    data = load(pid)
    names = {p["id"]: p["name"] for p in data["parts"]}
    R.check_version(data, expected_version)
    R.check_steps(steps)
    renumber(steps, names)
    new_hints = dict(data["hints"])
    if hints is not None:
        for lang in LANGS:
            if lang in hints:
                if any(not R.text_id(k) or not R.string(v) for k,v in hints[lang].items()):
                    raise ValueError("Неверный ключ или слишком длинная подсказка")
                new_hints[lang] = dict(hints[lang])
    R.reconcile(data, steps, new_hints)
    data["steps"], data["hints"] = steps, new_hints
    data["stats"]["steps"] = len(steps)
    data["stats"]["review"] = sum(1 for s in steps if (s.get("review") and not s.get("reviewResolution")) or s.get("hintStale"))
    save(data)
    return data


@R.serialized
def regenerate_hints(pid: str, lang: str = "ru", only_missing: bool = False,
                     keys: list[str] | None = None, *, use_llm: bool = False, expected_version: int | None = None) -> tuple[dict, str]:
    """Подсказки на языке lang; keys — только для шагов с этими hintKey, only_missing — не трогать написанные."""
    data = load(pid)
    R.check_version(data, expected_version)
    cur = data["hints"].setdefault(lang, {})
    steps = [s for s in data["steps"] if (keys is None or s["hintKey"] in keys)
             and not (only_missing and cur.get(s["hintKey"], "").strip())]
    if not steps:
        return data, "nothing"
    names = {p["id"]: p["name"] for p in data["parts"]}
    new, src = generate_hints(data["name"], steps, names, lang, use_llm=use_llm is True)
    for st in steps:
        k = st["hintKey"]
        if k in new and (cur.get(k) != new[k] or (lang == "ru" and st.get("hintStale"))):
            st.pop("reviewResolution", None)
            if lang == "ru":
                st.pop("hintStale", None)
    cur.update(new)
    data.setdefault("hintSource", {})[lang] = src
    save(data)
    return data, src


@R.serialized
def inspect_draft(pid: str) -> tuple[list[str], list[str]]:
    """Draft compatibility check; unlike export, do not allocate a ZIP to discard it."""
    data = load(pid)
    glb = R.safe_child(project_dir(pid), "model.glb").read_bytes()
    return validate(data, glb)


@R.serialized
def export(pid: str) -> tuple[bytes | None, list[str], list[str]]:
    data = load(pid)
    glb = R.safe_child(project_dir(pid), "model.glb").read_bytes()
    errors, warnings = validate(data, glb)
    if errors:
        return None, errors, warnings
    return build_stark(data, glb), errors, warnings


@R.serialized
def draft_pdf(pid: str, expected_version: int | None = None) -> bytes:
    """Export a consistent mutable-draft snapshot without creating a publication."""
    try:
        data = load(pid)
    except (json.JSONDecodeError, TypeError, AttributeError) as exc:
        raise R.NotPublishable(["Черновик повреждён: project.json"]) from exc
    R.check_version(data, expected_version)
    try:
        parts, steps, hints = data["parts"], data["steps"], data["hints"]
        R.check_steps(steps)
        ids = [p["id"] for p in parts]
        if (not parts or not steps or not all(R.text_id(i) for i in ids) or
                len(ids) != len(set(ids)) or not all(isinstance(h, dict) for h in hints.values()) or
                not all(R.text_id(s.get("id")) and R.text_id(s.get("hintKey")) for s in steps) or
                not all(R.string(t) for h in hints.values() for t in h.values())):
            raise ValueError("Неверный состав проекта")
        used = [pid for s in steps for pid in R.step_parts(s)]
        if not set(used).issubset(ids) or len(used) != len(set(used)):
            raise ValueError("Шаги содержат неизвестные или повторяющиеся детали")
        glb = R.safe_child(project_dir(pid), "model.glb").read_bytes()
        # Validate the embedded model before any importer can resolve external URIs.
        magic, version, total, length, kind = struct.unpack_from("<4s4I", glb)
        if magic != b"glTF" or version != 2 or total != len(glb) or kind != 0x4e4f534a or not 0 < length <= min(total - 20, 8_000_000):
            raise ValueError("Повреждена 3D-модель")
        header = json.loads(glb[20:20+length])
        if any("uri" in x for group in ("buffers", "images") for x in header.get(group, [])):
            raise ValueError("Внешние ресурсы модели не поддерживаются")
        if data.get("modelDigest") and hashlib.sha256(glb).hexdigest() != data["modelDigest"]:
            raise ValueError("Геометрия не соответствует черновику. Пересчитайте план.")
        if not set(ids).issubset(glb_node_names(glb)):
            raise ValueError("Некоторые детали отсутствуют в 3D-модели")
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, struct.error, OSError, RuntimeError) as exc:
        logging.getLogger(__name__).warning("Invalid draft for PDF: %s", type(exc).__name__)
        raise R.NotPublishable(["Черновик или 3D-модель повреждены. Проверьте состав шагов и пересчитайте план."]) from exc
    data.pop("publication", None)
    # A review note on one step is not an approval of a draft document.
    try:
        from .deliverables import render_pdf
        blob = render_pdf(data, glb, draft=True)
        if not isinstance(blob, bytes) or not blob.startswith(b"%PDF-"):
            raise ValueError("invalid PDF")
        return blob
    except Exception as exc:
        logging.getLogger(__name__).exception("Draft PDF generation failed")
        raise R.PublicationOutputError("Не удалось подготовить PDF-черновик") from exc
