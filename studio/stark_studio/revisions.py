"""Local, immutable publications. An approval is a recorded declaration, not authentication."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import tempfile
import threading
import uuid
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

# Striped locks bound memory; a file lock serializes multiple Studio worker processes.
_LOCKS = [threading.RLock() for _ in range(64)]
_HELD = threading.local()
_LOG = logging.getLogger(__name__)
_REV = re.compile(r"r-[a-f0-9]{16}\Z")

def utc():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")

def safe_child(d: Path, name: str) -> Path:
    if not name or Path(name).name != name or name in (".", "..") or "\\" in name:
        raise ValueError("Недопустимое имя файла")
    p = d / name
    if p.is_symlink():
        raise ValueError("Символьные ссылки не поддерживаются")
    return p

@contextmanager
def locked(d: Path):
    held = getattr(_HELD, "paths", set())
    if d in held:
        yield
        return
    with _LOCKS[hash(d) % len(_LOCKS)]:
        lockdir = safe_child(d.parent, ".locks")
        lockdir.mkdir(exist_ok=True)
        name = hashlib.sha256(d.name.encode()).hexdigest()
        with safe_child(lockdir, name).open("a+b") as handle:
            if os.name == "nt":
                import msvcrt
                if not handle.tell():
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            _HELD.paths = held | {d}
            try:
                yield
            finally:
                _HELD.paths = held
                if os.name == "nt":
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

def serialized(func):
    @wraps(func)
    def wrapper(pid, *args, **kwargs):
        from .project import project_dir
        with locked(project_dir(pid)):
            return func(pid, *args, **kwargs)
    return wrapper

def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()

def atomic(p: Path, blob: bytes):
    with tempfile.NamedTemporaryFile(dir=p.parent, prefix=".write-", delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(p)
    finally:
        temp.unlink(missing_ok=True)

class Conflict(ValueError):
    pass

class PublicationOutputError(RuntimeError):
    """No publication committed because an immutable output could not be generated."""

class NotPublishable(ValueError):
    def __init__(self, errors):
        self.errors = errors
        super().__init__("; ".join(errors))

def check_version(data, expected):
    if expected is not None and expected != data.get("draftVersion", 0):
        raise Conflict("Черновик изменён в другом окне. Обновите проект перед сохранением.")

def string(v, limit=8192):
    return isinstance(v, str) and len(v) <= limit

def text_id(v):
    return string(v, 200) and bool(v.strip())

def number(v):
    return type(v) in (int, float) and abs(v) <= 1e15 and math.isfinite(v)

def valid_path(v):
    return v is None or (isinstance(v, list) and 2 <= len(v) <= 1024 and
        all(isinstance(pt, list) and len(pt) == 3 and all(number(n) for n in pt) for pt in v))

def step_parts(st):
    return st["parts"] + [p for f in st.get("fasteners", []) for p in f["partIds"]]

def check_steps(steps):
    """A draft may omit parts/instructions, but its structure must remain readable by every client."""
    if not isinstance(steps, list) or len(steps) > 10000:
        raise ValueError("Слишком много шагов или неверный список")
    seen_keys = set()
    for i, st in enumerate(steps, 1):
        error = lambda: ValueError(f"Шаг {i}: неверные поля, идентификаторы или траектория")
        if not isinstance(st, dict) or not isinstance(st.get("parts"), list) or not all(text_id(x) for x in st["parts"]):
            raise error()
        key = st.get("hintKey")
        if key is not None:
            if not text_id(key) or key in seen_keys:
                raise error()
            seen_keys.add(key)
        for k in ("title", "tool", "unit"):
            if st.get(k) is not None and not string(st[k]):
                raise error()
        for k in ("review",):
            if st.get(k) is not None and not string(st[k]):
                raise error()
        if "hintStale" in st and type(st["hintStale"]) is not bool:
            raise error()
        if not isinstance(st.get("checks", []), list) or not all(string(c) for c in st.get("checks", [])):
            raise error()
        if st.get("camera") is not None and not isinstance(st["camera"], dict):
            raise error()
        groups = st.get("fasteners", [])
        if not isinstance(groups, list):
            raise error()
        for g in groups:
            if (not isinstance(g, dict) or not text_id(g.get("name")) or not isinstance(g.get("partIds"), list)
                or not all(text_id(x) for x in g["partIds"]) or type(g.get("qty")) is not int
                or g["qty"] != len(g["partIds"]) or not g["qty"]
                or (g.get("torqueNm") is not None and (not number(g["torqueNm"]) or g["torqueNm"] < 0))):
                raise error()
        for obj, ids in [(st, st["parts"])] + [(g, g["partIds"]) for g in groups]:
            paths = obj.get("partPaths", {})
            if not isinstance(paths, dict) or not set(paths).issubset(ids) or not all(valid_path(v) for v in paths.values()):
                raise error()
        if not valid_path(st.get("insertPath")):
            raise error()
        res = st.get("reviewResolution")
        if res is not None and (not isinstance(res, dict) or not text_id(res.get("reviewer"))
                                or not string(res.get("reason"), 2000) or not res["reason"].strip()):
            raise ValueError(f"Шаг {i}: укажите автора и причину согласования")

def baseline(data):
    return [{"parts":step_parts(s), "issue":s["review"]} for s in data["steps"] if s.get("review")]

def _contexts(steps, hints):
    prefix = hashlib.sha256()
    for s in steps:
        # Order of installation affects the engineering assessment of all subsequent steps.
        selected = {k:s.get(k) for k in ("parts","fasteners","partPaths","insertPath","review","tool","checks","title","hintStale")}
        selected["hints"] = {lang: texts.get(s.get("hintKey"), "") for lang, texts in hints.items() if texts.get(s.get("hintKey"), "")}
        h = prefix.copy()
        h.update(dump(selected))
        yield h.hexdigest()
        prefix.update(dump(step_parts(s)))

MANUAL_PATH = "Траектория изменена вручную; проверьте последовательность и зазоры."

def _part_paths(steps):
    paths = {}
    for s in steps:
        for pid in s["parts"]:
            paths[pid] = (s.get("partPaths") or {}).get(pid, s.get("insertPath"))
        for group in s.get("fasteners", []):
            for pid in group["partIds"]:
                paths[pid] = (group.get("partPaths") or {}).get(pid)
    return paths

def reconcile(old, new_steps, hints):
    issues = old.setdefault("reviewBaseline", baseline(old))
    old_paths = _part_paths(old["steps"])
    tracked = {p for row in issues if row["issue"] == MANUAL_PATH for p in row["parts"]}
    changed = sorted(p for p, path in _part_paths(new_steps).items()
                     if p in old_paths and path != old_paths[p] and p not in tracked)
    if changed:
        issues.append({"parts":changed, "issue":MANUAL_PATH})
    by_part = {}
    for row in issues:
        for p in row["parts"]:
            by_part.setdefault(p, []).append(row["issue"])
    prior = {s["hintKey"]:(s,c) for s,c in zip(old["steps"], _contexts(old["steps"], old["hints"]))}
    for s in new_steps:
        old_step, _ = prior.get(s["hintKey"], ({}, None))
        if old_step and sorted(step_parts(old_step)) != sorted(step_parts(s)):
            old_text = old["hints"].get("ru", {}).get(s["hintKey"])
            if old_text and old_text == hints.get("ru", {}).get(s["hintKey"]):
                s["hintStale"] = True
        concerns = dict.fromkeys(msg for p in step_parts(s) for msg in by_part.get(p, ()))
        if concerns:
            extra = s.get("review")
            if extra and extra != old_step.get("review") and extra not in concerns:
                concerns[extra] = None
            s["review"] = "; ".join(concerns)
    for s, context in zip(new_steps, _contexts(new_steps, hints)):
        submitted = s.pop("reviewResolution", None)
        if not submitted or not s.get("review"):
            continue
        previous, pc = prior.get(s["hintKey"], ({}, None))
        oldres = previous.get("reviewResolution") or {}
        if oldres and oldres.get("context") == context == pc and all(oldres.get(k) == submitted.get(k) for k in ("reason","reviewer")):
            s["reviewResolution"] = oldres
        elif pc == context and (not oldres or oldres.get("context") == context or "context" not in submitted):
            s["reviewResolution"] = {"reason": submitted["reason"].strip(), "reviewer": submitted["reviewer"].strip(),
                                     "issue": s["review"], "reviewedAt": utc(), "context": context}
        # Changed context must be saved, then reviewed anew. Never rebind a stale approval.

def publication_errors(data, glb):
    from .package import validate
    try:
        check_steps(data["steps"])
        errors, _ = validate(data, glb)
        ids = [p["id"] for p in data["parts"]]
        if not ids or not data["steps"]:
            errors.append("Нет деталей или шагов")
        if len(set(ids)) != len(ids):
            errors.append("Повтор идентификатора детали")
        used = Counter(p for s in data["steps"] for p in step_parts(s))
        if missing := sorted(set(ids) - used.keys()):
            errors.append("Детали без шага: " + ", ".join(missing))
        for s, ctx in zip(data["steps"], _contexts(data["steps"], data["hints"])):
            res = s.get("reviewResolution") or {}
            if not str(s.get("title") or "").strip():
                errors.append(f"{s['id']}: пустое название шага")
            if s.get("review") and (res.get("context") != ctx or res.get("issue") != s["review"] or not res.get("reviewedAt")):
                errors.append(f"{s['id']}: требуется проверка технологом: {s['review']}")
            if s.get("hintStale"):
                errors.append(f"{s['id']}: проверьте устаревшую подсказку")
        return errors
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        return ["Повреждена модель или структура проекта; проверьте черновик"]

def revisions_dir(d):
    return safe_child(d, "revisions")

def snapshot(d, rev):
    if not _REV.fullmatch(rev):
        raise FileNotFoundError()
    p = safe_child(revisions_dir(d), rev)
    if not p.is_dir():
        raise FileNotFoundError()
    return p

def list_revisions(d):
    root = revisions_dir(d)
    if not root.is_dir():
        return []
    rows = [json.loads(safe_child(snapshot(d, p.name), "publication.json").read_bytes())
            for p in root.iterdir() if _REV.fullmatch(p.name) and not p.is_symlink() and p.is_dir()]
    return sorted(rows, key=lambda m: m["createdAt"], reverse=True)

@serialized
def publish(pid, label, approved_by, expected_version=None):
    from . import project as P
    from .package import build_stark
    from shutil import rmtree
    if not text_id(label) or not text_id(approved_by):
        raise NotPublishable(["Укажите название версии и имя утвердившего технолога (до 200 символов)"])
    d = P.project_dir(pid)
    data = P.load(pid)
    check_version(data, expected_version)
    try:
        glb = safe_child(d, "model.glb").read_bytes()
    except FileNotFoundError:
        raise NotPublishable(["В проекте нет model.glb"])
    errors = publication_errors(data, glb)
    if data.get("modelDigest") and hashlib.sha256(glb).hexdigest() != data["modelDigest"]:
        errors.append("Геометрия не соответствует сохранённому черновику; пересчитайте план")
    if errors:
        raise NotPublishable(errors)
    root = revisions_dir(d)
    root.mkdir(exist_ok=True)
    rev = "r-" + uuid.uuid4().hex[:16]
    meta = {"revision":rev, "label":label.strip(), "approvedBy":approved_by.strip(), "createdAt":utc(),
            "draftVersion":data.get("draftVersion",0)}
    data["publication"] = meta
    try:
        from .deliverables import render_pdf
        pdf = render_pdf(data, glb)
        if not isinstance(pdf, bytes) or not pdf.startswith(b"%PDF-"):
            raise ValueError("invalid PDF output")
    except Exception as exc:
        _LOG.exception("Could not produce publication PDF")
        raise PublicationOutputError("Не удалось подготовить PDF; версия не опубликована") from exc
    folder = Path(tempfile.mkdtemp(prefix=".publishing-", dir=root))
    try:
        for name, blob in (("project.json",dump(data)), ("model.glb",glb),
                           ("publication.json",dump(meta)), ("instruction.stark",build_stark(data, glb)), ("instruction.pdf",pdf)):
            atomic(folder / name, blob)
        folder.rename(root / rev)
    finally:
        rmtree(folder, ignore_errors=True)
    return meta
