"""Offline, read-only publication outputs for the industrial assembly workflow."""
from __future__ import annotations

import io
import json
import logging
import re
import hashlib
from pathlib import Path
import struct
from threading import Lock
from xml.sax.saxutils import escape

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageChops
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen.canvas import Canvas
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (Image as DocImage, KeepTogether, LongTable, PageBreak,
                                Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle)

_LOG = logging.getLogger(__name__)
_FONT = "StarkOperatorUnicode"
_FONT_PATH = Path(__file__).parent / "editor" / "fonts" / "player-DejaVuSans.ttf"
_LOCK = Lock()
_CYAN, _AMBER = (56, 151, 181), (224, 142, 55)
# Orthonormal view basis for a fixed isometric view of each group in its installed pose.
_BASIS = np.array([[1, 0, -1], [-1, 2, -1], [1, 1, 1]], dtype=float)
_BASIS /= np.linalg.norm(_BASIS, axis=1)[:, None]


def _font():
    with _LOCK:
        if _FONT not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(_FONT, str(_FONT_PATH)))


def _scene(glb):
    """Only Studio-generated, embedded GLBs; never resolve user-supplied URIs."""
    import trimesh
    if len(glb) < 20 or glb[:4] != b"glTF":
        raise ValueError("invalid GLB")
    version, total, size, kind = struct.unpack_from("<4I", glb, 4)
    if version != 2 or total != len(glb) or kind != 0x4e4f534a or size > min(8_000_000, total - 20):
        raise ValueError("invalid GLB header")
    header = json.loads(glb[20:20 + size])
    if any("uri" in x for x in [*header.get("buffers", []), *header.get("images", [])]):
        raise ValueError("external buffers/images are not supported")
    # The publication pipeline produces triangle meshes with embedded geometry and flat colours.
    return trimesh.load(io.BytesIO(glb), file_type="glb", force="scene", process=False)


def _step_image(scene, part_colors):
    """CAD triangle projection, not a motion/collision simulation. Draw each part only on its step."""
    triangles, shades = [], []
    total = 0
    for pid, color in part_colors:
        if pid not in scene.graph.nodes_geometry:
            return None
        transform, geom = scene.graph[pid]
        mesh = scene.geometry[geom]
        total += len(mesh.faces)
        if total > 300_000 or len(mesh.faces) == 0:
            return None  # Never sample triangles then imply the resulting model is complete.
        # Transform local vertices to metres in the common glTF frame, then project.
        world = mesh.vertices @ transform[:3, :3].T + transform[:3, 3]
        tri = (world @ _BASIS.T)[mesh.faces]
        if not np.isfinite(tri).all():
            return None
        normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-16)
        # Two-sided CAD faces; intentionally keep the drawing legible on white paper.
        strength = .58 + .42 * np.abs(normal @ np.array([-.36, .48, .8]))
        shades.append((strength[:, None] * color).clip(0, 255).astype("uint8"))
        triangles.append(tri)
    if not triangles:
        return None
    faces, palette = np.concatenate(triangles), np.concatenate(shades)
    pts = faces[:, :, :2].copy()
    lo, hi = pts.min(axis=(0, 1)), pts.max(axis=(0, 1))
    w, h = 840, 324
    scale = min((w - 48) / max(hi[0]-lo[0], 1e-9), (h - 32) / max(hi[1]-lo[1], 1e-9))
    pts -= (lo + hi) / 2
    pts *= [scale, -scale]
    pts += [w / 2, h / 2]
    polygons = np.rint(pts).astype("int32").reshape(-1, 6).tolist()
    rgb = [tuple(c) for c in palette.tolist()]
    image = Image.new("RGB", (w, h), "#f3f6f7")
    draw = ImageDraw.Draw(image)
    for k in faces[:, :, 2].mean(axis=1).argsort(kind="stable"):
        draw.polygon(polygons[k], fill=rgb[k])
    buf = io.BytesIO()
    image.save(buf, format="PNG", optimize=False)
    buf.seek(0)
    return buf


