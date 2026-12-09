# -*- coding: utf-8 -*-
__title__ = "Перекрытие"
from System.Collections.Generic import List
from pyrevit import revit, DB, forms

doc = revit.doc
MM = 1 / 304.8
SLAB = 200   # толщина плиты, мм

level = doc.ActiveView.GenLevel
if level is None:
    forms.alert("Открой план этажа", exitscript=True)

def tname(t):
    p = t.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
    return p.AsString() if p else u""

# ---------- углы всех наших стен на этом уровне
pts = []
for w in DB.FilteredElementCollector(doc).OfClass(DB.Wall):
    if w.LevelId != level.Id or u"_t=" not in tname(w.WallType):
        continue
    c = w.Location.Curve
    a, b = c.GetEndPoint(0), c.GetEndPoint(1)
    d = (b - a).Normalize()
    n = DB.XYZ(-d.Y, d.X, 0) * (w.Width / 2)
    for p in (a + n, a - n, b + n, b - n):
        pts.append((round(p.X, 6), round(p.Y, 6)))

if len(pts) < 3:
    forms.alert("На этом этаже нет стен. Сначала запусти «Стены из DWG».", exitscript=True)

# ---------- ортогональный контур (только горизонтали и вертикали)
STEP = 30 * MM   # ступеньки меньше 3 см не считаем

def cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

def chain(points, key, better):
    out = []
    for p in sorted(points, key=key):
        if not out or better(p[1], out[-1][1]):
            out.append(p)
    return out

def stairs(c):
    res = [c[0]]
    for i in range(1, len(c)):
        res.append((c[i][0], c[i - 1][1]))   # угол ступеньки
        res.append(c[i])
    return res

def simplify(poly):
    pts = list(poly)
    changed = True
    while changed and len(pts) > 3:
        changed = False
        n = len(pts)
        for i in range(n):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
            if abs(a[0] - b[0]) + abs(a[1] - b[1]) < 5 * MM or abs(cross(a, b, c)) < 1e-6:
                del pts[i]
                changed = True
                break
    return pts

up = lambda y, best: y > best + STEP
down = lambda y, best: y < best - STEP
TL = chain(pts, lambda p: (p[0], -p[1]), up)     # левый верх
TR = chain(pts, lambda p: (-p[0], -p[1]), up)    # правый верх
BR = chain(pts, lambda p: (-p[0], p[1]), down)   # правый низ
BL = chain(pts, lambda p: (p[0], p[1]), down)    # левый низ

clean = simplify(stairs(TL) + stairs(TR)[::-1] + stairs(BR) + stairs(BL)[::-1])

z = level.Elevation
loop = DB.CurveLoop()
for i in range(len(clean)):
    p, q = clean[i], clean[(i + 1) % len(clean)]
    loop.Append(DB.Line.CreateBound(DB.XYZ(p[0], p[1], z), DB.XYZ(q[0], q[1], z)))

# ---------- тип плиты
ftypes = [f for f in DB.FilteredElementCollector(doc).OfClass(DB.FloorType) if not f.IsFoundationSlab]
name = u"пл_жб_t={}".format(SLAB)
ftype = next((f for f in ftypes if tname(f) == name), None)

with revit.Transaction(u"Перекрытие"):
    # удалить плиту прошлого запуска на этом уровне
    old = List[DB.ElementId]()
    for f in DB.FilteredElementCollector(doc).OfClass(DB.Floor):
        if f.LevelId == level.Id and tname(f.FloorType).startswith(u"пл_"):
            old.Add(f.Id)
    if old.Count:
        doc.Delete(old)

    if ftype is None:
        ftype = ftypes[0].Duplicate(name)
        cs = DB.CompoundStructure.CreateSingleLayerCompoundStructure(
            DB.MaterialFunctionAssignment.Structure, SLAB * MM, DB.ElementId.InvalidElementId)
        cs.EndCap = DB.EndCapCondition.NoEndCap
        ftype.SetCompoundStructure(cs)

    loops = List[DB.CurveLoop]()
    loops.Add(loop)
    DB.Floor.Create(doc, loops, ftype.Id, level.Id)

print(u"Плита {} создана, углов контура: {}".format(name, len(clean)))