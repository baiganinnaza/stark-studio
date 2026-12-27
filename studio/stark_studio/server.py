"""HTTP API + веб-редактор. Запуск: stark-studio serve (по умолчанию только localhost)."""
from __future__ import annotations

import tempfile
from urllib.parse import quote, urlsplit
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictBool, StrictInt
from starlette.concurrency import run_in_threadpool

from . import revisions as R
from . import device as D
from . import link as L
from . import project as P
from .samples import write_sample_step

EDITOR_DIR = Path(__file__).parent / "editor"
MAX_UPLOAD = 300 * 1024 * 1024
MAX_THUMB = 1024 * 1024

app = FastAPI(title="Stark Studio", version="0.1")


# Bound JSON and multipart bodies before the framework buffers/parses them. Never
# trust Content-Length alone. Reject cross-origin browser writes to this local tool.
class LocalRequestGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH", "DELETE"}:
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        origin = headers.get(b"origin")
        async def reject(status, reason):
            await JSONResponse({"detail":reason}, status_code=status)(scope, receive, send)
        if origin:
            try:
                claimed = urlsplit(origin.decode("ascii"))
                same = claimed.scheme in {"https", "http"} and claimed.netloc.lower() == headers.get(b"host", b"").decode("ascii").lower()
            except (ValueError, UnicodeError):
                same = False
            if not same:
                return await reject(403, "Запись разрешена только из редактора на том же адресе")
        path = scope["path"].rstrip("/")
        cap = (MAX_UPLOAD + (1 << 20) if path == "/api/projects" and scope["method"] == "POST"
               else MAX_THUMB if path.endswith("/thumb.png") else 16 << 20)
        try:
            length = int(headers.get(b"content-length", b"0"))
        except ValueError:
            return await reject(400, "Некорректная длина запроса")
        if length > cap:
            return await reject(413, "Запрос превышает допустимый размер")
        # Spool chunked requests once on disk; avoids materializing oversized JSON in memory.
        if length == 0 or b"transfer-encoding" in headers:
            with tempfile.SpooledTemporaryFile(max_size=1<<20) as f:
                size = 0
                while True:
                    event = await receive()
                    if event["type"] != "http.request":
                        return
                    chunk = event.get("body", b"")
                    size += len(chunk)
                    if size > cap:
                        return await reject(413, "Запрос превышает допустимый размер")
                    f.write(chunk)
                    if not event.get("more_body"):
                        break
                f.seek(0)
                async def replay():
                    block = f.read(1<<16)
                    return {"type":"http.request", "body":block, "more_body":f.tell() < size}
                return await self.app(scope, replay, send)
        # ASGI servers enforce HTTP framing; also verify bytes supplied by the transport.
        size = 0
        async def counted():
            nonlocal size
            event = await receive()
            size += len(event.get("body", b""))
            if size > cap:
                raise HTTPException(413, "Запрос превышает допустимый размер")
            return event
        return await self.app(scope, counted, send)

app.add_middleware(LocalRequestGuard)


@app.exception_handler(R.Conflict)
async def on_conflict(request, exc):
    return JSONResponse({"detail":str(exc)}, status_code=409)

@app.exception_handler(R.PublicationOutputError)
async def on_failed_output(request, exc):
    return JSONResponse({"detail":str(exc)}, status_code=503)


@app.exception_handler(R.NotPublishable)
async def on_invalid_publication(request, exc):
    return JSONResponse({"detail":exc.errors}, status_code=422)


def _get(pid: str) -> dict:
    try:
        return P.load(pid)
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "Проект не найден")


@app.get("/api/projects")
def projects():
    return P.list_projects()


@app.post("/api/projects")
async def upload(file: UploadFile = File(...), up_axis: str = Form("Z")):
    fname = Path((file.filename or "").replace("\\", "/")).name[:240]
    if not fname.lower().endswith((".step", ".stp")):
        raise HTTPException(400, "Нужен файл .step или .stp")
    if up_axis.upper() not in ("Z", "Y"):
        raise HTTPException(400, "up_axis: Z или Y")
    with tempfile.TemporaryDirectory(prefix="stark-import-") as tmp:
        dst = Path(tmp) / "source.step"
        size = 0
        with dst.open("wb") as out:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "Файл больше 300 МБ")
                out.write(chunk)
        try:
            data = await run_in_threadpool(P.create_project, dst, fname, up_axis.upper())
        except ValueError as e:
            raise HTTPException(422, str(e))
    return data


