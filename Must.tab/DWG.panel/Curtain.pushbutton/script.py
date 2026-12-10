# -*- coding: utf-8 -*-
__title__ = u"Витражи"
import re
from pyrevit import revit, DB, forms
import mustcfg

doc = revit.doc
view = revit.active_view
MM = 1 / 304.8
BASE_TYPE = u"(витражи)ВН"
OUR_TYPE = u"(витражи)ВН_MustTools"
MIN_LEN, MAX_LEN, MAX_THK, TOL, SNAP = 1000, 4500, 600, 150, 30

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

def seg_dist(p, a, b):
    ax, ay, bx, by = a[0], a[1], b[0], b[1]
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    if L < 1e-12:
        return ((p[0] - ax) ** 2 + (p[1] - ay) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L))
    qx, qy = ax + t * dx, ay + t * dy
    return ((p[0] - qx) ** 2 + (p[1] - qy) ** 2) ** 0.5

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

rng = forms.ask_for_string(default=u"", title=u"Витражи",
    prompt=u"Скопировать витражи этого этажа на этажи (например 7-12). Пусто — не копировать:")
targets = []
for part in (rng or u"").replace(u" ", u"").split(u","):
    if u"-" in part:
        a_, b_ = part.split(u"-")
        targets += range(int(a_), int(b_) + 1)
    elif part:
        targets.append(int(part))
made = []

# --- отрезки слоя «Витражи» ---
segs = []
opt = DB.Options(); opt.View = view
for g in walk(link.get_Geometry(opt)):
    st = doc.GetElement(g.GraphicsStyleId)
    if not st or u"витраж" not in norm(st.GraphicsStyleCategory.Name):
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
    comps.setdefault(find(i), []).extend(s)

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
    t.get_Parameter(DB.BuiltInParameter.SPACING_LAYOUT_VERT).Set(0)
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

old = []
for w in DB.FilteredElementCollector(doc).OfClass(DB.Wall):
    if w.LevelId == level.Id and w.WallType.Kind == DB.WallKind.Curtain:
        c = w.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        if c and c.AsString() == u"MustTools":
            old.append(w.Id)
for i in old:
    doc.Delete(i)

ctype = cw_type()
mull = doc.GetElement(ctype.get_Parameter(DB.BuiltInParameter.AUTO_MULLION_INTERIOR_VERT).AsElementId())
z0 = level.Elevation

for pts in comps.values():
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    wx, wy = (max(xs) - min(xs)) / MM, (max(ys) - min(ys)) / MM
    length, thk = max(wx, wy), min(wx, wy)
    if not (MIN_LEN <= length <= MAX_LEN and thk <= MAX_THK):
        if length > 500:
            print(u"  пропущено: {:.0f} x {:.0f} мм (не похоже на прямой витраж)".format(wx, wy))
        continue
    if wx >= wy:
        yc = (max(ys) + min(ys)) / 2
        p0, p1 = DB.XYZ(min(xs), yc, z0), DB.XYZ(max(xs), yc, z0)
    else:
        xc = (max(xs) + min(xs)) / 2
        p0, p1 = DB.XYZ(xc, min(ys), z0), DB.XYZ(xc, max(ys), z0)
    s = match(length)
    if not s:
        print(u"  {:.0f} мм — нет в спецификации, пропускаю".format(length))
        continue
    mark, h, grids = s[1], s[3], s[4]
    base = 0 if h >= 2000 else sill
    w = DB.Wall.Create(doc, DB.Line.CreateBound(p0, p1), ctype.Id, level.Id, h * MM, base * MM, False, False)
    made.append(w)
    w.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS).Set(u"MustTools")
    if mark:
        w.get_Parameter(DB.BuiltInParameter.ALL_MODEL_MARK).Set(mark)
    else:
        stat[u"без марки"] += 1
        print(u"  {:.0f} мм — нет в спецификации, без марки".format(length))
    doc.Regenerate()
    d = (p1 - p0).Normalize()
    for x in grids:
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
from System.Collections.Generic import List
lv = {}
for l in DB.FilteredElementCollector(doc).OfClass(DB.Level):
    mm_ = re.match(r"\s*(\d+)", l.Name)
    if mm_ and u"Кровля" not in l.Name:
        lv[int(mm_.group(1))] = l
copied = 0
for n_ in targets:
    tl = lv.get(n_)
    if tl is None or tl.Id == level.Id or not made:
        continue
    olds = [w.Id for w in DB.FilteredElementCollector(doc).OfClass(DB.Wall)
            if w.LevelId == tl.Id and w.WallType.Kind == DB.WallKind.Curtain
            and (w.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS).AsString() or u"") == u"MustTools"]
    for i in olds:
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

t.Commit()
print(u"Этаж {}: витражей {}, импостов {}, без марки {}".format(
    floor, stat[u"поставлено"], stat[u"импостов"], stat[u"без марки"]))