# -*- coding: utf-8 -*-
__title__ = u"Параметры\nBI"
from pyrevit import revit, DB, forms
from collections import defaultdict
from mustlib import MM, tname, floor_no, is_our_wall, is_our_floor, is_tagged, PARAPET_PREFIX

doc = revit.doc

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

def is_ours(el):
    if isinstance(el, DB.Wall):   # стены, вставки, парапет, витражи (комментарий MustTools)
        return is_our_wall(el) or tname(el.WallType).startswith(PARAPET_PREFIX) or is_tagged(el)
    if isinstance(el, DB.Floor):
        return is_our_floor(el)
    if isinstance(el, DB.FamilyInstance):
        return is_tagged(el)
    return False

sec = forms.ask_for_string(default="1", prompt=u"Номер секции (BI_секция):", title=u"Параметры BI")
if sec is None: forms.alert(u"Отменено", exitscript=True)
pod = forms.ask_for_string(default="1", prompt=u"Номер подъезда (BI_подъезд):", title=u"Параметры BI")
if pod is None: forms.alert(u"Отменено", exitscript=True)

els = []
for cls in (DB.Wall, DB.Floor, DB.FamilyInstance):
    els += [e for e in DB.FilteredElementCollector(doc).OfClass(cls).WhereElementIsNotElementType() if is_ours(e)]

ok, miss, no_num = defaultdict(int), defaultdict(int), defaultdict(int)
def mark(res, name):
    if res: ok[name] += 1
    else: miss[name] += 1

with revit.Transaction(u"MustTools: параметры BI"):
    for e in els:
        lvl = doc.GetElement(e.LevelId) if e.LevelId != DB.ElementId.InvalidElementId else None
        n = floor_no(lvl) if lvl else None
        if n is not None:
            mark(setp(e, u"BI_этаж", n), u"BI_этаж")
        else:
            no_num[lvl.Name if lvl else u"(без уровня)"] += 1
        mark(setp(e, u"BI_секция", sec), u"BI_секция")
        mark(setp(e, u"BI_подъезд", pod), u"BI_подъезд")
        if isinstance(e, DB.Wall) and e.WallType.Kind != DB.WallKind.Curtain:
            mark(setp(e, u"BI_толщина", e.Width, length=True, try_type=True), u"BI_толщина")

print(u"Элементов обработано: {}".format(len(els)))
for name in (u"BI_этаж", u"BI_секция", u"BI_подъезд", u"BI_толщина"):
    print(u"{}: заполнено {}, нет параметра {}".format(name, ok[name], miss[name]))
for name, n in sorted(no_num.items()):
    print(u"BI_этаж не заполнен: уровень «{}» без номера в начале имени — {} эл.".format(name, n))
