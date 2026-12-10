# -*- coding: utf-8 -*-
__title__ = "Проёмы"
__doc__ = "Находит разрывы в стенах, по DWG определяет окно/дверь, закрывает разрыв и ставит проём BI"
import math
from collections import defaultdict, Counter
from System.Collections.Generic import List
from pyrevit import revit, DB, forms
from Autodesk.Revit.UI.Selection import ObjectType
from Autodesk.Revit.DB.Structure import StructuralType
import mustcfg
from mustlib import (MM, TAG, TAG_FILLER, norm, tname, layer_of, is_our_wall, is_filler,
                     hosted, set_comment, pick_base_type, QuietTransaction)

doc, uidoc = revit.doc, revit.uidoc
MIN_GAP, MAX_GAP = 500, 3500  # какие разрывы считать проёмами, мм

WIN_FAMILY = u"(Окна)Проем"
DOOR_FAMILY = u"(двери)проем"
# таблицы проекта — из настроек модели (по умолчанию: mustcfg.DEFAULTS)
WINDOWS = [(int(r["w"]), int(r["h"]), r["mark"], r.get("sill"))
           for r in mustcfg.get(doc, "openings_windows")]
DOOR_W = [int(x) for x in mustcfg.get(doc, "openings_door_widths")]
DOOR_H = int(mustcfg.get(doc, "openings_door_h"))
DOOR_H_THICK = int(mustcfg.get(doc, "openings_door_h_thick"))

def kind_of_layer(name):
    n = norm(name)
    if u"витраж" in n:
        return "curtain"
    if u"окн" in n:
        return "window"
    if u"двер" in n:
        return "door"
    return None

def at(o, d, t):
    return (o[0] + d[0] * t, o[1] + d[1] * t)

# ---------- уровень и DWG
level = doc.ActiveView.GenLevel
if level is None:
    forms.alert("Открой план этажа с подложкой", exitscript=True)
ref = uidoc.Selection.PickObject(ObjectType.Element, "Выбери связанный DWG")
inst = doc.GetElement(ref)
if not isinstance(inst, DB.ImportInstance):
    forms.alert("Это не DWG", exitscript=True)
SILL = mustcfg.ask_num(doc, "openings_sill", u"Высота подоконника окон, мм\n"
                       u"(свой подоконник марки можно задать в «Настройках»):", 900, u"Проёмы")

# ---------- точки окон/дверей/витражей из DWG
pts = defaultdict(list)

def walk(geo):
    for obj in geo:
        if isinstance(obj, DB.GeometryInstance):
            walk(obj.GetInstanceGeometry())
            continue
        k = kind_of_layer(layer_of(doc, obj))
        if k is None:
            continue
        if isinstance(obj, DB.PolyLine):
            for p in obj.GetCoordinates():
                pts[k].append((p.X, p.Y))
        elif isinstance(obj, DB.Arc):
            pts[k].append((obj.Center.X, obj.Center.Y))
            if obj.IsBound:                      # у окружности концов нет
                for i in (0, 1):
                    p = obj.GetEndPoint(i); pts[k].append((p.X, p.Y))
        elif isinstance(obj, DB.Line):
            for i in (0, 1):
                p = obj.GetEndPoint(i); pts[k].append((p.X, p.Y))

walk(inst.get_Geometry(DB.Options()))

# ---------- прошлый запуск: удаляем только вставки с пометкой MustTools:вставка
# (вставки старой версии из main пометки не имеют — их не трогаем, как и main:
#  они просто закрывают свой разрыв, проём в них остаётся)
level_walls = [w for w in DB.FilteredElementCollector(doc).OfClass(DB.Wall)
               if w.LevelId == level.Id and is_our_wall(w)]
old_fillers = [w for w in level_walls if is_filler(w)]
old_ops = sum(len(hosted(w)) for w in old_fillers)

# ---------- стены этажа -> группы «одна линия, один тип»
walls = [w for w in level_walls if not is_filler(w)]

