# -*- coding: utf-8 -*-
__title__ = "Проёмы"
__doc__ = "Находит разрывы в стенах, по DWG определяет окно/дверь, закрывает разрыв и ставит проём BI"
import math
from collections import defaultdict, Counter
from pyrevit import revit, DB, forms
from Autodesk.Revit.UI.Selection import ObjectType
from Autodesk.Revit.DB.Structure import StructuralType

doc, uidoc = revit.doc, revit.uidoc
MM = 1 / 304.8
SILL = 900                    # высота подоконника, мм
MIN_GAP, MAX_GAP = 500, 3500  # какие разрывы считать проёмами, мм
TAG = u"MustTools"

WIN_FAMILY = u"(Окна)Проем"
DOOR_FAMILY = u"(двери)проем"
WINDOWS = [(2060, 1750, u"ОК-1"), (1460, 1750, u"ОК-2"), (675, 1750, u"ОК-3"),
           (975, 1750, u"ОК-4"), (850, 1150, u"ОК-5"), (1760, 1750, u"ОК-6")]
DOOR_W = [810, 910, 1010, 1210, 1310]

def norm(s):
    return s.replace(u"A", u"А").strip().lower()

def kind_of_layer(name):
    n = norm(name)
    if u"витраж" in n:
        return "curtain"
    if u"окн" in n:
        return "window"
    if u"двер" in n:
        return "door"
    return None

def tname(t):
    p = t.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
    return p.AsString() if p else u""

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

# ---------- точки окон/дверей/витражей из DWG
pts = defaultdict(list)

def layer_of(obj):
    gs = doc.GetElement(obj.GraphicsStyleId)
    if gs and gs.GraphicsStyleCategory:
        return gs.GraphicsStyleCategory.Name
    return u""

def walk(geo):
    for obj in geo:
        if isinstance(obj, DB.GeometryInstance):
            walk(obj.GetInstanceGeometry())
            continue
        k = kind_of_layer(layer_of(obj))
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

# ---------- стены этажа -> группы «одна линия, один тип»
walls = [w for w in DB.FilteredElementCollector(doc).OfClass(DB.Wall)
         if w.LevelId == level.Id and tname(w.WallType).startswith((u"нс_", u"пг_", u"ст_"))]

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

warned = set()
def get_symbol(family, w, h):
    syms = fam_syms[family]
    name = u"(проем){}x{}h".format(w, h)
    if name in syms:
        return syms[name]
    ns = list(syms.values())[0].Duplicate(name)
    okw = set_param(ns, ("FAMILY_WIDTH_PARAM", "WINDOW_WIDTH", "DOOR_WIDTH"),
                    (u"Ширина", u"Width", u"ADSK_Размер_Ширина"), w * MM)
    okh = set_param(ns, ("FAMILY_HEIGHT_PARAM", "WINDOW_HEIGHT", "DOOR_HEIGHT"),
                    (u"Высота", u"Height", u"ADSK_Размер_Высота"), h * MM)
    if not (okw and okh) and family not in warned:
        warned.add(family)
        print(u"ВНИМАНИЕ: не нашёл параметры ширины/высоты в «{}» — размеры не выставлены".format(family))
    syms[name] = ns
    return ns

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

z = level.Elevation
stat = Counter()
tx = DB.Transaction(doc, u"Проёмы")
o = tx.GetFailureHandlingOptions(); o.SetFailuresPreprocessor(Quiet()); tx.SetFailureHandlingOptions(o)
tx.Start()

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
        for bip in (DB.BuiltInParameter.WALL_HEIGHT_TYPE, DB.BuiltInParameter.WALL_TOP_OFFSET,
                    DB.BuiltInParameter.WALL_BASE_OFFSET):
            ps, pf = src.get_Parameter(bip), filler.get_Parameter(bip)
            if ps and pf and not pf.IsReadOnly:
                if ps.StorageType == DB.StorageType.ElementId:
                    pf.Set(ps.AsElementId())
                else:
                    pf.Set(ps.AsDouble())
        openings.append((filler, (cur[1] + nxt[0]) / 2, gap, k, g))
doc.Regenerate()

# 2) поставить проёмы
for wall, tc, gap, k, g in openings:
    mark = u""
    if k == "window":
        w0, h0, mark = min(WINDOWS, key=lambda x: abs(x[0] - gap))
        if abs(w0 - gap) > 120:
            w0, h0, mark = int(round(gap / 10.0)) * 10, 1750, u""
        sym = get_symbol(WIN_FAMILY, w0, h0)
    else:
        w0 = min(DOOR_W, key=lambda x: abs(x - gap))
        if abs(w0 - gap) > 120:
            w0 = int(round(gap / 10.0)) * 10
        h0 = 2370 if wall.Width >= 370 * MM else 2070
        sym = get_symbol(DOOR_FAMILY, w0, h0)
    if not sym.IsActive:
        sym.Activate(); doc.Regenerate()
    p = at(g["o"], g["d"], tc)
    try:
        fi = doc.Create.NewFamilyInstance(DB.XYZ(p[0], p[1], z), sym, wall, level, StructuralType.NonStructural)
        if k == "window":
            set_param(fi, ("INSTANCE_SILL_HEIGHT_PARAM",), (), SILL * MM)
        set_param(fi, ("ALL_MODEL_INSTANCE_COMMENTS",), (), TAG)
        if mark:
            set_param(fi, ("ALL_MODEL_MARK",), (), mark)
        stat[u"окон" if k == "window" else u"дверей"] += 1
    except Exception as ex:
        stat[u"ошибок"] += 1
        print(u"ошибка: {}".format(ex))

tx.Commit()
for k, n in sorted(stat.items()):
    print(u"{}: {}".format(k, n))