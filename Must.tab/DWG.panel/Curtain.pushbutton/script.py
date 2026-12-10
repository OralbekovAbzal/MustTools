# -*- coding: utf-8 -*-
__title__ = u"Витражи"
__doc__ = u"Витражи ВН/ВВ по слою «Витраж» в DWG: марка по ширине, импосты, копирование на этажи"
from System.Collections.Generic import List
from pyrevit import revit, DB, forms
import mustcfg
from mustlib import (MM, TAG, tname, norm, floor_no, parse_floors, seg_dist, iter_geometry,
                     is_tagged, QuietTransaction)

doc = revit.doc
view = revit.active_view
# базовый тип шаблона BI по префиксу марки -> имя нашей копии (без скобки, чтобы не путать с шаблонными)
BASE_TYPES = {u"ВН": u"(витражи)ВН", u"ВВ": u"(витражи)ВВ"}
OUR_TYPE = u"витражи_{}_MustTools"
MIN_LEN, MAX_LEN, MAX_THK, TOL, SNAP = 1000, 4500, 600, 150, 30

# (этажи, марка, ширина, высота, импосты от начала, мм) — из настроек модели
SPEC = [(set(parse_floors(r["floors"])), r["mark"], int(r["w"]), int(r["h"]),
         tuple(int(x) for x in r.get("imposts", [])))
        for r in mustcfg.get(doc, "curtain_spec")]

def is_our_curtain(w):
    return w.WallType.Kind == DB.WallKind.Curtain and is_tagged(w)

# --- уровень и подложка ---
level = view.GenLevel if isinstance(view, DB.ViewPlan) else None
if level is None:
    forms.alert(u"Открой план этажа с подложкой", exitscript=True)
floor = floor_no(level)
if floor is None:
    floor = 0

links = list(DB.FilteredElementCollector(doc, view.Id).OfClass(DB.ImportInstance))
if not links:
    forms.alert(u"На виде нет подложки DWG", exitscript=True)
link = links[0]
if len(links) > 1:
    names = [u"{} ({})".format(tname(doc.GetElement(l.GetTypeId())), l.Id) for l in links]
    pick = forms.SelectFromList.show(names, title=u"Какая подложка?")
    if not pick: forms.alert(u"Отменено", exitscript=True)
    link = links[names.index(pick)]

sill = mustcfg.ask_num(doc, "curtain_sill", u"Низ витражей высотой до 2000 мм от пола, мм:", 900, u"Витражи")

rng = forms.ask_for_string(default=u"", title=u"Витражи",
    prompt=u"Скопировать витражи этого этажа на этажи (например 7-12). Пусто — не копировать:")
try:
    targets = parse_floors(rng)
except ValueError:
    forms.alert(u"Не понял диапазон «{}»".format(rng), exitscript=True)
made = []

# --- отрезки слоя «Витражи» ---
segs = []
opt = DB.Options(); opt.View = view
for g in iter_geometry(link.get_Geometry(opt)):
    st = doc.GetElement(g.GraphicsStyleId)
    if not st or st.GraphicsStyleCategory is None or u"витраж" not in norm(st.GraphicsStyleCategory.Name):
        continue
    if isinstance(g, DB.PolyLine):
        c = [(p.X, p.Y) for p in g.GetCoordinates()]
        segs += zip(c, c[1:])
    elif isinstance(g, DB.Line):
        p0, p1 = g.GetEndPoint(0), g.GetEndPoint(1)
        segs.append(((p0.X, p0.Y), (p1.X, p1.Y)))
if not segs:
    forms.alert(u"Не нашёл слой с «Витраж» в названии", exitscript=True)

# --- склеить соприкасающиеся отрезки в группы ---
parent = list(range(len(segs)))
def find(i):
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i
snap = SNAP * MM
for i in range(len(segs)):
    for j in range(i + 1, len(segs)):
        a, b = segs[i], segs[j]
        if (seg_dist(a[0], b[0], b[1]) < snap or seg_dist(a[1], b[0], b[1]) < snap or
                seg_dist(b[0], a[0], a[1]) < snap or seg_dist(b[1], a[0], a[1]) < snap):
            parent[find(i)] = find(j)
comps = {}
for i, s in enumerate(segs):
    comps.setdefault(find(i), []).append(s)

def match(width):
    cands = [s for s in SPEC if floor in s[0]]
    best = min(cands, key=lambda s: abs(s[2] - width)) if cands else None
    return best if best and abs(best[2] - width) <= TOL else None

def cross_lines(cs, horizontal, lo, length):
    """позиции (мм от начала) коротких поперечных линий в группе — импосты в DWG"""
    out = []
    for a, b in cs:
        along = abs(b[0] - a[0]) if horizontal else abs(b[1] - a[1])
        across = abs(b[1] - a[1]) if horizontal else abs(b[0] - a[0])
        if along < 5 * MM and across > 20 * MM:
            t = ((a[0] + b[0]) / 2 if horizontal else (a[1] + b[1]) / 2) - lo
            t /= MM
            if 50 < t < length - 50:
                out.append(t)
    return out

def orient(grids, length, marks):
    """импосты несимметричного витража: как в спецификации или зеркально — что ближе к DWG"""
    if not grids or not marks:
        return grids
    mirrored = tuple(sorted(length - x for x in grids))
    score = lambda gs: sum(min(abs(x - m) for m in marks) for x in gs)
    return mirrored if score(mirrored) + 20 < score(grids) else grids