groups = []
for w in walls:
    c = w.Location.Curve
    a, b = c.GetEndPoint(0), c.GetEndPoint(1)
    dx, dy = b.X - a.X, b.Y - a.Y
    L = math.hypot(dx, dy)
    if L < 1e-6:
        continue
    d = (dx / L, dy / L)
    g = None
    for gr in groups:
        gd, go = gr["d"], gr["o"]
        if gr["type"] != tname(w.WallType) or abs(gd[0] * d[1] - gd[1] * d[0]) > 0.01:
            continue
        if abs(gd[0] * (a.Y - go[1]) - gd[1] * (a.X - go[0])) > 20 * MM:
            continue
        g = gr
        break
    if g is None:
        g = {"o": (a.X, a.Y), "d": d, "type": tname(w.WallType), "items": []}
        groups.append(g)
    gd, go = g["d"], g["o"]
    t1 = gd[0] * (a.X - go[0]) + gd[1] * (a.Y - go[1])
    t2 = gd[0] * (b.X - go[0]) + gd[1] * (b.Y - go[1])
    g["items"].append([min(t1, t2), max(t1, t2), w])

def classify(g, ta, tb, half):
    cnt = Counter()
    go, gd = g["o"], g["d"]
    band = half + 300 * MM
    for k, lst in pts.items():
        for (x, y) in lst:
            vx, vy = x - go[0], y - go[1]
            t = gd[0] * vx + gd[1] * vy
            if ta - 30 * MM <= t <= tb + 30 * MM and abs(gd[0] * vy - gd[1] * vx) <= band:
                cnt[k] += 1
    return cnt.most_common(1)[0][0] if cnt else None

# ---------- семейства проёмов шаблона
fam_syms = defaultdict(dict)
for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
    try:
        fam_syms[s.Family.Name][tname(s)] = s
    except Exception:
        pass
for fam in (WIN_FAMILY, DOOR_FAMILY):
    if not fam_syms.get(fam):
        forms.alert(u"В проекте нет семейства «{}»".format(fam), exitscript=True)

def set_param(el, bips, names, value):
    for bn in bips:
        bip = getattr(DB.BuiltInParameter, bn, None)
        p = el.get_Parameter(bip) if bip is not None else None
        if p and not p.IsReadOnly:
            p.Set(value); return True
    for nm in names:
        p = el.LookupParameter(nm)
        if p and not p.IsReadOnly:
            p.Set(value); return True
    return False

_BASE = {WIN_FAMILY: ("openings_base_window", u"Базовый тип окна-проёма для копирования"),
         DOOR_FAMILY: ("openings_base_door", u"Базовый тип двери-проёма для копирования")}
base_sym = {}

def base_of(family):
    """спрашиваем, только когда нужно создать новый тип"""
    if family not in base_sym:
        key, title = _BASE[family]
        base_sym[family] = pick_base_type(doc, key, list(fam_syms[family].values()), title)
    return base_sym[family]

warned = set()
def get_symbol(family, w, h):
    syms = fam_syms[family]
    name = u"(проем){}x{}h".format(w, h)
    if name in syms:
        return syms[name]
    ns = base_of(family).Duplicate(name)
    okw = set_param(ns, ("FAMILY_WIDTH_PARAM", "WINDOW_WIDTH", "DOOR_WIDTH"),
                    (u"Ширина", u"Width", u"ADSK_Размер_Ширина"), w * MM)
    okh = set_param(ns, ("FAMILY_HEIGHT_PARAM", "WINDOW_HEIGHT", "DOOR_HEIGHT"),
                    (u"Высота", u"Height", u"ADSK_Размер_Высота"), h * MM)
    if not (okw and okh) and family not in warned:
        warned.add(family)
        print(u"ВНИМАНИЕ: не нашёл параметры ширины/высоты в «{}» — размеры не выставлены".format(family))
    syms[name] = ns
    return ns