@app.post("/api/samples/gearbox")
def sample():
    with tempfile.TemporaryDirectory() as d:
        f = write_sample_step(Path(d) / "gearbox_module.step")
        return P.create_project(f, "gearbox_module.step")


@app.get("/api/projects/{pid}")
def get_project(pid: str):
    return _get(pid)


@app.get("/api/projects/{pid}/model.glb")
def model(pid: str):
    _get(pid)
    return FileResponse(R.safe_child(P.project_dir(pid), "model.glb"), media_type="model/gltf-binary")


class Rename(BaseModel):
    name: str


@app.patch("/api/projects/{pid}")
def rename_project(pid: str, body: Rename):
    _get(pid)
    try:
        return P.rename(pid, body.name)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/projects/{pid}")
def delete_project(pid: str):
    _get(pid)
    P.delete(pid)
    return {"deleted": pid}


@app.get("/api/projects/{pid}/thumb.png")
def get_thumb(pid: str):
    _get(pid)
    f = R.safe_child(P.project_dir(pid), "thumb.png")
    if not f.exists():
        raise HTTPException(404, "Миниатюры нет")
    return FileResponse(f, media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.put("/api/projects/{pid}/thumb.png")
async def put_thumb(pid: str, request: Request):
    """Миниатюра для стартового экрана: рисует редактор, сервер только хранит."""
    _get(pid)
    png = await request.body()
    if not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) > MAX_THUMB:
        raise HTTPException(400, "Нужен PNG до 1 МБ")
    R.atomic(R.safe_child(P.project_dir(pid), "thumb.png"), png)
    return {"size": len(png)}


class StepsUpdate(BaseModel):
    expected_version: StrictInt | None = None
    steps: list[dict]
    hints: dict[str, dict[str, str]] | None = None


@app.put("/api/projects/{pid}/steps")
def put_steps(pid: str, body: StepsUpdate):
    _get(pid)
    try:
        return P.update_steps(pid, body.steps, body.hints, body.expected_version)
    except R.Conflict:
        raise
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/projects/{pid}/replan")
def replan(pid: str, expected_version: int | None = None):
    _get(pid)
    return P.replan(pid, expected_version)


class HintsRequest(BaseModel):
    expected_version: StrictInt | None = None
    allow_llm: StrictBool = False
    lang: str = "ru"
    only_missing: bool = False
    keys: list[str] | None = None


@app.post("/api/projects/{pid}/hints")
def hints(pid: str, body: HintsRequest):
    _get(pid)
    if body.lang not in ("ru", "kk", "en"):
        raise HTTPException(400, "lang: ru, kk или en")
    data, src = P.regenerate_hints(pid, body.lang, body.only_missing, body.keys, use_llm=body.allow_llm, expected_version=body.expected_version)
    return {"project": data, "source": src}


@app.get("/api/projects/{pid}/validate")
def validate(pid: str):
    _get(pid)
    errors, warnings = P.inspect_draft(pid)
    return {"errors": errors, "warnings": warnings}


@app.get("/api/projects/{pid}/export")
def export(pid: str):
    data = _get(pid)
    blob, errors, warnings = P.export(pid)
    if blob is None:
        return JSONResponse({"errors": errors, "warnings": warnings}, status_code=422)
    fname = f"{pid}.stark"
    return Response(blob, media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}", "X-Stark-Warnings": str(len(warnings))})


@app.get("/api/projects/{pid}/draft.pdf")
def export_draft_pdf(pid: str, expected_version: int | None = None):
    try:
        blob = P.draft_pdf(pid, expected_version)
    except (R.Conflict, R.NotPublishable):
        raise
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "Проект не найден")
    return Response(blob, media_type="application/pdf", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(pid + '-DRAFT.pdf')}",
        "Cache-Control": "no-store", "X-Stark-Status": "draft",
    })


class PublishRequest(BaseModel):
    label: str
    approved_by: str
    expected_version: StrictInt | None = None


@app.post("/api/projects/{pid}/publish")
def publish(pid: str, body: PublishRequest):
    _get(pid)
    return R.publish(pid, body.label, body.approved_by, body.expected_version)


@app.get("/api/projects/{pid}/revisions")
def revisions(pid: str):
    _get(pid)
    return R.list_revisions(P.project_dir(pid))


def _snapshot(pid: str, revision: str) -> Path:
    try:
        return R.snapshot(P.project_dir(pid), revision)
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "Опубликованная версия не найдена")


