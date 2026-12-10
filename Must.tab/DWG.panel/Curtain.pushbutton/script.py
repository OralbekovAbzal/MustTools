# -*- coding: utf-8 -*-
__title__ = u"Витражи"
import math, re
from pyrevit import revit, DB, forms
import mustcfg

doc = revit.doc
view = revit.active_view
MM = 1 / 304.8
PREF_W = (u"нс_", u"пг_", u"ст_")
BASE_TYPE = u"(витражи)ВН"
OUR_TYPE = u"(витражи)ВН_MustTools"
MIN_GAP, MAX_GAP, TOL = 1200, 4000, 150

# (этажи, марка, ширина, высота, импосты от начала, мм)
SPEC = [
    ((1,), u"ВН-1", 2060, 4150, (700,)),
    ((1,), u"ВН-2", 3230, 4150, (700, 2510)),
    ((1,), u"ВН-3", 3030, 4150, (700, 2310)),
    ((1,), u"ВН-4", 3520, 4150, (700, 2800)),
    ((1,), u"ВН-9", 1760, 4150, (1060,)),
    ((1,), u"ВВ-2", 1460, 4150, ()),
    (range(2, 99), u"ВН-5", 3230, 1750, (700, 2530)),
    (range(2, 99), u"ВН-6", 3030, 1750, (700, 2330)),
    (range(2, 99), u"ВН-7", 3520, 1750, (700, 2820)),
    (range(2, 99), u"ВН-8", 2855, 1750, (700, 2155)),
    (range(2, 99), u"ВН-11", 2060, 2350, (700,)),
]

def tname(t):
    return DB.Element.Name.__get__(t)

class Quiet(DB.IFailuresPreprocessor):
    def PreprocessFailures(self, fa):
        result = DB.FailureProcessingResult.Continue
        for f in fa.GetFailureMessages():
            if f.GetSeverity() == DB.FailureSeverity.Warning:
                fa.DeleteWarning(f)
            elif f.HasResolutions():
                fa.ResolveFailure(f)
                result = DB.FailureProcessingResult.ProceedWithCommit
        return result

def norm(s):
    return (s or u"").replace(u"A", u"А").lower()

def walk(geo):
    for g in geo:
        if isinstance(g, DB.GeometryInstance):
            for x in walk(g.GetInstanceGeometry()):
                yield x
        else:
            yield g

# --- уровень и подложка ---
level = view.GenLevel if isinstance(view, DB.ViewPlan) else None
if level is None:
    forms.alert(u"Открой план этажа с подложкой", exitscript=True)
m = re.match(r"\s*(\d+)", level.Name)
floor = int(m.group(1)) if m else 0

links = list(DB.FilteredElementCollector(doc, view.Id).OfClass(DB.ImportInstance))
if not links:
    forms.alert(u"На виде нет подложки DWG", exitscript=True)
link = links[0]
if len(links) > 1:
    names = [u"{} ({})".format(doc.GetElement(l.GetTypeId()).get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString(), l.Id) for l in links]
    pick = forms.SelectFromList.show(names, title=u"Какая подложка?")
    if not pick: forms.alert(u"Отменено", exitscript=True)
    link = links[names.index(pick)]

sill = mustcfg.ask_num(doc, "cw_sill", u"Низ витражей 1750 от пола, мм:", 900, u"Витражи")

opt = DB.Options(); opt.View = view
pts = []
for g in walk(link.get_Geometry(opt)):
    st = doc.GetElement(g.GraphicsStyleId)
    if not st or u"витраж" not in norm(st.GraphicsStyleCategory.Name):
        continue
    if isinstance(g, DB.PolyLine):
        pts += list(g.GetCoordinates())
    elif isinstance(g, DB.Curve) and g.IsBound:
        pts += [g.GetEndPoint(0), g.GetEndPoint(1)]
if not pts:
    forms.alert(u"Не нашёл слой с «Витраж» в названии", exitscript=True)

