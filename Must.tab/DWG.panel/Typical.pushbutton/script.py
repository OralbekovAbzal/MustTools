# -*- coding: utf-8 -*-
__title__ = "Типовые этажи"
__doc__ = "Создаёт уровни и копирует стены/плиту текущего этажа в диапазон этажей"
from System.Collections.Generic import List
from pyrevit import revit, DB, forms

doc = revit.doc
MM = 1 / 304.8
view = doc.ActiveView
src = view.GenLevel
if src is None:
    forms.alert("Открой план этажа", exitscript=True)
src_name = src.Name
try:
    src_num = int(src_name[:2])
except ValueError:
    forms.alert(u"Имя уровня должно начинаться с номера, например «02 Этаж»", exitscript=True)

ONLY_LEVELS = u"Только создать уровни и планы"
COPY = u"Скопировать этот этаж ({})".format(src_name)
mode = forms.CommandSwitchWindow.show([ONLY_LEVELS, COPY], message=u"Что сделать?")
if not mode:
    forms.alert("Отменено", exitscript=True)

first = forms.ask_for_string(default=str(src_num + 1), prompt=u"С какого этажа?", title=u"Типовые этажи")
last = forms.ask_for_string(default="22", prompt=u"По какой этаж?", title=u"Типовые этажи")
step = forms.ask_for_string(default="3300", prompt=u"Высота этажа, мм", title=u"Типовые этажи")
if not first or not last or not step:
    forms.alert("Отменено", exitscript=True)
FIRST, LAST, STEP = int(first), int(last), float(step)

def tname(t):
    p = t.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
    return p.AsString() if p else u""

def ours(el):
    if isinstance(el, DB.Wall):
        return u"_t=" in tname(el.WallType)
    if isinstance(el, DB.Floor):
        return tname(el.FloorType).startswith(u"пл_")
    return False

def on_level(lvl):
    ids = List[DB.ElementId]()
    for cls in (DB.Wall, DB.Floor):
        for el in DB.FilteredElementCollector(doc).OfClass(cls):
            if el.LevelId == lvl.Id and ours(el):
                ids.Add(el.Id)
    return ids

def elev_txt(mm):   # 6600 -> "6,600"
    return u"{:.3f}".format(mm / 1000.0).replace(u".", u",")

src_ids = on_level(src)
if mode == COPY and not src_ids.Count:
    forms.alert("На этом этаже нет наших стен/плит", exitscript=True)

levels = dict((l.Name, l) for l in DB.FilteredElementCollector(doc).OfClass(DB.Level))

class Quiet(DB.IFailuresPreprocessor):   # предупреждения глушим, ошибки решаем по умолчанию
    def PreprocessFailures(self, fa):
        result = DB.FailureProcessingResult.Continue
        for f in fa.GetFailureMessages():
            if f.GetSeverity() == DB.FailureSeverity.Warning:
                fa.DeleteWarning(f)
            elif f.HasResolutions():
                fa.ResolveFailure(f)   # для этой ошибки решение по умолчанию = Unjoin
                result = DB.FailureProcessingResult.ProceedWithCommit
        return result

tx = DB.Transaction(doc, u"Типовые этажи")
o = tx.GetFailureHandlingOptions(); o.SetFailuresPreprocessor(Quiet()); tx.SetFailureHandlingOptions(o)
tx.Start()

# 1) уровни и планы
plans = [v for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewPlan) if not v.IsTemplate]
targets, made = [], 0
for n in range(FIRST, LAST + 1):
    nn = u"{:02d}".format(n)
    name = nn + src_name[2:]
    elev = src.Elevation + (n - src_num) * STEP * MM
    lvl = levels.get(name)
    if lvl is None:
        lvl = DB.Level.Create(doc, elev)
        lvl.Name = name
        levels[name] = lvl
        made += 1
    has_plan = any(v.GenLevel and v.GenLevel.Id == lvl.Id and v.GetTypeId() == view.GetTypeId()
                   for v in plans)
    if not has_plan:
        try:
            v = DB.ViewPlan.Create(doc, view.GetTypeId(), lvl.Id)
            v.Name = view.Name.replace(src_name[:2], nn, 1).replace(
                elev_txt(src.Elevation / MM), elev_txt(lvl.Elevation / MM))
            if view.ViewTemplateId != DB.ElementId.InvalidElementId:
                v.ViewTemplateId = view.ViewTemplateId
        except Exception as ex:
            print(u"план {}: {}".format(name, ex))
    print(u"{}: отметка {} мм{}".format(name, int(round(lvl.Elevation / MM)),
          u"" if has_plan else u"  (план создан)"))
    targets.append(lvl)

# 2) копии стен и плит
total = 0
if mode == COPY:
    doc.Regenerate()
    all_levels = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=lambda l: l.Elevation)
    def next_level(l):
        return next((x for x in all_levels if x.Elevation > l.Elevation + 0.01), None)
    for lvl in targets:
        old = on_level(lvl)
        if old.Count:
            doc.Delete(old)
        dest = next((v for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewPlan)
                     if not v.IsTemplate and v.ViewType == DB.ViewType.FloorPlan
                     and v.GenLevel and v.GenLevel.Id == lvl.Id), None)
        if dest is None:
            print(u"нет плана для {}, пропускаю".format(lvl.Name))
            continue
        new_ids = DB.ElementTransformUtils.CopyElements(
            view, src_ids, dest, DB.Transform.Identity, DB.CopyPasteOptions())
        top = next_level(lvl)
        for eid in new_ids:
            el = doc.GetElement(eid)
            if isinstance(el, DB.Wall):
                if top:
                    el.get_Parameter(DB.BuiltInParameter.WALL_HEIGHT_TYPE).Set(top.Id)
                    el.get_Parameter(DB.BuiltInParameter.WALL_TOP_OFFSET).Set(0.0)
                el.get_Parameter(DB.BuiltInParameter.WALL_BASE_CONSTRAINT).Set(lvl.Id)
                el.get_Parameter(DB.BuiltInParameter.WALL_BASE_OFFSET).Set(0.0)
            elif isinstance(el, DB.Floor):
                el.get_Parameter(DB.BuiltInParameter.LEVEL_PARAM).Set(lvl.Id)
                el.get_Parameter(DB.BuiltInParameter.FLOOR_HEIGHTABOVELEVEL_PARAM).Set(0.0)
        total += new_ids.Count

tx.Commit()
print(u"Новых уровней: {}. Этажи {}–{}. Скопировано элементов: {}".format(made, FIRST, LAST, total))