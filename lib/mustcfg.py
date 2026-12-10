# -*- coding: utf-8 -*-
"""Настройки MustTools, которые хранятся в самой модели.

Настройки лежат в Extensible Storage (элемент DataStorage) как один JSON.
Поэтому их видят все, кто работает с моделью, и они не зависят от имени
локальной копии. Старые настройки из %APPDATA%\\MustTools читаются один раз
как запасной вариант, пока в модели ничего не сохранено.

Значения по умолчанию для данных проекта (таблицы ОК, ВН, двери и т. п.)
собраны в DEFAULTS. Их можно поменять для конкретной модели кнопкой
«Настройки» (выгрузить JSON, поправить, загрузить обратно).
"""
import os, io, json
from System import Guid, String
from pyrevit import DB, forms
from Autodesk.Revit.DB.ExtensibleStorage import (Schema, SchemaBuilder, Entity,
                                                 AccessLevel, DataStorage)

SCHEMA_GUID = Guid("075c7110-3ed9-45c8-8960-719bb6d66d93")
SCHEMA_NAME = "MustToolsSettings"
FIELD = "Json"

# ---------- значения по умолчанию (данные проекта BI, меняются кнопкой «Настройки»)
DEFAULTS = {
    # перекрытия
    "floor_slab_t": 200,          # толщина плиты перекрытия, мм (сверить с разрезом!)
    "storey_h": 3300,             # высота этажа, если над этажом нет уровня, мм
    # проёмы (сейчас «Проёмы» — версия из main и эти значения не читает)
    "openings_sill": 900,         # подоконник по умолчанию, мм
    "openings_windows": [         # sill: свой подоконник марки (null = общий)
        {"mark": u"ОК-1", "w": 2060, "h": 1750, "sill": None},
        {"mark": u"ОК-2", "w": 1460, "h": 1750, "sill": None},
        {"mark": u"ОК-3", "w": 675, "h": 1750, "sill": None},
        {"mark": u"ОК-4", "w": 975, "h": 1750, "sill": None},
        {"mark": u"ОК-5", "w": 850, "h": 1150, "sill": None},
        {"mark": u"ОК-6", "w": 1760, "h": 1750, "sill": None},
    ],
    "openings_door_widths": [810, 910, 1010, 1210, 1310],
    "openings_door_h": 2070,      # высота двери, мм
    "openings_door_h_thick": 2370,  # высота двери в стене толщиной от 370 мм
    # витражи
    "curtain_sill": 900,          # низ витражей высотой до 2000 мм от пола, мм
    "curtain_spec": [             # floors: "1", "2-98", "1,3,5-7"; imposts — от начала, мм
        {"floors": "1", "mark": u"ВН-1", "w": 2060, "h": 4150, "imposts": [700]},
        {"floors": "1", "mark": u"ВН-2", "w": 3230, "h": 4150, "imposts": [700, 2510]},
        {"floors": "1", "mark": u"ВН-3", "w": 3030, "h": 4150, "imposts": [700, 2310]},
        {"floors": "1", "mark": u"ВН-4", "w": 3520, "h": 4150, "imposts": [700, 2800]},
        {"floors": "1", "mark": u"ВН-9", "w": 1760, "h": 4150, "imposts": [1060]},
        {"floors": "1", "mark": u"ВВ-2", "w": 1460, "h": 4150, "imposts": []},
        {"floors": "2-98", "mark": u"ВН-5", "w": 3230, "h": 1750, "imposts": [700, 2530]},
        {"floors": "2-98", "mark": u"ВН-6", "w": 3030, "h": 1750, "imposts": [700, 2330]},
        {"floors": "2-98", "mark": u"ВН-7", "w": 3520, "h": 1750, "imposts": [700, 2820]},
        {"floors": "2-98", "mark": u"ВН-8", "w": 2855, "h": 1750, "imposts": [700, 2155]},
        {"floors": "2-98", "mark": u"ВН-11", "w": 2060, "h": 2350, "imposts": [700]},
    ],
}


