# -*- coding: utf-8 -*-
__title__ = u"Настройки"
__doc__ = u"Настройки MustTools в этой модели: посмотреть, выгрузить в JSON, загрузить из JSON"
import io, json
from pyrevit import revit, forms
import mustcfg
from mustlib import confirm

doc = revit.doc
SHOW = u"Показать"
EXPORT = u"Выгрузить в JSON (вместе со значениями по умолчанию)"
IMPORT = u"Загрузить из JSON"
RESET = u"Сбросить значения к умолчанию"

def dump(cfg):
    return json.dumps(cfg, ensure_ascii=False, indent=2, sort_keys=True)

mode = forms.CommandSwitchWindow.show([SHOW, EXPORT, IMPORT, RESET],
                                      message=u"Настройки MustTools хранятся в модели")
if not mode:
    forms.alert(u"Отменено", exitscript=True)

if mode == SHOW:
    saved = mustcfg.load(doc)
    print(u"Сохранено в модели: {}".format(u", ".join(sorted(saved)) or u"ничего"))
    print(dump(mustcfg.merged(doc)))

elif mode == EXPORT:
    safe = u"".join(ch for ch in (doc.Title or u"model") if ch.isalnum() or ch in u"-_ ")
    path = forms.save_file(file_ext="json", default_name=u"MustTools_" + safe)
    if path:
        with io.open(path, "w", encoding="utf-8") as f:
            f.write(unicode(dump(mustcfg.merged(doc))))
        print(u"Выгружено: {}".format(path))

elif mode == IMPORT:
    path = forms.pick_file(file_ext="json")
    if not path:
        forms.alert(u"Отменено", exitscript=True)
    try:
        with io.open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as ex:
        forms.alert(u"Не смог прочитать JSON:\n{}".format(ex), exitscript=True)
    if not isinstance(data, dict):
        forms.alert(u"В файле должен быть объект { ... }", exitscript=True)
    known = set(mustcfg.DEFAULTS) | set(mustcfg.load(doc))
    unknown = sorted(k for k in data if k not in known)
    msg = u"Загрузить {} настроек в модель «{}»?".format(len(data), doc.Title)
    if unknown:
        msg += u"\n\nНезнакомые ключи (тоже сохранятся): " + u", ".join(unknown)
    if confirm(msg, title=u"Настройки"):
        cfg = mustcfg.load(doc)
        cfg.update(data)
        mustcfg.save(doc, cfg)
        print(u"Загружено из {}".format(path))

elif mode == RESET:
    saved = mustcfg.load(doc)
    keys = sorted(k for k in saved if k in mustcfg.DEFAULTS)
    if not keys:
        forms.alert(u"Все значения и так по умолчанию", exitscript=True)
    picked = forms.SelectFromList.show(keys, title=u"Какие сбросить?", multiselect=True,
                                       button_name=u"Сбросить")
    if picked:
        for k in picked:
            saved.pop(k, None)
        mustcfg.save(doc, saved)
        print(u"Сброшено: {}".format(u", ".join(picked)))
