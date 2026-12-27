"""Импорт STEP через OpenCascade (XCAF): дерево сборки, имена, цвета, матрицы, сетки."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from OCP.BRep import BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.IFSelect import IFSelect_RetDone
from OCP.Quantity import Quantity_Color
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label, TDF_Tool
from OCP.TCollection import TCollection_AsciiString
try:  # cadquery-ocp 7.8.x and older
    from OCP.TDF import TDF_LabelSequence
except ImportError:  # newer generic collection bindings
    from OCP.collections import Sequence_TDF_Label as TDF_LabelSequence
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import (XCAFDoc_ColorGen, XCAFDoc_ColorSurf, XCAFDoc_DocumentTool)


# Fail rather than silently truncate an assembly or publish incomplete instructions.
@dataclass(frozen=True)
class ImportLimits:
    file_bytes: int = 128 * 1024 * 1024
    parts: int = 4096
    unique_triangles: int = 3_000_000
    instance_triangles: int = 6_000_000
    labels: int = 32768
    depth: int = 64


@dataclass
class ShapeDef:
    """Уникальная геометрия (одна на все экземпляры, например все болты M6)."""
    key: str
    name: str
    vertices: np.ndarray  # (n,3) мм, локальные координаты
    faces: np.ndarray     # (m,3) int
    color: tuple[float, float, float, float]


@dataclass
class PartInstance:
    """Экземпляр детали в сборке."""
    id: str
    name: str
    shape_key: str
    transform: np.ndarray  # 4x4, мм, координаты CAD
    color: tuple[float, float, float, float]
    path: list[str] = field(default_factory=list)  # подсборки сверху вниз
    # id экземпляров компонентов сверху вниз (последний = сама деталь): различает две копии
    # одной подсборки, у которых одинаковые имена в path
    units: list[str] = field(default_factory=list)


@dataclass
class CadAssembly:
    name: str
    shapes: dict[str, ShapeDef]
    parts: list[PartInstance]
    diagnostics: dict = field(default_factory=dict)


def _label_name(label: TDF_Label) -> str:
    attr = TDataStd_Name()
    if not label.FindAttribute(TDataStd_Name.GetID_s(), attr):
        return ""
    name = attr.Get().ToExtString()
    if name.startswith("=>"):  # автоимя компонента вида "=>[0:1:1:2]"
        return ""
    if re.fullmatch(r"NAUO\d+", name.strip()):
        # SolidWorks и др. называют экземпляры служебно (NAUO1, NAUO2…), а настоящее имя
        # хранят в PRODUCT: берём имя детали, на которую ссылается экземпляр
        return ""
    return fix_encoding(name)


def fix_encoding(name: str) -> str:
    """STEP часто хранит UTF-8 байты, которые читаются как Latin-1 (кириллица превращается в 'Ð...')."""
    try:
        fixed = name.encode("latin-1").decode("utf-8")
        return fixed
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    return _fix_cp866(name)


def _fix_cp866(name: str) -> str:
    """Русские имена в DOS-кодировке (cp866, бывает в SolidWorks): байты прочитаны как UTF-8 там, где
    это получилось, и как Latin-1 в остальных местах ('¡¥§' вместо 'без'). Собираем байты обратно.
    Меняем имя, только если в нём нет кириллицы, а после перекодировки получилось ≥3 русских букв и
    никаких странных символов, чтобы не испортить нормальные имена вроде 'M6×20'."""
    if re.search(r"[А-Яа-яЁё]", name) or sum(1 for c in name if ord(c) >= 0x80) < 3:
        return name
    raw = b"".join(bytes([ord(c)]) if ord(c) < 256 else c.encode("utf-8") for c in name)
    try:
        cand = raw.decode("cp866")
    except UnicodeDecodeError:
        return name
    if len(re.findall(r"[А-Яа-яЁё]", cand)) >= 3 and re.fullmatch(r"[\x20-\x7eА-Яа-яЁё№]*", cand):
        return cand
    return name


def _label_color(ct, label: TDF_Label):
    c = Quantity_Color()
    for kind in (XCAFDoc_ColorSurf, XCAFDoc_ColorGen):
        if ct.GetColor_s(label, kind, c):
            return (c.Red(), c.Green(), c.Blue(), 1.0)
    return None


def _trsf_to_np(loc: TopLoc_Location) -> np.ndarray:
    t = loc.Transformation()
    m = np.eye(4)
    for r in range(3):
        for c in range(4):
            m[r, c] = t.Value(r + 1, c + 1)
    return m


def _bbox_diag(shape) -> float:
    b = Bnd_Box()
    BRepBndLib.Add_s(shape, b)
    if b.IsVoid():
        return 1.0
    lo, hi = b.CornerMin(), b.CornerMax()
    return float(lo.Distance(hi))


def tessellate(shape, rel_deflection: float = 0.002, ang_deflection: float = 0.3, *, triangle_limit: int = 3_000_000):
    """Триангуляция формы. Прогиб относительно размера детали."""
    diag = _bbox_diag(shape)
    if not np.isfinite(diag):
        raise ValueError("Неконечные размеры формы в STEP")
    lin = max(0.01, diag * rel_deflection)
    BRepMesh_IncrementalMesh(shape, lin, False, ang_deflection, True)
    verts, faces, offset = [], [], 0
    face_cast = getattr(TopoDS, "Face_s", None) or TopoDS.Face
    remaining = triangle_limit
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = face_cast(exp.Current())
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is None or not tri.NbTriangles():
            raise ValueError("Не удалось построить сетку одной из поверхностей STEP")
        remaining -= tri.NbTriangles()
        if remaining < 0 or tri.NbNodes() > 9_000_000:
            raise ValueError("Превышен лимит или повреждена сетка STEP: упростите модель")
        trsf = loc.Transformation()
        n = tri.NbNodes()
        tris = np.empty((tri.NbTriangles(), 3), dtype=np.int64)
        rev = face.Orientation() == TopAbs_REVERSED
        for i in range(1, tri.NbTriangles() + 1):
            a, b, c = tri.Triangle(i).Get()
            tris[i - 1] = (a, c, b) if rev else (a, b, c)
        if tris.min() < 1 or tris.max() > n:
            raise ValueError("Повреждённая сетка STEP: индексы")
        # OCCT triangulations may retain unused nodes, e.g. after edge healing.
        # Compact referenced nodes only. Their number is inherently <= 3 * tris;
        # this preserves geometry and avoids allocating unused coordinates.
        if n <= 3 * len(tris):
            ids = np.arange(1, n + 1, dtype=np.int64)
            local_faces = tris - 1
        else:
            ids, compact = np.unique(tris.ravel(), return_inverse=True)
            local_faces = compact.reshape(-1, 3)
        pts = np.empty((len(ids), 3))
        for i, node in enumerate(ids):
            point = tri.Node(int(node)).Transformed(trsf)
            pts[i] = (point.X(), point.Y(), point.Z())
        if not np.isfinite(pts).all():
            raise ValueError("Повреждённая сетка STEP: координаты")
        verts.append(pts)
        faces.append(local_faces + offset)
        offset += len(pts)
        exp.Next()
    if not verts:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64)
    return np.vstack(verts), np.vstack(faces)


DEFAULT_COLOR = (0.7, 0.7, 0.7, 1.0)


def read_step(path: str | Path, *, limits: ImportLimits | None = None) -> CadAssembly:
    limits = limits or ImportLimits()
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"Файл STEP не найден: {path.name}")
    size = path.stat().st_size
    if not size or size > limits.file_bytes:
        raise ValueError(f"STEP пуст или превышает лимит {limits.file_bytes} байт")
    app = XCAFApp_Application.GetApplication_s()
    doc = TDocStd_Document(TCollection_ExtendedString("XmlXCAF"))
    app.InitDocument(doc)
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError(f"Не удалось прочитать STEP: {path.name}")
    # Set the transfer target explicitly, including for inch/metre or mixed-unit STEP.
    reader.ChangeReader().SetSystemLengthUnit(1.0)  # mm per model unit
    if not reader.Transfer(doc):
        raise ValueError(f"Ошибка переноса STEP: {path.name}")

    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    ct = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())

    shapes: dict[str, ShapeDef] = {}
    parts: list[PartInstance] = []
    shape_keys: dict[str, str | None] = {}
    unique_tris = instance_tris = visited = skipped = 0
    def entry_of(label):
        e = TCollection_AsciiString()
        TDF_Tool.Entry_s(label, e)
        return e.ToCString()

    def shape_for(ref: TDF_Label):
        nonlocal unique_tris
        entry = entry_of(ref)
        if entry in shape_keys:
            return shape_keys[entry]
        key = f"G{len(shapes) + 1:03d}"
        shape = st.GetShape_s(ref)
        if shape.IsNull():
            raise ValueError("Пустая ссылка на геометрию STEP")
        v, f = tessellate(shape, triangle_limit=limits.unique_triangles - unique_tris)
        if not len(f):
            shape_keys[entry] = None
            return None
        unique_tris += len(f)
        color = _label_color(ct, ref) or DEFAULT_COLOR
        shapes[key] = ShapeDef(key=key, name=_label_name(ref) or key, vertices=v, faces=f, color=color)
        shape_keys[entry] = key
        return key

    def walk(label: TDF_Label, trsf: np.ndarray, path_names: list[str], inst_name: str, inst_color,
             units: list[str], ancestors: tuple[str, ...]):
        nonlocal visited, instance_tris, skipped
        visited += 1
        if visited > limits.labels or len(ancestors) > limits.depth:
            raise ValueError("Слишком большое или глубокое дерево сборки STEP")
        entry = entry_of(label)
        if entry in ancestors:
            raise ValueError("Циклическая ссылка в сборке STEP")
        if not np.isfinite(trsf).all():
            raise ValueError("Неконечная трансформация детали STEP")
        if st.IsAssembly_s(label):
            comps = TDF_LabelSequence()
            st.GetComponents_s(label, comps, False)
            for i in range(1, comps.Length() + 1):
                comp = comps.Value(i)
                loc = _trsf_to_np(st.GetLocation_s(comp))
                ref = TDF_Label()
                if st.GetReferredShape_s(comp, ref):
                    cname = _label_name(comp)
                    ccolor = _label_color(ct, comp) or inst_color
                    walk(ref, trsf @ loc, path_names + [_label_name(label)], cname, ccolor,
                         units + [entry_of(comp)], ancestors + (entry,))
                else:
                    raise ValueError("Неразрешённая ссылка на компонент STEP")
            return
        if not st.IsShape_s(label):
            return
        key = shape_for(label)
        if key is None:
            skipped += 1
            return  # пустой компаунд/кривые без граней: не деталь
        instance_tris += len(shapes[key].faces)
        if len(parts) >= limits.parts or instance_tris > limits.instance_triangles:
            raise ValueError("Превышен лимит экземпляров или треугольников: разделите сборку STEP")
        name = inst_name or _label_name(label) or key
        color = inst_color or shapes[key].color
        parts.append(PartInstance(id=f"P{len(parts) + 1:03d}", name=name, shape_key=key,
                                  transform=trsf, color=color, path=path_names, units=units))

    free = TDF_LabelSequence()
    st.GetFreeShapes(free)
    root_name = path.stem
    for i in range(1, free.Length() + 1):
        lab = free.Value(i)
        if i == 1 and _label_name(lab):
            root_name = _label_name(lab)
        walk(lab, np.eye(4), [], "", None, [], ())

    if not parts:
        raise ValueError("В STEP не найдено деталей")
    warnings = [f"Пропущено объектов без граней: {skipped}"] if skipped else []
    return CadAssembly(name=root_name, shapes=shapes, parts=parts, diagnostics={
        "coordinateUnit": "mm", "roots": free.Length(), "instances": len(parts),
        "uniqueShapes": len(shapes), "uniqueTriangles": unique_tris,
        "instanceTriangles": instance_tris, "skippedNonSolid": skipped, "warnings": warnings,
    })
