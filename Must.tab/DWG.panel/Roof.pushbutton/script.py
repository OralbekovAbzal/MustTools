# -*- coding: utf-8 -*-
__title__ = u"Кровля"
import re
from pyrevit import revit, DB, forms
import mustcfg

doc = revit.doc
MM = 1 / 304.8
PREF_W = (u"нс_", u"пг_", u"ст_")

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

def ask(prompt, default):
    s = forms.ask_for_string(default=default, prompt=prompt, title=u"Кровля")
    if s is None:
        forms.alert(u"Отменено", exitscript=True)
    v = float(s.replace(" ", "").replace(",", "."))
    return v * 1000 if v < 1000 else v   # 39.6 или 39600 — оба ок

def num(lvl):
    m = re.match(r"\s*(\d+)", lvl.Name)
    return int(m.group(1)) if m else None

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
under = next((l for l in levels if num(l) == under_no and u"Кровля" not in l.Name), None)
roof = next((l for l in levels if u"Кровля" in l.Name), None)
if under is None or roof is None:
    forms.alert(u"Не нашёл уровень {} этажа или уровень «Кровля»".format(under_no), exitscript=True)

src = [f for f in fec(DB.Floor) if f.LevelId == under.Id and tname(f.FloorType).startswith(u"пл_")]
if not src:
    forms.alert(u"На {} этаже нет плиты пл_".format(under_no), exitscript=True)
src = max(src, key=lambda f: f.get_Parameter(DB.BuiltInParameter.HOST_AREA_COMPUTED).AsDouble())

t = DB.Transaction(doc, u"MustTools: кровля")
o = t.GetFailureHandlingOptions(); o.SetFailuresPreprocessor(Quiet()); t.SetFailureHandlingOptions(o)
t.Start()

# 1. уровень
roof.Elevation = slab_el * MM
doc.Regenerate()

# 2. удалить старую кровлю
old = [f.Id for f in fec(DB.Floor) if f.LevelId == roof.Id and tname(f.FloorType).startswith(u"пл_")]
old += [w.Id for w in fec(DB.Wall) if w.LevelId == roof.Id and tname(w.WallType).startswith(u"пп_")]
for i in old:
    doc.Delete(i)

# 3. стены 12 этажа до кровли
walls_up = 0
for w in fec(DB.Wall):
    if w.LevelId == under.Id and tname(w.WallType).startswith(PREF_W):
        w.get_Parameter(DB.BuiltInParameter.WALL_HEIGHT_TYPE).Set(roof.Id)
        w.get_Parameter(DB.BuiltInParameter.WALL_TOP_OFFSET).Set(0.0)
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
n = 0
if loop is None:
    print(u"Не смог построить контур парапета — поставь руками")
else:
    for c in loop:
        DB.Wall.Create(doc, c, pt.Id, roof.Id, h, 0.0, False, False)
        n += 1

t.Commit()
print(u"Уровень «{}»: +{:.0f}".format(roof.Name, slab_el))
print(u"Стен {} этажа подтянуто: {}".format(under_no, walls_up))
print(u"Плита покрытия {} мм: готово".format(SLAB_T))
print(u"Парапет: {} сегментов, высота {:.0f} мм".format(n, top_el - slab_el))