@app.get("/api/projects/{pid}/revisions/{revision}")
def get_revision(pid: str, revision: str):
    f = R.safe_child(_snapshot(pid, revision), "project.json")
    return FileResponse(f, media_type="application/json")


@app.get("/api/projects/{pid}/revisions/{revision}/model.glb")
def get_revision_model(pid: str, revision: str):
    f = R.safe_child(_snapshot(pid, revision), "model.glb")
    return FileResponse(f, media_type="model/gltf-binary")


@app.get("/api/projects/{pid}/revisions/{revision}/export")
def get_revision_export(pid: str, revision: str):
    f = R.safe_child(_snapshot(pid, revision), "instruction.stark")
    return FileResponse(f, media_type="application/zip", filename=f"{pid}_{revision}.stark")


@app.get("/api/projects/{pid}/revisions/{revision}/pdf")
def get_revision_pdf(pid: str, revision: str):
    folder = _snapshot(pid, revision)
    f = R.safe_child(folder, "instruction.pdf")
    if not f.is_file():
        # Legacy prototype revisions might predate frozen PDFs. Do not silently
        # regenerate them with changed fonts or code; publish a new revision.
        raise HTTPException(404, "В этой версии PDF не сохранён. Опубликуйте новую версию.")
    return FileResponse(f, media_type="application/pdf", filename=f"{pid}_{revision}.pdf")


@app.get("/api/glasses")
def glasses():
    """Очки, подключённые по USB (через adb)."""
    try:
        return {"adb": D.find_adb(), "devices": D.list_devices(), "error": None}
    except D.DeviceError as e:
        return {"adb": D.find_adb(), "devices": [], "error": str(e)}


class GlassesRequest(BaseModel):
    serial: str | None = None


@app.post("/api/projects/{pid}/glasses")
def to_glasses(pid: str, body: GlassesRequest):
    """Собрать .stark и отправить на очки по кабелю."""
    _get(pid)
    blob, errors, warnings = P.export(pid)
    if blob is None:
        return JSONResponse({"errors": errors, "warnings": warnings}, status_code=422)
    try:
        r = D.send_package(blob, pid, body.serial)
    except D.DeviceError as e:
        raise HTTPException(409, str(e))
    if L.hub.running:
        # заодно сопрячь очки для Wi‑Fi: дальше пакеты придут и без кабеля
        try:
            D.push_link(r["serial"], L.hub.pairing())
            r["linkPaired"] = True
        except D.DeviceError:
            r["linkPaired"] = False
    return {**r, "warnings": warnings}


# ---------- передача на очки по Wi‑Fi (QR) ----------

class LinkStart(BaseModel):
    port: int | None = None


@app.get("/api/link")
def link_status():
    return L.hub.status()


@app.post("/api/link/start")
def link_start(body: LinkStart | None = None):
    try:
        L.hub.start(port=body.port if body else None)
    except OSError as e:
        raise HTTPException(409, f"Порт {L.hub.port} занят или недоступен: {e.strerror or e}")
    return L.hub.status()


@app.post("/api/link/stop")
def link_stop():
    L.hub.stop()
    return L.hub.status()


@app.post("/api/link/reset")
def link_reset():
    L.hub.reset_token()
    return L.hub.status()


@app.get("/api/link/qr.svg")
def link_qr(i: int = 0):
    st = L.hub.status()
    if not st["running"]:
        raise HTTPException(409, "Передача на очки по Wi‑Fi выключена")
    urls = st["pairUrls"]
    return Response(L.qr_svg(urls[min(max(i, 0), len(urls) - 1)]), media_type="image/svg+xml",
                    headers={"Cache-Control": "no-store"})


@app.post("/api/projects/{pid}/send")
def send_to_glasses(pid: str):
    """Собрать .stark и сделать его текущим пакетом для очков по Wi‑Fi. Очки заберут его сами."""
    data = _get(pid)
    blob, errors, warnings = P.export(pid)
    if blob is None:
        return JSONResponse({"errors": errors, "warnings": warnings}, status_code=422)
    if not L.hub.running:
        try:
            L.hub.start()
        except OSError as e:
            raise HTTPException(409, f"Не удалось включить передачу по Wi‑Fi: {e.strerror or e}")
    cur = L.hub.publish(blob, pid, data["name"], len(data["steps"]))
    return {"sent": cur, "warnings": warnings, "link": L.hub.status()}


app.mount("/", StaticFiles(directory=EDITOR_DIR, html=True), name="editor")
