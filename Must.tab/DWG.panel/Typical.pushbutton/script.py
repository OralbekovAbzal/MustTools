# -*- coding: utf-8 -*-
__title__ = "Типовые этажи"
__doc__ = "Создаёт уровни и копирует стены/плиту текущего этажа в диапазон этажей"
from System.Collections.Generic import List
from pyrevit import revit, DB, forms
import mustcfg
from mustlib import (MM, floor_no, floor_prefix, rename_floor, is_our_wall, is_our_floor, is_insulation,
                     hosted, confirm, wall_top, set_wall_top, QuietTransaction)

doc = revit.doc
view = doc.ActiveView
src = view.GenLevel
if src is None:
    forms.alert("Открой план этажа", exitscript=True)
src_name = src.Name
src_num = floor_no(src)
if src_num is None:
    forms.alert(u"Имя уровня должно начинаться с номера, например «02 Этаж» или «-01 Подвал»",
                exitscript=True)

ONLY_LEVELS = u"Только создать уровни и планы"
COPY = u"Скопировать этот этаж ({})".format(src_name)
mode = forms.CommandSwitchWindow.show([ONLY_LEVELS, COPY], message=u"Что сделать?")
if not mode:
    forms.alert("Отменено", exitscript=True)

def is_service(l):
    n = l.Name.lower()
    return u"кровл" in n or u"чердак" in n

all_nums = [floor_no(l) for l in DB.FilteredElementCollector(doc).OfClass(DB.Level)
            if not is_service(l)]
last_existing = max([n for n in all_nums if n is not None] + [src_num + 1])

T = u"Типовые этажи"
first = forms.ask_for_string(default=str(src_num + 1), prompt=u"С какого этажа?", title=T)
last = forms.ask_for_string(default=str(last_existing), prompt=u"По какой этаж?", title=T)
step = forms.ask_for_string(default=str(int(mustcfg.get(doc, "storey_h", 3300))),
                            prompt=u"Высота этажа, мм", title=T)
if not first or not last or not step:
    forms.alert("Отменено", exitscript=True)
try:
    FIRST, LAST, STEP = int(first), int(last), float(step.replace(",", "."))
except ValueError:
    forms.alert(u"Нужны числа", exitscript=True)
if LAST < FIRST:
    forms.alert(u"«По какой» меньше, чем «с какого»", exitscript=True)
if FIRST <= src_num <= LAST:
    forms.alert(u"Диапазон {}–{} включает сам этаж {}".format(FIRST, LAST, src_num), exitscript=True)

def on_level(lvl):
    ids = List[DB.ElementId]()
    for el in DB.FilteredElementCollector(doc).OfClass(DB.Wall):
        if el.LevelId == lvl.Id and (is_our_wall(el) or is_insulation(el)):
            ids.Add(el.Id)
    for el in DB.FilteredElementCollector(doc).OfClass(DB.Floor):
        if el.LevelId == lvl.Id and is_our_floor(el):
            ids.Add(el.Id)
    return ids

def elev_txt(mm):   # 6600 -> "6,600"
    return u"{:.3f}".format(mm / 1000.0).replace(u".", u",")

src_ids = on_level(src)
if mode == COPY and not src_ids.Count:
    forms.alert("На этом этаже нет наших стен/плит", exitscript=True)

levels = dict((l.Name, l) for l in DB.FilteredElementCollector(doc).OfClass(DB.Level))

# ---------- подтверждение: что будет стёрто на этажах-копиях
if mode == COPY:
    n_walls = n_floors = n_ins = 0
    touched = []
    for n in range(FIRST, LAST + 1):
        lvl = levels.get(rename_floor(src_name, n))
        if lvl is None:
            continue
        ids = on_level(lvl)
        if not ids.Count:
            continue
        touched.append(floor_prefix(n))
        for i in ids:
            el = doc.GetElement(i)
            if isinstance(el, DB.Wall):
                n_walls += 1
                n_ins += len(hosted(el))
            else:
                n_floors += 1
    if touched and not confirm(
            u"На этажах {} уже есть элементы MustTools.\n"
            u"Будут удалены и заменены копией этажа {}:\n"
            u"  стен: {}, плит: {}, окон/дверей в этих стенах: {}.\n"
            u"Ручные правки на этих этажах пропадут.\n\n"
            u"Продолжить?".format(u", ".join(touched), floor_prefix(src_num), n_walls, n_floors, n_ins),
            title=T):
        forms.alert(u"Отменено", exitscript=True)

slab_t = mustcfg.get(doc, "floor_slab_t", 200)

with QuietTransaction(doc, u"Типовые этажи"):
    mustcfg.put(doc, "storey_h", STEP)
    # 1) уровни и планы
    plans = [v for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewPlan) if not v.IsTemplate]
    targets, made = [], 0
    for n in range(FIRST, LAST + 1):
        name = rename_floor(src_name, n)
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
                vn = view.Name.replace(floor_prefix(src_num), floor_prefix(n), 1)
                if vn == view.Name:
                    vn = u"{} ({})".format(view.Name, name)
                v.Name = vn.replace(elev_txt(src.Elevation / MM), elev_txt(lvl.Elevation / MM))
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
            top, top_val = wall_top(doc, lvl, slab_t)
            ins_top, ins_val = wall_top(doc, lvl, 0)     # утеплитель — до уровня, закрывает плиту
            for eid in new_ids:
                el = doc.GetElement(eid)
                if isinstance(el, DB.Wall):
                    el.get_Parameter(DB.BuiltInParameter.WALL_BASE_CONSTRAINT).Set(lvl.Id)
                    el.get_Parameter(DB.BuiltInParameter.WALL_BASE_OFFSET).Set(0.0)
                    if is_insulation(el):
                        set_wall_top(el, ins_top, ins_val)
                    else:
                        set_wall_top(el, top, top_val)
                elif isinstance(el, DB.Floor):
                    el.get_Parameter(DB.BuiltInParameter.LEVEL_PARAM).Set(lvl.Id)
                    el.get_Parameter(DB.BuiltInParameter.FLOOR_HEIGHTABOVELEVEL_PARAM).Set(0.0)
            total += new_ids.Count

print(u"Новых уровней: {}. Этажи {}–{}. Скопировано элементов: {}".format(made, FIRST, LAST, total))