# ---------- Extensible Storage
def _schema():
    s = Schema.Lookup(SCHEMA_GUID)
    if s is not None:
        return s
    b = SchemaBuilder(SCHEMA_GUID)
    b.SetSchemaName(SCHEMA_NAME)
    b.SetReadAccessLevel(AccessLevel.Public)
    b.SetWriteAccessLevel(AccessLevel.Public)
    b.SetDocumentation("MustTools settings as JSON")
    b.AddSimpleField(FIELD, String)
    return b.Finish()


def _storage(doc):
    s = _schema()
    for ds in DB.FilteredElementCollector(doc).OfClass(DataStorage):
        e = ds.GetEntity(s)
        if e is not None and e.IsValid():
            return ds, e
    return None, None


def _legacy_path(doc):
    folder = os.path.join(os.environ.get("APPDATA", u""), "MustTools")
    title = doc.Title or u"default"
    safe = u"".join(ch for ch in title if ch.isalnum() or ch in u"-_ ")
    return os.path.join(folder, safe + u".json")


def _legacy(doc):
    """Старые настройки из %APPDATA% (до переноса в модель)."""
    try:
        p = _legacy_path(doc)
        if os.path.exists(p):
            with io.open(p, encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def load(doc):
    """Только то, что сохранено (без DEFAULTS)."""
    ds, e = _storage(doc)
    if e is not None:
        txt = e.Get[String](FIELD)
        if txt:
            try:
                return json.loads(txt)
            except ValueError:
                print(u"ВНИМАНИЕ: настройки MustTools в модели повреждены, использую значения по умолчанию")
                return {}
    return _legacy(doc)


def _write(doc, txt):
    ds, e = _storage(doc)
    if ds is None:
        ds = DataStorage.Create(doc)
    e = Entity(_schema())
    e.Set[String](FIELD, txt)
    ds.SetEntity(e)


def save(doc, cfg):
    """Сохранить настройки в модель. Внутри открытой транзакции — в неё же."""
    if doc.IsReadOnly:
        print(u"Модель только для чтения: настройки не сохранены")
        return
    txt = json.dumps(cfg, ensure_ascii=False, indent=2, sort_keys=True)
    if doc.IsModifiable:
        _write(doc, txt)
        return
    t = DB.Transaction(doc, u"MustTools: настройки")
    t.Start()
    try:
        _write(doc, txt)
        t.Commit()
    except Exception:
        t.RollBack()
        raise


def get(doc, key, default=None):
    """Значение из модели, иначе из DEFAULTS, иначе default."""
    cfg = load(doc)
    if key in cfg:
        return cfg[key]
    return DEFAULTS.get(key, default)


def put(doc, key, value):
    cfg = load(doc)
    if cfg.get(key) == value:
        return
    cfg[key] = value
    save(doc, cfg)


def merged(doc):
    """DEFAULTS + сохранённое в модели (для выгрузки)."""
    out = dict(DEFAULTS)
    out.update(load(doc))
    return out


# ---------- ввод чисел с запоминанием
def _fmt(v):
    return str(int(v)) if float(v) == int(v) else str(v)


def ask_num(doc, key, prompt, default, title=u"MustTools", meters_ok=False):
    cur = get(doc, key, default)
    if cur is None:
        cur = default
    s = forms.ask_for_string(default=_fmt(cur), prompt=prompt, title=title)
    if s is None:
        forms.alert(u"Отменено", exitscript=True)
    try:
        v = float(s.replace(" ", "").replace(",", "."))
    except ValueError:
        forms.alert(u"«{}» — не число".format(s), exitscript=True)
    if meters_ok and v < 1000:
        v *= 1000          # 39.6 → 39600
    put(doc, key, v)       # пишет в модель, только если значение изменилось
    return v