def _text(value):
    # Protect Paragraph's limited XML dialect from arbitrary CAD and author text.
    s = str(value or "")
    return escape("".join(c for c in s if c in "\n\t" or ord(c) >= 32)).replace("\n", "<br/>")


# Monochrome technical illustration palette. The legend is repeated with the drawings.
_DETAIL = (190, 190, 190)
_FASTENER = (100, 100, 100)
_CONTEXT = (225, 225, 225)


def _rasterize_gray(faces, shades, w=1000, h=420):
    """Depth-test projected triangles at pixel centres in bounded NumPy batches.

    unlike centroid-depth painter sorting, intersecting or long faces cannot hide a
    nearer neighbouring face merely because their centroid is further forward.
    """
    pts=faces[:,:,:2].copy()
    lo,hi=pts.min(axis=(0,1)),pts.max(axis=(0,1))
    scale=min((w-50)/max(hi[0]-lo[0],1e-9),(h-34)/max(hi[1]-lo[1],1e-9))
    pts -= (lo+hi)/2
    pts *= [scale,-scale]
    pts += [w/2,h/2]
    mins=np.maximum(np.floor(pts.min(axis=1)).astype(int),0)
    maxs=np.minimum(np.ceil(pts.max(axis=1)).astype(int),[w-1,h-1])
    sizes=np.maximum(maxs-mins+1,1)
    factors=2**np.ceil(np.log2(sizes)).astype(int)
    # Bound the number of candidate points per batch, including wide oblique faces.
    bins=np.unique(factors,axis=0)
    depth=np.full(w*h,-np.inf)
    grey=np.full(w*h,255,dtype=np.uint8)
    for bw,bh in bins:
        ik=np.where((factors[:,0]==bw)&(factors[:,1]==bh))[0]
        yy,xx=np.meshgrid(np.arange(bh),np.arange(bw),indexing="ij")
        coords=np.stack([xx.ravel(),yy.ravel()],axis=1)
        batch=max(1,150_000//(bw*bh))
        for off in range(0,len(ik),batch):
            ids=ik[off:off+batch]
            pos=mins[ids,None,:]+coords[None,:,:]
            rel=(pos+.5)-pts[ids,0,None,:]
            e1=pts[ids,1]-pts[ids,0]
            e2=pts[ids,2]-pts[ids,0]
            den=e1[:,0]*e2[:,1]-e1[:,1]*e2[:,0]
            ok_den=np.abs(den)>1e-12
            den=np.where(ok_den,den,1.)
            u=(rel[:,:,0]*e2[:,1,None]-rel[:,:,1]*e2[:,0,None])/den[:,None]
            v=(e1[:,0,None]*rel[:,:,1]-e1[:,1,None]*rel[:,:,0])/den[:,None]
            valid=ok_den[:,None]&(u>=-1e-8)&(v>=-1e-8)&(u+v<=1+1e-8) &(pos[:,:,0]<w)&(pos[:,:,1]<h)
            rr,cc=np.where(valid)
            if not len(rr): continue
            xyz=faces[ids,:,2]
            dd=xyz[rr,0]+u[rr,cc]*(xyz[rr,1]-xyz[rr,0])+v[rr,cc]*(xyz[rr,2]-xyz[rr,0])
            pix=pos[rr,cc,1]*w+pos[rr,cc,0]
            np.maximum.at(depth,pix,dd)
            top=dd>=depth[pix]
            grey[pix[top]]=shades[ids[rr[top]]]
    return Image.fromarray(grey.reshape(h,w))


def _technical_image(scene, colored):
    """Orthographic CAD projection with true depth ordering and visible boundary emphasis."""
    if scene is None: return None
    faces,tones=[],[]
    names=set(scene.graph.nodes_geometry)
    total=0
    for pid,color in colored:
        if pid not in names: return None
        tf,geom=scene.graph[pid]
        mesh=scene.geometry[geom]
        total+=len(mesh.faces)
        if total>600_000 or not len(mesh.faces): return None
        world=mesh.vertices @ tf[:3,:3].T + tf[:3,3]
        tri=(world @ _BASIS.T)[mesh.faces]
        if not np.isfinite(tri).all(): return None
        norm=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
        norm/=np.maximum(np.linalg.norm(norm,axis=1,keepdims=True),1e-16)
        strength=.65 + .35*np.abs(norm @ np.array([-.36,.48,.8]))
        tones.append((strength*color[0]).clip(0,255).astype("uint8"))
        faces.append(tri)
    if not faces: return None
    im=_rasterize_gray(np.concatenate(faces),np.concatenate(tones))
    edge=im.filter(ImageFilter.FIND_EDGES).point(lambda x:255-min(120,max(0,x-30)))
    ImageDraw.Draw(edge).rectangle((0,0,edge.width-1,edge.height-1),outline=255)
    im=ImageChops.multiply(im,edge)
    out=io.BytesIO()
    im.save(out,format="PNG")
    out.seek(0)
    return out


def _overview_hidden_parts(data, parts):
    """Explicit, validated part IDs take precedence over an unambiguous exact cover name.

    This changes only the drawing, never the assembly or the operations. Generic name
    substring matches and ambiguous covers are deliberately not acted on.
    """
    if "overviewHiddenParts" in data:
        chosen=data["overviewHiddenParts"]
        if not isinstance(chosen,list) or any(not isinstance(x,str) or x not in parts for x in chosen):
            return []
        chosen=list(dict.fromkeys(chosen))
        return chosen if 0<len(chosen)<len(parts) else []
    candidates=[pid for pid,part in parts.items()
                if re.fullmatch(r"(?:cover|top cover|enclosure cover|top panel|крышка корпуса)(?:[:#]\d+)?",
                                str(part.get("name","")).strip(),re.IGNORECASE)]
    return candidates if len(candidates)==1 and len(parts)>1 else []


def render_pdf(data: dict, glb: bytes | None = None, *, draft: bool = False) -> bytes:
    """Generate a technical instruction from a frozen publication or explicit non-production draft.

    The formatting is ESTD-informed, not a claim of complete compliance or a signed engineering
    document. In particular, imported CAD cannot establish materials, tolerances or safe process.
    """
    meta = {} if draft else (data.get("publication") or {})
    if not data.get("steps") or (not draft and not all(meta.get(k) for k in ("revision","approvedBy","createdAt"))):
        raise ValueError("Для PDF нужна опубликованная редакция с шагами и сведениями об утверждении")
    _font()
    title_name = data.get("name") or data.get("id") or "Сборочная единица"
    revision = str(meta.get("revision") or "DRAFT")
    identity = str(data.get("id") or title_name)
    # Retain stable machine-readable identity while keeping the print title block concise.
    code = "ST-TI-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:10].upper()
    status = "ЧЕРНОВИК • НЕ ДЛЯ ПРОИЗВОДСТВА" if draft else "ОПУБЛИКОВАНО В STARK"
    body_w = 168*mm
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf,pagesize=A4,leftMargin=25*mm,rightMargin=17*mm,
                            topMargin=20*mm,bottomMargin=25*mm,
                            title=f"{code}: {title_name}",author="Stark Studio")
    def style(key,size,leading,**kw):
        return ParagraphStyle(key,fontName=_FONT,fontSize=size,leading=leading,
                              textColor=colors.black,alignment=TA_LEFT,splitLongWords=1,**kw)
    h1 = style("section",13,18,spaceBefore=10,spaceAfter=5,keepWithNext=True)
    h2 = style("op",11.5,16,spaceBefore=8,spaceAfter=4,keepWithNext=True)
    title_style = style("title",19,25,spaceAfter=9)
    body = style("body",9.5,14,spaceAfter=4)
    cell = style("cell",8.6,12)
    small = style("note",8.2,11.4,spaceAfter=4)
    caption = style("caption",8.3,11.6,spaceAfter=5)
    parts = {p["id"]:p for p in data.get("parts",[])}
    steps = data["steps"]
    scene = None
    if glb:
        try:
            scene = _scene(glb)
        except (ValueError,TypeError,KeyError,IndexError,OSError,struct.error):
            _LOG.warning("Could not read embedded publication geometry; diagrams omitted")
    story = []
    def p(txt,sty=body):
        return Paragraph(_text(txt),sty)
    def add(txt,sty=body):
        story.append(p(txt,sty))
    def table(rows,widths,header=True):
        t=LongTable([[p(x,cell) for x in row] for row in rows],
                    colWidths=[body_w*w for w in widths],repeatRows=int(header),
                    splitByRow=1,splitInRow=1,hAlign="LEFT")
        commands=[("VALIGN",(0,0),(-1,-1),"TOP"),("GRID",(0,0),(-1,-1),.4,colors.black),
                  ("LEFTPADDING",(0,0),(-1,-1),5),("RIGHTPADDING",(0,0),(-1,-1),5),
                  ("TOPPADDING",(0,0),(-1,-1),4),("BOTTOMPADDING",(0,0),(-1,-1),4)]
        if header:
            commands.append(("BACKGROUND",(0,0),(-1,0),colors.HexColor("#E7E7E7")))
        t.setStyle(TableStyle(commands))
        story.extend([t,Spacer(1,3*mm)])
    def note(txt):
        add(txt,small)
    def diagram(colored, caption_text, context=None):
        im = _technical_image(scene,colored)
        if im is None:
            add("Изображение деталей этого шага недоступно.",caption)
            return
        if context:
            ci=_technical_image(scene,context)
            if ci:
                half=body_w*.49
                a=DocImage(im,width=half,height=half*420/1000)
                b=DocImage(ci,width=half,height=half*420/1000)
                t=Table([[a,b],[p("А. Детали операции",caption),p("Б. Ближайший ранее установленный контекст",caption)]],
                        colWidths=[body_w/2]*2,hAlign="LEFT")
                t.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"TOP"),("LEFTPADDING",(0,0),(-1,-1),0),("RIGHTPADDING",(0,0),(-1,-1),0)]))
                story.extend([t,p(caption_text+" В виде Б светло-серым показаны ближайшие ранее установленные детали; прочие не отображены.",caption)])
                return
        width=body_w if caption_text.startswith("Рис.") else 130*mm
        pic=DocImage(im,width=width,height=width*420/1000)
        story.extend([pic,p(caption_text,caption)])
    def opnum(i):
        return f"{i*5:03d}"
    def qty(pid):
        v=parts.get(pid,{}).get("qty")
        return str(v) if v is not None else "—"
    def desc(pid):
        return str(parts.get(pid,{}).get("name") or pid)
    def fastening(s):
        return [pid for f in s.get("fasteners",[]) for pid in f.get("partIds",[])]
    def active(s):
        return list(s.get("parts",[]))+fastening(s)
    def mono(pid, fast):
        return (pid,_FASTENER if pid in fast or "fastener" in parts.get(pid,{}).get("tags",[]) else _DETAIL)
    def hint(s):
        hints=data.get("hints") or {}
        lang=next((l for l in dict.fromkeys(["ru","kk","en",*hints])
                   if (hints.get(l) or {}).get(s.get("hintKey"),"").strip()),None)
        return ((f"[{lang}] " if lang!="ru" else "")+hints[lang][s["hintKey"]]) if lang else "НЕ ЗАДАНО"

    # First sheet: identity and controlled-issue record (no fictional signature blocks).
    add("ТЕХНОЛОГИЧЕСКАЯ ИНСТРУКЦИЯ СБОРКИ",title_style)
    add(str(title_name),h1)
    table([["Обозначение документа",code],["Идентификатор изделия",identity],
           ["Редакция",revision],["Статус",status],["Название редакции",meta.get("label") or "Не присвоено"],
           ["Исходный файл",data.get("sourceFile") or "Не указан"],
           ["Ссылка на источник",data.get("sourceReference") or "Не указана"],
           ["Условия использования источника",data.get("sourceLicense") or "Не указаны"],
           ["Цифровая модель SHA-256",hashlib.sha256(glb).hexdigest() if glb else "Не включена"],
           ["Состав",f"{len(parts)} позиций; {len(steps)} операций"],
           ["Запись об утверждении в системе",f"{meta['approvedBy']} / {meta['createdAt']}" if not draft else "Отсутствует (черновая выдача)"]],
          [.35,.65],header=False)
    note("Запись об утверждении в приложении не является электронной подписью или результатом нормоконтроля. "
         "Обозначение присвоено Stark Studio. Перед использованием предприятие устанавливает собственный порядок выпуска и контроля.")
    if draft:
        add("Не применять для выполнения производственных работ. Требуется проверка технологом и выпуск утверждённого документа.",h2)
    add("Содержание",h1)
    for text in ["1. Назначение и обязательные исходные данные","2. Ведомость состава",
                 "3. Маршрут сборки (номера операций)","4. Операционная инструкция (по номерам маршрута)",
                 "5. Контроль выпуска и нормативные ориентиры"]:
        add(text)

    story.append(PageBreak())
    add("1. Назначение и обязательные исходные данные",h1)
    add("Документ описывает предложенную последовательность установки деталей в сборочную единицу по цифровой модели. "
        "Операции соответствуют снимку данных Stark Studio; изображения иллюстрируют геометрию и не задают размеры.")
    add("1.1. Перед началом работ",h2)
    add("Технологу необходимо сверить обозначения, комплектность, фактическое состояние деталей и применимую конструкторскую документацию. "
        "Использовать предусмотренные предприятием средства защиты, приспособления, способы перемещения и инструкции безопасного выполнения работ.")
    table([["Исходные сведения","Статус / действие"],
           ["Материалы, марки, покрытия, посадки и допуски","Не определены из CAD; сверить с конструкторскими документами."],
           ["Момент затяжки, схема крепления, инструмент","Использовать только установленные значения. Отсутствующие значения подлежат уточнению."],
           ["Грузоподъёмность, оснастка и безопасная рабочая зона","Должны быть определены технологом и ответственным за безопасность."],
           ["Методы контроля и критерии приёмки","Проверки, указанные в операциях, не заменяют установленные критерии приёмки."]],[.39,.61])
    if parts:
        add("1.2. Общий вид сборочной единицы",h2)
        diagram([mono(pid,set()) for pid in parts],"Рис. 1. Общий вид в собранном положении. Аксонометрическая проекция; не в масштабе.")
        hidden=_overview_hidden_parts(data,parts)
        if hidden and scene is not None:
            add("1.3. Внутренний вид сборочной единицы",h2)
            labels="; ".join(f"{pid} — {desc(pid)}" for pid in hidden)
            diagram([mono(pid,set()) for pid in parts if pid not in hidden],
                    f"Рис. 2. Скрыты только на эскизе: {labels}. Остальные детали показаны в исходном положении; не в масштабе. Эскиз не изменяет порядок сборки.")

    story.append(PageBreak())
    add("2. Ведомость состава",h1)
    note("Позиции соответствуют экземплярам в цифровой модели. Количество приведено по полю qty; "
         "не является утверждённой спецификацией ЕСКД. Обозначения материалов и закупочные номера не присваиваются автоматически.")
    part_op={}
    for i,s in enumerate(steps,1):
        for pid in active(s):
            part_op.setdefault(pid,[]).append(opnum(i))
    rows=[["Поз.","Наименование","Кол.","Операция","Признак"]]
    for pid,x in parts.items():
        rows.append([pid,desc(pid),qty(pid),", ".join(part_op.get(pid,[])) or "Не задана",
                     "Крепёж" if "fastener" in x.get("tags",[]) else "Деталь"])
    table(rows,[.13,.48,.09,.15,.15])

    story.append(PageBreak())
    add("3. Маршрут сборки",h1)
    note("Номер операции присвоен в порядке следования. Полное содержание и контроль приведены в разделе 4.")
    rows=[["Опер.","Наименование операции","Детали / крепёж","Проверка технологом"]]
    for i,s in enumerate(steps,1):
        operation=s.get("title") or s.get("id") or "Операция"
        review=s.get("reviewResolution")
        rows.append([opnum(i),operation,f"{len(s.get('parts',[]))} / {len(fastening(s))}",
                     ("Есть решение" if review else "Требуется") if s.get("review") else ("Есть запись" if review else "Не отмечена")])
    table(rows,[.12,.51,.18,.19])
    story.append(PageBreak())
    add("4. Операционная инструкция",h1)
    note("Выделение на эскизе: светлые детали операции; тёмные детали — крепёж. Изображения показывают установленное положение, а не рассчитанную безопасную траекторию.")
    installed=[]
    centers={}
    sizes={}
    if scene is not None:
        for pid in parts:
            if pid in scene.graph.nodes_geometry:
                tf,g=scene.graph[pid]
                mesh=scene.geometry[g]
                centers[pid]=mesh.bounds.mean(axis=0) @ tf[:3,:3].T + tf[:3,3]
                sizes[pid]=len(mesh.faces)
    for i,s in enumerate(steps,1):
        no=opnum(i)
        start=len(story)
        add(f"{no}. {s.get('title') or s.get('id') or 'Операция'}",h2)
        add(f"Содержание перехода: {hint(s)}")
        ids=active(s)
        fast=set(fastening(s))
        # Chunk a large group into distinct, explicitly numbered detail sketches; all instances are
        # shown once, and each figure references the exact positions printed in the operation.
        groups=[ids[j:j+12] for j in range(0,len(ids),12)]
        for j,group in enumerate(groups,1):
            fig=f"Эскиз {no}.{j}. Позиции: {', '.join(group)}. Установленное положение. Не в масштабе."
            context=[]
            if group and all(pid in centers for pid in group) and sum(sizes[pid] for pid in group)<=40_000:
                center=np.mean([centers[pid] for pid in group],axis=0)
                nearby=sorted((pid for pid in installed if pid in centers),
                              key=lambda pid: np.linalg.norm(centers[pid]-center))[:6]
                if nearby and sum(sizes[pid] for pid in nearby+group)<=55_000:
                    context=[(pid,_CONTEXT) for pid in nearby]+[mono(pid,fast) for pid in group]
            diagram([mono(pid,fast) for pid in group],fig,context)
        rows=[["Опер.","Поз.","Комплектующие и крепёж","Кол."]]
        for pid in s.get("parts",[]): rows.append([no,pid,desc(pid),qty(pid)])
        for f in s.get("fasteners",[]):
            torque=f.get("torqueNm")
            for pid in f.get("partIds",[]):
                rows.append([no,pid,f"{desc(pid)}. Момент: {torque} Н·м" if torque is not None else f"{desc(pid)}. Момент: не задан.",qty(pid)])
        table(rows,[.12,.14,.62,.12])
        rows=[["Опер.","Параметр","Указание / состояние"],
              [no,"Инструмент",s.get("tool") or "Не задан; уточнить по технологической документации."]]
        for check in s.get("checks") or ["Специальные условия не заданы. Сверить по конструкторской документации."]:
            rows.append([no,"Контроль",check])
        if any("fastener" in parts.get(pid,{}).get("tags",[]) for pid in s.get("parts",[])):
            rows.append([no,"Крепёж","Момент затяжки для отдельной операции не задан; уточнить применимость и значение."])
        if s.get("hintStale"):
            rows.append([no,"Указание","Устарело; требуется пересмотр."])
        if s.get("review"):
            rows.append([no,"Замечание планировщика",s["review"]])
        res=s.get("reviewResolution") or {}
        if res:
            rows.append([no,"Запись проверки",f"{res.get('reviewer','')}: {res.get('reason','')}"])
        elif s.get("review"):
            rows.append([no,"Решение","Не внесено."])
        table(rows,[.12,.24,.64])
        installed.extend(ids)
        if len(ids)<=12 and sum(len(str(v)) for row in rows for v in row)<1800:
            story[start:]=[KeepTogether(story[start:]) ]
    story.append(PageBreak())
    add("5. Контроль выпуска и нормативные ориентиры",h1)
    required=sum(bool(s.get("review") and not s.get("reviewResolution")) for s in steps)
    stale=sum(bool(s.get("hintStale")) for s in steps)
    missing=sum(hint(s)=="НЕ ЗАДАНО" for s in steps)
    table([["Параметр","Значение"],
           ["Операции с замечаниями без записи решения",str(required)],
           ["Операции с устаревшими указаниями",str(stale)],
           ["Операции без указаний",str(missing)],
           ["Нормоконтроль и проверка подлинников", "Не выполнены средствами генератора PDF"],
           ["Статус выпуска",status]],[.56,.44])
    add("5.1. Нормативные ориентиры оформления",h2)
    for t in [
        "ГОСТ 3.1103-2011 — основные надписи технологической документации.",
        "ГОСТ 3.1105-2011 — формы документов общего назначения, включая технологические инструкции и карты эскизов.",
        "ГОСТ 3.1118-82 — организационные принципы маршрутных карт.",
        "Источник сведения о статусе: официальный каталог РГП «КазСтандарт», new-shop.ksm.kz (проверка 27.12.2026).",
        "Форма разработана с учётом общих принципов ЕСТД. Не является точным воспроизведением регламентированных форм и не свидетельствует о подтверждённом соответствии ГОСТ."
    ]: add(t)
    class NumberedCanvas(Canvas):
        def __init__(self,*args,**kwargs):
            super().__init__(*args,**kwargs)
            self._saved_pages=[]
        def showPage(self):
            self._saved_pages.append(dict(self.__dict__))
            self._startPage()
        def save(self):
            total=len(self._saved_pages)
            for state in self._saved_pages:
                self.__dict__.update(state)
                self.setFont(_FONT,8)
                self.drawString(179*mm,12*mm,f"{self.getPageNumber()} / {total}")
                Canvas.showPage(self)
            Canvas.save(self)
    def furniture(c,_):
        w,h=A4
        c.saveState()
        c.setLineWidth(.5)
        c.rect(20*mm,8*mm,180*mm,281*mm,stroke=1,fill=0)
        c.line(20*mm,h-17*mm,200*mm,h-17*mm)
        c.line(20*mm,22*mm,200*mm,22*mm)
        c.line(150*mm,8*mm,150*mm,22*mm)
        c.line(177*mm,8*mm,177*mm,22*mm)
        c.setFont(_FONT,8)
        c.drawString(24*mm,h-13*mm,"ТЕХНОЛОГИЧЕСКАЯ ДОКУМЕНТАЦИЯ")
        c.drawRightString(196*mm,h-13*mm,status)
        c.drawString(24*mm,17*mm,code+"   /   ТИ")
        c.drawString(24*mm,12*mm,"Редакция: "+revision[:40])
        c.drawString(152*mm,17*mm,"Формат A4")
        c.drawString(152*mm,12*mm,"STARK")
        c.drawString(179*mm,17*mm,"Лист")
        c.restoreState()
    doc.build(story,onFirstPage=furniture,onLaterPages=furniture,canvasmaker=NumberedCanvas)
    return buf.getvalue()
