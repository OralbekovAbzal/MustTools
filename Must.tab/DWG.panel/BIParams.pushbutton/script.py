# -*- coding: utf-8 -*-
__title__ = u"Параметры\nBI"
import re
from pyrevit import revit, DB, forms
from collections import defaultdict

doc = revit.doc
MM = 1 / 304.8
PREF_W = (u"нс_", u"пг_", u"ст_")

def tname(t):
    return DB.Element.Name.__get__(t)

def setp(el, name, val, length=False, try_type=False):
    p = el.LookupParameter(name)
    if (p is None or p.IsReadOnly) and try_type:
        t = doc.GetElement(el.GetTypeId())
        p = t.LookupParameter(name) if t else None
    if p is None or p.IsReadOnly:
        return False
    st = p.StorageType
    if st == DB.StorageType.String:
        p.Set(unicode(int(round(val / MM))) if length else unicode(val))
    elif st == DB.StorageType.Integer:
        p.Set(int(round(val / MM)) if length else int(val))
    elif st == DB.StorageType.Double:
        p.Set(float(val))
    else:
        return False
    return True

def floor_no(level):
    m = re.match(r"\s*(\d+)", level.Name)
    return int(m.group(1)) if m else None

def is_ours(el):
    if isinstance(el, DB.Wall):
        return tname(el.WallType).startswith(PREF_W)
    if isinstance(el, DB.Floor):
        return tname(el.FloorType).startswith(u"пл_")
    if isinstance(el, DB.FamilyInstance):
        c = el.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        return c is not None and c.AsString() == u"MustTools"
    return False

sec = forms.ask_for_string(default="1", prompt=u"Номер секции (BI_секция):", title=u"Параметры BI")
if sec is None: forms.alert(u"Отменено", exitscript=True)
pod = forms.ask_for_string(default="1", prompt=u"Номер подъезда (BI_подъезд):", title=u"Параметры BI")
if pod is None: forms.alert(u"Отменено", exitscript=True)

els = []
for cls in (DB.Wall, DB.Floor, DB.FamilyInstance):
    els += [e for e in DB.FilteredElementCollector(doc).OfClass(cls).WhereElementIsNotElementType() if is_ours(e)]

ok, miss = defaultdict(int), defaultdict(int)
def mark(res, name):
    if res: ok[name] += 1
    else: miss[name] += 1

with revit.Transaction(u"MustTools: параметры BI"):
    for e in els:
        lvl = doc.GetElement(e.LevelId) if e.LevelId != DB.ElementId.InvalidElementId else None
        n = floor_no(lvl) if lvl else None
        if n is not None:
            mark(setp(e, u"BI_этаж", n), u"BI_этаж")
        mark(setp(e, u"BI_секция", sec), u"BI_секция")
        mark(setp(e, u"BI_подъезд", pod), u"BI_подъезд")
        if isinstance(e, DB.Wall):
            mark(setp(e, u"BI_толщина", e.Width, length=True, try_type=True), u"BI_толщина")

print(u"Элементов обработано: {}".format(len(els)))
for name in (u"BI_этаж", u"BI_секция", u"BI_подъезд", u"BI_толщина"):
    print(u"{}: заполнено {}, нет параметра {}".format(name, ok[name], miss[name]))