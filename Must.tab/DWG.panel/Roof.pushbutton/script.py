# -*- coding: utf-8 -*-
__title__ = u"Кровля"
from pyrevit import revit, DB, forms
import mustcfg
from mustlib import (MM, tname, floor_no, is_our_wall, is_our_floor, collinear_cuts,
                     subtract_intervals, PARAPET_PREFIX, QuietTransaction)

doc = revit.doc
MIN_PARAPET = 300 * MM     # куски парапета короче не ставим

def fec(cls):
    return DB.FilteredElementCollector(doc).OfClass(cls)

def find_type(cls, name):
    return next((t for t in fec(cls) if tname(t) == name), None)

def floor_type(base):
    name = u"пл_жб_t={}".format(SLAB_T)
    t = find_type(DB.FloorType, name)
    if t: return t
    t = base.Duplicate(name)
    cs = t.GetCompoundStructure()
    cs.SetLayerWidth(0, SLAB_T * MM)
    t.SetCompoundStructure(cs)
    return t

def parapet_type():
    name = u"пп_парапет_t={}".format(PARAPET_T)
    t = find_type(DB.WallType, name)
    if t: return t
    base = next((w for w in fec(DB.WallType) if tname(w).startswith(u"нс_")), None)
    if base is None:
        forms.alert(u"Нет типа стены нс_", exitscript=True)
    t = base.Duplicate(name)
    cs = t.GetCompoundStructure()
    cs.SetLayerWidth(0, PARAPET_T * MM)
    t.SetCompoundStructure(cs)
    return t

def inner_loop(curves, d):
    loop = DB.CurveLoop()
    for c in curves:
        loop.Append(c)
    best = None
    for s in (d, -d):
        try:
            l = DB.CurveLoop.CreateViaOffset(loop, s, DB.XYZ.BasisZ)
        except Exception:
            continue
        if best is None or l.GetExactLength() < best.GetExactLength():
            best = l
    return best

# --- ввод (значения запоминаются для этого проекта) ---
T = u"Кровля"
under_no = int(mustcfg.ask_num(doc, "roof_under", u"Последний этаж под кровлей:", 12, T))
slab_el  = mustcfg.ask_num(doc, "roof_slab_el", u"Отметка верха плиты покрытия, мм:", 39600, T, meters_ok=True)
SLAB_T   = mustcfg.ask_num(doc, "roof_slab_t", u"Толщина плиты покрытия, мм:", 220, T)
top_el   = mustcfg.ask_num(doc, "roof_parapet_el", u"Отметка верха парапета, мм:", 42700, T, meters_ok=True)
PARAPET_T = mustcfg.ask_num(doc, "roof_parapet_t", u"Толщина парапета, мм:", 250, T)
SLAB_T, PARAPET_T = int(SLAB_T), int(PARAPET_T)

levels = list(fec(DB.Level))
under = next((l for l in levels if floor_no(l) == under_no and u"Кровля" not in l.Name), None)
roof = next((l for l in levels if u"Кровля" in l.Name), None)
if under is None or roof is None:
    forms.alert(u"Не нашёл уровень {} этажа или уровень «Кровля»".format(under_no), exitscript=True)

src = [f for f in fec(DB.Floor) if f.LevelId == under.Id and is_our_floor(f)]
if not src:
    forms.alert(u"На {} этаже нет плиты пл_".format(under_no), exitscript=True)
src = max(src, key=lambda f: f.get_Parameter(DB.BuiltInParameter.HOST_AREA_COMPUTED).AsDouble())