# --- группы стен по линиям (по допуску, а не корзинами) ---
groups = []
for w in DB.FilteredElementCollector(doc).OfClass(DB.Wall):
    if w.LevelId != level.Id or not tname(w.WallType).startswith(PREF_W):
        continue
    c = w.Location.Curve
    if not isinstance(c, DB.Line):
        continue
    p0, p1 = c.GetEndPoint(0), c.GetEndPoint(1)
    d = (p1 - p0).Normalize()
    if d.X < -1e-6 or (abs(d.X) < 1e-6 and d.Y < 0):
        d = d.Negate()
    n = DB.XYZ(-d.Y, d.X, 0)
    off = n.DotProduct(p0)
    ang = math.atan2(d.Y, d.X)
    tn = tname(w.WallType)
    g = next((g for g in groups if g["tn"] == tn and abs(g["ang"] - ang) < 0.01
              and abs(g["off"] - off) < 30 * MM), None)
    if g is None:
        g = {"d": d, "n": n, "off": off, "ang": ang, "tn": tn, "items": []}
        groups.append(g)
    t0, t1 = sorted((d.DotProduct(p0), d.DotProduct(p1)))
    g["items"].append((t0, t1, w))

def match(width):
    cands = [s for s in SPEC if floor in s[0]]
    best = min(cands, key=lambda s: abs(s[2] - width)) if cands else None
    return best if best and abs(best[2] - width) <= TOL else None

def cw_type():
    for t in DB.FilteredElementCollector(doc).OfClass(DB.WallType):
        if tname(t) == OUR_TYPE:
            return t
    base = next((t for t in DB.FilteredElementCollector(doc).OfClass(DB.WallType) if tname(t) == BASE_TYPE), None)
    if base is None:
        forms.alert(u"Нет типа " + BASE_TYPE, exitscript=True)
    t = base.Duplicate(OUR_TYPE)
    t.get_Parameter(DB.BuiltInParameter.SPACING_LAYOUT_VERT).Set(0)   # None
    return t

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

stat = {u"поставлено": 0, u"без марки": 0, u"импостов": 0}
t = DB.Transaction(doc, u"MustTools: витражи")
o = t.GetFailureHandlingOptions(); o.SetFailuresPreprocessor(Quiet()); t.SetFailureHandlingOptions(o)
t.Start()

# удалить свои витражи на этом уровне (сначала собрать, потом удалять)
old = []
for w in DB.FilteredElementCollector(doc).OfClass(DB.Wall):
    if w.LevelId == level.Id and w.WallType.Kind == DB.WallKind.Curtain:
        c = w.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        if c and c.AsString() == u"MustTools":
            old.append(w.Id)
for i in old:
    doc.Delete(i)

ctype = cw_type()
mull_id = ctype.get_Parameter(DB.BuiltInParameter.AUTO_MULLION_INTERIOR_VERT).AsElementId()
mull = doc.GetElement(mull_id)
z0 = level.Elevation

for g in groups:
    items = sorted(g["items"], key=lambda it: it[0])
    d, n, off = g["d"], g["n"], g["off"]
    for cur, nxt in zip(items, items[1:]):
        a, b = cur[1], nxt[0]
        gap = (b - a) / MM
        if not (MIN_GAP <= gap <= MAX_GAP):
            continue
        band = cur[2].Width / 2 + 300 * MM
        hits = sum(1 for p in pts if a <= d.DotProduct(p) <= b and abs(n.DotProduct(p) - off) <= band)
        if hits < 2:
            print(u"  разрыв {:.0f} мм пропущен: линий витража {}".format(gap, hits))
            continue
        s = match(gap)
        mark, h, grids = (s[1], s[3], s[4]) if s else (None, 1750, ())
        base = 0 if h >= 2000 else sill
        p0 = d.Multiply(a) + n.Multiply(off) + DB.XYZ(0, 0, z0)
        p1 = d.Multiply(b) + n.Multiply(off) + DB.XYZ(0, 0, z0)
        w = DB.Wall.Create(doc, DB.Line.CreateBound(p0, p1), ctype.Id, level.Id, h * MM, base * MM, False, False)
        w.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS).Set(u"MustTools")
        if mark:
            w.get_Parameter(DB.BuiltInParameter.ALL_MODEL_MARK).Set(mark)
        else:
            stat[u"без марки"] += 1
            print(u"Разрыв {:.0f} мм — нет в спецификации, поставил без марки".format(gap))
        doc.Regenerate()
        for x in grids:
            if x >= gap - 100:
                continue
            pt = d.Multiply(a + x * MM) + n.Multiply(off) + DB.XYZ(0, 0, z0 + (base + h / 2.0) * MM)
            gl = add_vertical(w, pt)
            if gl and mull:
                try:
                    gl.AddMullions(gl.FullCurve, mull, False)
                except Exception:
                    pass
            if gl:
                stat[u"импостов"] += 1
        stat[u"поставлено"] += 1

t.Commit()
print(u"Этаж {}: витражей {}, импостов {}, без марки {}".format(
    floor, stat[u"поставлено"], stat[u"импостов"], stat[u"без марки"]))