z = level.Elevation
stat = Counter()
with QuietTransaction(doc, u"Проёмы"):

    # 0) убрать результат прошлого запуска (только наши вставки и проёмы)
    if old_fillers:
        doc.Delete(List[DB.ElementId]([w.Id for w in old_fillers]))   # проёмы удалятся вместе с ними
        doc.Regenerate()
    print(u"Удалено с прошлого запуска: вставок {}, проёмов в них {}".format(len(old_fillers), old_ops))

    # 1) в каждый разрыв — отдельная стена-вставка, существующие стены не трогаем
    openings = []
    for g in groups:
        items = sorted(g["items"], key=lambda it: it[0])
        for cur, nxt in zip(items, items[1:]):
            gap = (nxt[0] - cur[1]) / MM
            if not (MIN_GAP <= gap <= MAX_GAP):
                continue
            k = classify(g, cur[1], nxt[0], cur[2].Width / 2)
            if k == "curtain":
                stat[u"витражных проёмов пропущено"] += 1
                continue
            if k not in ("window", "door"):
                continue
            p0, p1 = at(g["o"], g["d"], cur[1]), at(g["o"], g["d"], nxt[0])
            src = cur[2]
            filler = DB.Wall.Create(doc, DB.Line.CreateBound(DB.XYZ(p0[0], p0[1], z), DB.XYZ(p1[0], p1[1], z)),
                                    src.WallType.Id, level.Id, 3000 * MM, 0.0, False, False)
            set_comment(filler, TAG_FILLER)
            for bip in (DB.BuiltInParameter.WALL_HEIGHT_TYPE, DB.BuiltInParameter.WALL_TOP_OFFSET,
                        DB.BuiltInParameter.WALL_BASE_OFFSET):
                ps, pf = src.get_Parameter(bip), filler.get_Parameter(bip)
                if ps and pf and not pf.IsReadOnly:
                    if ps.StorageType == DB.StorageType.ElementId:
                        pf.Set(ps.AsElementId())
                    else:
                        pf.Set(ps.AsDouble())
            if src.get_Parameter(DB.BuiltInParameter.WALL_HEIGHT_TYPE).AsElementId() == DB.ElementId.InvalidElementId:
                # верх без привязки к уровню — копируем высоту
                filler.get_Parameter(DB.BuiltInParameter.WALL_USER_HEIGHT_PARAM).Set(
                    src.get_Parameter(DB.BuiltInParameter.WALL_USER_HEIGHT_PARAM).AsDouble())
            openings.append((filler, (cur[1] + nxt[0]) / 2, gap, k, g))
    doc.Regenerate()

    # 2) поставить проёмы
    for wall, tc, gap, k, g in openings:
        mark, sill = u"", None
        if k == "window":
            w0, h0, mark, sill = min(WINDOWS, key=lambda x: abs(x[0] - gap))
            if abs(w0 - gap) > 120:
                w0, h0, mark, sill = int(round(gap / 10.0)) * 10, 1750, u"", None
            sym = get_symbol(WIN_FAMILY, w0, h0)
        else:
            w0 = min(DOOR_W, key=lambda x: abs(x - gap))
            if abs(w0 - gap) > 120:
                w0 = int(round(gap / 10.0)) * 10
            h0 = DOOR_H_THICK if wall.Width >= 370 * MM else DOOR_H
            sym = get_symbol(DOOR_FAMILY, w0, h0)
        if not sym.IsActive:
            sym.Activate(); doc.Regenerate()
        p = at(g["o"], g["d"], tc)
        try:
            fi = doc.Create.NewFamilyInstance(DB.XYZ(p[0], p[1], z), sym, wall, level, StructuralType.NonStructural)
            if k == "window":
                set_param(fi, ("INSTANCE_SILL_HEIGHT_PARAM",), (), (sill if sill is not None else SILL) * MM)
            set_param(fi, ("ALL_MODEL_INSTANCE_COMMENTS",), (), TAG)
            if mark:
                set_param(fi, ("ALL_MODEL_MARK",), (), mark)
            stat[u"окон" if k == "window" else u"дверей"] += 1
        except Exception as ex:
            stat[u"ошибок"] += 1
            print(u"ошибка: {}".format(ex))

for k, n in sorted(stat.items()):
    print(u"{}: {}".format(k, n))