with QuietTransaction(doc, u"MustTools: кровля"):

    # 1. уровень
    roof.Elevation = slab_el * MM
    doc.Regenerate()

    # 2. удалить старую кровлю
    old = [f.Id for f in fec(DB.Floor) if f.LevelId == roof.Id and is_our_floor(f)]
    old += [w.Id for w in fec(DB.Wall) if w.LevelId == roof.Id and tname(w.WallType).startswith(PARAPET_PREFIX)]
    for i in old:
        doc.Delete(i)

    # 3. стены последнего этажа — до низа плиты покрытия
    walls_up = 0
    for w in fec(DB.Wall):
        if w.LevelId == under.Id and is_our_wall(w):
            w.get_Parameter(DB.BuiltInParameter.WALL_HEIGHT_TYPE).Set(roof.Id)
            w.get_Parameter(DB.BuiltInParameter.WALL_TOP_OFFSET).Set(-SLAB_T * MM)
            walls_up += 1

    # 4. плита покрытия
    dz = roof.Elevation - under.Elevation
    new_id = DB.ElementTransformUtils.CopyElement(doc, src.Id, DB.XYZ(0, 0, dz))[0]
    slab = doc.GetElement(new_id)
    slab.ChangeTypeId(floor_type(src.FloorType).Id)
    slab.get_Parameter(DB.BuiltInParameter.LEVEL_PARAM).Set(roof.Id)
    slab.get_Parameter(DB.BuiltInParameter.FLOOR_HEIGHTABOVELEVEL_PARAM).Set(0.0)
    doc.Regenerate()

    # 5. парапет
    h = (top_el - slab_el) * MM
    pt = parapet_type()
    profile = doc.GetElement(slab.SketchId).Profile
    loops = [[c for c in arr] for arr in profile]
    outer = max(loops, key=lambda cs: sum(c.Length for c in cs))
    loop = inner_loop(outer, PARAPET_T * MM / 2)

    # надстройка (выход на кровлю, машинное отделение): стены на уровне кровли и выше.
    # Там, где она стоит на краю плиты, парапет не нужен.
    sup, sup_half = [], 0.0
    for w in fec(DB.Wall):
        if tname(w.WallType).startswith(PARAPET_PREFIX) or not isinstance(w.Location, DB.LocationCurve):
            continue
        lvl = doc.GetElement(w.LevelId)
        if lvl is None or lvl.Elevation < roof.Elevation - MM:
            continue
        c = w.Location.Curve
        a_, b_ = c.GetEndPoint(0), c.GetEndPoint(1)
        sup.append(((a_.X, a_.Y), (b_.X, b_.Y)))
        sup_half = max(sup_half, w.Width / 2)
    tol = sup_half + PARAPET_T * MM / 2 + 50 * MM

    n = skipped = 0
    if loop is None:
        print(u"Не смог построить контур парапета — поставь руками")
    else:
        for c in loop:
            if not isinstance(c, DB.Line) or not sup:
                DB.Wall.Create(doc, c, pt.Id, roof.Id, h, 0.0, False, False)
                n += 1
                continue
            p0, p1 = c.GetEndPoint(0), c.GetEndPoint(1)
            s2, e2 = (p0.X, p0.Y), (p1.X, p1.Y)
            parts = subtract_intervals(0.0, c.Length, collinear_cuts(s2, e2, sup, tol), MIN_PARAPET)
            if len(parts) != 1 or parts[0][1] - parts[0][0] < c.Length - MM:
                skipped += 1
            d = c.Direction
            for t0, t1 in parts:
                DB.Wall.Create(doc, DB.Line.CreateBound(p0 + d * t0, p0 + d * t1), pt.Id, roof.Id, h, 0.0, False, False)
                n += 1

print(u"Уровень «{}»: +{:.0f}".format(roof.Name, slab_el))
print(u"Стен {} этажа подтянуто до низа плиты покрытия: {}".format(under_no, walls_up))
print(u"Плита покрытия {} мм: готово".format(SLAB_T))
print(u"Парапет: {} сегментов, высота {:.0f} мм над плитой".format(n, top_el - slab_el))
if skipped:
    print(u"Парапет не ставился там, где край занят надстройкой: сторон {}".format(skipped))