_types = {}
def cw_type(mark):
    prefix = u"ВВ" if mark.startswith(u"ВВ") else u"ВН"
    if prefix in _types:
        return _types[prefix]
    wtypes = list(DB.FilteredElementCollector(doc).OfClass(DB.WallType))
    name = OUR_TYPE.format(prefix)
    t = next((x for x in wtypes if tname(x) == name), None)
    if t is None:
        base = next((x for x in wtypes if tname(x) == BASE_TYPES[prefix]), None)
        if base is None and prefix == u"ВВ":
            print(u"ВНИМАНИЕ: нет типа {}, ВВ ставлю типом {}".format(BASE_TYPES[u"ВВ"], BASE_TYPES[u"ВН"]))
            base = next((x for x in wtypes if tname(x) == BASE_TYPES[u"ВН"]), None)
        if base is None:
            forms.alert(u"Нет типа " + BASE_TYPES[u"ВН"], exitscript=True)
        t = base.Duplicate(name)
        t.get_Parameter(DB.BuiltInParameter.SPACING_LAYOUT_VERT).Set(0)
    mull = doc.GetElement(t.get_Parameter(DB.BuiltInParameter.AUTO_MULLION_INTERIOR_VERT).AsElementId())
    _types[prefix] = (t, mull)
    return _types[prefix]

def add_vertical(wall, pt):
    grid = wall.CurtainGrid
    for is_u in (False, True):
        try:
            gl = grid.AddGridLine(is_u, pt, False)
        except Exception:
            continue
        c = gl.FullCurve
        if abs((c.GetEndPoint(1) - c.GetEndPoint(0)).Normalize().Z) > 0.9:
            return gl
        doc.Delete(gl.Id)
    return None

def our_curtains_on(lvl):
    return [w.Id for w in DB.FilteredElementCollector(doc).OfClass(DB.Wall)
            if w.LevelId == lvl.Id and is_our_curtain(w)]

stat = {u"поставлено": 0, u"импостов": 0, u"импостов зеркально": 0}
with QuietTransaction(doc, u"MustTools: витражи"):
    for i in our_curtains_on(level):
        doc.Delete(i)

    z0 = level.Elevation
    for cs in comps.values():
        pts = [p for s in cs for p in s]
        xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
        wx, wy = (max(xs) - min(xs)) / MM, (max(ys) - min(ys)) / MM
        length, thk = max(wx, wy), min(wx, wy)
        if not (MIN_LEN <= length <= MAX_LEN and thk <= MAX_THK):
            if length > 500:
                print(u"  пропущено: {:.0f} x {:.0f} мм (не похоже на прямой витраж)".format(wx, wy))
            continue
        horizontal = wx >= wy
        if horizontal:
            yc = (max(ys) + min(ys)) / 2
            p0, p1 = DB.XYZ(min(xs), yc, z0), DB.XYZ(max(xs), yc, z0)
        else:
            xc = (max(xs) + min(xs)) / 2
            p0, p1 = DB.XYZ(xc, min(ys), z0), DB.XYZ(xc, max(ys), z0)
        s = match(length)
        if not s:
            print(u"  {:.0f} мм — нет в спецификации этажа {}, пропускаю".format(length, floor))
            continue
        mark, h, grids = s[1], s[3], s[4]
        marks = cross_lines(cs, horizontal, min(xs) if horizontal else min(ys), length)
        new_grids = orient(grids, length, marks)
        if new_grids != grids:
            stat[u"импостов зеркально"] += 1
        ctype, mull = cw_type(mark)
        base = 0 if h >= 2000 else sill
        w = DB.Wall.Create(doc, DB.Line.CreateBound(p0, p1), ctype.Id, level.Id, h * MM, base * MM, False, False)
        made.append(w)
        w.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS).Set(TAG)
        w.get_Parameter(DB.BuiltInParameter.ALL_MODEL_MARK).Set(mark)
        doc.Regenerate()
        d = (p1 - p0).Normalize()
        for x in new_grids:
            if x >= length - 100:
                continue
            pt = p0 + d.Multiply(x * MM) + DB.XYZ(0, 0, (base + h / 2.0) * MM)
            gl = add_vertical(w, pt)
            if gl:
                stat[u"импостов"] += 1
                if mull:
                    try:
                        gl.AddMullions(gl.FullCurve, mull, False)
                    except Exception:
                        pass
        stat[u"поставлено"] += 1

    # --- копирование на другие этажи ---
    lv = {}
    for l in DB.FilteredElementCollector(doc).OfClass(DB.Level):
        n_ = floor_no(l)
        if n_ is not None and u"Кровля" not in l.Name:
            lv[n_] = l
    copied = 0
    for n_ in targets:
        tl = lv.get(n_)
        if tl is None:
            print(u"  нет уровня этажа {}, пропускаю".format(n_))
            continue
        if tl.Id == level.Id or not made:
            continue
        for i in our_curtains_on(tl):
            doc.Delete(i)
        dz = tl.Elevation - level.Elevation
        new = DB.ElementTransformUtils.CopyElements(doc, List[DB.ElementId]([w.Id for w in made]), DB.XYZ(0, 0, dz))
        for nid in new:
            nw = doc.GetElement(nid)
            if not isinstance(nw, DB.Wall):
                continue
            bc = nw.get_Parameter(DB.BuiltInParameter.WALL_BASE_CONSTRAINT)
            bo = nw.get_Parameter(DB.BuiltInParameter.WALL_BASE_OFFSET)
            absz = doc.GetElement(bc.AsElementId()).Elevation + bo.AsDouble()
            bc.Set(tl.Id)
            bo.Set(absz - tl.Elevation)
            copied += 1
    if targets:
        print(u"Скопировано витражей на этажи {}: {}".format(rng, copied))

print(u"Этаж {}: витражей {}, импостов {}, несимметричных развёрнуто по DWG: {}".format(
    floor, stat[u"поставлено"], stat[u"импостов"], stat[u"импостов зеркально"]))
