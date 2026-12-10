# -*- coding: utf-8 -*-
__title__ = "Стены из DWG"
__doc__ = "Кликни по DWG, отметь слои стен — стены построятся автоматически"
import os, io, json, math
from collections import defaultdict, Counter
from System.Collections.Generic import List
from pyrevit import revit, DB, forms
from Autodesk.Revit.UI.Selection import ObjectType
import mustcfg
from mustlib import (MM, norm, tname, layer_of, is_our_wall, is_filler, hosted, confirm,
                     pick_base_type, wall_top, set_wall_top, subtract_intervals,
                     collinear_cuts, WALL_PREFIXES, QuietTransaction)

doc, uidoc = revit.doc, revit.uidoc
BRICK = (120, 250, 380, 510, 640)
CFG_KEY = "walls_layers"
LEGACY_CONFIG = os.path.join(os.path.dirname(__file__), "layers.json")  # старый формат
MIN_SEG = 80 * MM
TOL = 20 * MM

def guess(name):
    """настройки нового слоя по его названию: [префикс, мин, макс, кирпич?]"""
    n = norm(name)
    if u"несущ" in n:
        return [u"нс_кирпич", 200, 650, True]
    if u"кирп" in n:
        return [u"пг_кирпич", 100, 260, True]
    if u"гвл" in n:
        return [u"пг_гвл", 60, 200, False]
    if u"перегор" in n:
        return [u"пг", 60, 200, False]
    return [u"ст", 60, 650, False]

# ---------- конфиг слоёв: хранится в модели (раньше — layers.json в папке кнопки)
cfg = mustcfg.get(doc, CFG_KEY)
if not cfg and os.path.exists(LEGACY_CONFIG):
    with io.open(LEGACY_CONFIG, encoding="utf-8") as f:
        cfg = json.load(f)
    print(u"Настройки слоёв перенесены из layers.json в модель")
cfg = cfg or {}
cfg.setdefault("selected", [])
cfg.setdefault("settings", {})

# ---------- уровень и DWG
level = doc.ActiveView.GenLevel
if level is None:
    forms.alert("Открой план этажа", exitscript=True)
ref = uidoc.Selection.PickObject(ObjectType.Element, "Выбери связанный DWG")
inst = doc.GetElement(ref)
if not isinstance(inst, DB.ImportInstance):
    forms.alert("Это не DWG", exitscript=True)

# ---------- все отрезки DWG по слоям
raw = defaultdict(list)

def add(layer, a, b):
    dx, dy = b.X - a.X, b.Y - a.Y
    L = math.hypot(dx, dy)
    if L >= MIN_SEG:
        raw[layer].append(((a.X, a.Y), (dx / L, dy / L), L))

def walk(geo):
    for obj in geo:
        if isinstance(obj, DB.GeometryInstance):
            walk(obj.GetInstanceGeometry())
        elif isinstance(obj, DB.PolyLine):
            pts = obj.GetCoordinates()
            lay = layer_of(doc, obj)
            for k in range(pts.Count - 1):
                add(lay, pts[k], pts[k + 1])
        elif isinstance(obj, DB.Line):
            add(layer_of(doc, obj), obj.GetEndPoint(0), obj.GetEndPoint(1))

walk(inst.get_Geometry(DB.Options()))

# ---------- окно выбора слоёв
names = sorted(n for n in raw if n)
was = set(norm(s) for s in cfg["selected"])
if not was:
    was = set(norm(n) for n in names if u"несущ" in norm(n) or u"перегор" in norm(n))
items = [forms.TemplateListItem(n, checked=(norm(n) in was)) for n in names]
picked = forms.SelectFromList.show(items, title=u"Какие слои — стены?",
                                   multiselect=True, button_name=u"Построить стены")
if not picked:
    forms.alert("Слои не выбраны", exitscript=True)
picked = [p.unwrap() if hasattr(p, "unwrap") else p for p in picked]

settings_n = dict((norm(k), v) for k, v in cfg["settings"].items())
for n in picked:
    if norm(n) not in settings_n:
        cfg["settings"][n] = guess(n)
        settings_n[norm(n)] = cfg["settings"][n]
cfg["selected"] = picked

segs = defaultdict(list)
for n in picked:
    prefix, tmin, tmax, brick = settings_n[norm(n)]
    if not prefix.startswith(WALL_PREFIXES) and not (prefix + u"_").startswith(WALL_PREFIXES):
        prefix = u"ст_" + prefix     # иначе другие кнопки не узнают наши стены
    segs[(prefix, tmin, tmax, BRICK if brick else None)].extend(raw[n])

# ---------- геометрия
def cross(a, b): return a[0] * b[1] - a[1] * b[0]
def dot(a, b): return a[0] * b[0] + a[1] * b[1]
def sub(a, b): return (a[0] - b[0], a[1] - b[1])
def at(p, d, t): return (p[0] + d[0] * t, p[1] + d[1] * t)
def unit(s, e):
    d = sub(e, s); L = math.hypot(d[0], d[1])
    return (d[0] / L, d[1] / L), L

def thickness(t_mm, std):
    if std:
        s = min(std, key=lambda x: abs(x - t_mm))
        if abs(s - t_mm) <= 20:
            return s, True
    return int(round(t_mm / 10.0)) * 10, False

def centerlines(ss, tmin, tmax, std):
    cand, best = [], [1e9] * len(ss)
    for i in range(len(ss)):
        pi, di, Li = ss[i]
        for j in range(i + 1, len(ss)):
            pj, dj, Lj = ss[j]
            if abs(cross(di, dj)) > 0.02:
                continue
            v = sub(pj, pi)
            dist = cross(di, v)
            t = abs(dist)
            if t < tmin * MM or t > tmax * MM:
                continue
            thk, is_std = thickness(t / MM, std)
            t1 = dot(di, v)
            t2 = dot(di, sub(at(pj, dj, Lj), pi))
            a, b = max(0.0, min(t1, t2)), min(Li, max(t1, t2))
            if is_std:
                need = 100 * MM
            elif tmax <= 200:
                need = 50 * MM
            else:
                need = max(t, 200 * MM)
            if b - a < need:
                continue
            cand.append((i, j, t, a, b, dist, thk))
            best[i] = min(best[i], t); best[j] = min(best[j], t)
    out = []
    for i, j, t, a, b, dist, thk in cand:
        if t > best[i] + 5 * MM and t > best[j] + 5 * MM:
            continue
        pi, di, Li = ss[i]
        n = (-di[1], di[0])
        out.append([at(at(pi, di, a), n, dist / 2), at(at(pi, di, b), n, dist / 2), thk])
    return out

def try_merge(c1, c2):
    if c1[2] != c2[2]:
        return None
    d, L = unit(c1[0], c1[1]); d2, _ = unit(c2[0], c2[1])
    if abs(cross(d, d2)) > 0.02 or abs(cross(d, sub(c2[0], c1[0]))) > TOL:
        return None
    t1, t2 = dot(d, sub(c2[0], c1[0])), dot(d, sub(c2[1], c1[0]))
    lo, hi = min(t1, t2), max(t1, t2)
    if hi < -TOL or lo > L + TOL:
        return None
    return [at(c1[0], d, min(0.0, lo)), at(c1[0], d, max(L, hi)), c1[2]]

def merge(cls):
    i = 0
    while i < len(cls):
        j, merged = i + 1, False
        while j < len(cls):
            m = try_merge(cls[i], cls[j])
            if m:
                cls[i] = m; del cls[j]; merged = True
            else:
                j += 1
        if not merged:
            i += 1
    return cls

def extend(cls):
    res = []
    for c in cls:
        s, e, thk = c
        d, L = unit(s, e)
        ends = [s, e]
        for k, (P, u) in enumerate(((s, (-d[0], -d[1])), (e, d))):
            best = None
            for o in cls:
                if o is c:
                    continue
                od, oL = unit(o[0], o[1])
                den = cross(u, od)
                if abs(den) < 0.5:
                    continue
                w = sub(o[0], P)
                sd, r = cross(w, od) / den, cross(w, u) / den
                lim = o[2] * MM / 2 + 30 * MM
                rt = thk * MM / 2 + 30 * MM
                if -MM <= sd <= lim and -rt <= r <= oL + rt:
                    if best is None or sd < best:
                        best = sd
            if best is not None and best > 0:
                ends[k] = at(P, u, best)
        res.append([ends[0], ends[1], thk])
    return res

# ---------- типы стен
wtypes = dict((tname(w), w) for w in DB.FilteredElementCollector(doc).OfClass(DB.WallType))
_base = []

def base_type():
    """спрашиваем, только когда нужно создать новый тип"""
    if not _base:
        _base.append(pick_base_type(doc, "walls_base_type",
                                    [w for w in wtypes.values() if w.Kind == DB.WallKind.Basic],
                                    u"Базовый тип для новых типов стен (лучше простой, без BI_наименования)"))
    return _base[0]

def get_type(prefix, thk):
    name = u"{}_t={}".format(prefix, thk)
    if name not in wtypes:
        nt = base_type().Duplicate(name)
        nt.SetCompoundStructure(DB.CompoundStructure.CreateSingleLayerCompoundStructure(
            DB.MaterialFunctionAssignment.Structure, thk * MM, DB.ElementId.InvalidElementId))
        wtypes[name] = nt
    return wtypes[name].Id

z = level.Elevation
slab_t = mustcfg.get(doc, "floor_slab_t", 200)
top, top_val = wall_top(doc, level, slab_t)

# ---------- что удалить: только наши стены прошлого запуска без проёмов
old, kept = List[DB.ElementId](), []
for w in DB.FilteredElementCollector(doc).OfClass(DB.Wall):
    if w.LevelId != level.Id or not is_our_wall(w):
        continue
    if is_filler(w) or hosted(w):
        kept.append(w)          # вставки «Проёмов» и стены с окнами/дверями не трогаем
    else:
        old.Add(w.Id)

if old.Count and not confirm(
        u"Этаж «{}»: будет удалено стен прошлого запуска: {}.\n"
        u"Стены с окнами/дверями и вставки «Проёмов» ({} шт.) останутся.\n\n"
        u"Продолжить?".format(level.Name, old.Count, len(kept)), title=u"Стены из DWG"):
    forms.alert(u"Отменено", exitscript=True)

kept_lines = []
for w in kept:
    c = w.Location.Curve
    a, b = c.GetEndPoint(0), c.GetEndPoint(1)
    kept_lines.append(((a.X, a.Y), (b.X, b.Y)))

def free_parts(s, e):
    """Куски оси s-e, не занятые оставленными стенами."""
    if not kept_lines:
        return [(s, e)]
    d, L = unit(s, e)
    cuts = collinear_cuts(s, e, kept_lines, TOL)
    return [(at(s, d, a), at(s, d, b)) for a, b in subtract_intervals(0.0, L, cuts, 50 * MM)]

with QuietTransaction(doc, u"Стены из DWG"):
    mustcfg.put(doc, CFG_KEY, cfg)      # в ту же транзакцию: один Ctrl+Z
    if old.Count:
        doc.Delete(old)
    print(u"Удалено старых стен: {}, оставлено с проёмами: {}".format(old.Count, len(kept)))

    errors = 0
    for (prefix, tmin, tmax, std), ss in segs.items():
        stat = Counter()
        for s0, e0, thk in extend(merge(centerlines(ss, tmin, tmax, std))):
            for s, e in free_parts(s0, e0):
                if math.hypot(e[0] - s[0], e[1] - s[1]) < 50 * MM:
                    continue
                try:
                    line = DB.Line.CreateBound(DB.XYZ(s[0], s[1], z), DB.XYZ(e[0], e[1], z))
                    w = DB.Wall.Create(doc, line, get_type(prefix, thk), level.Id, 3000 * MM, 0.0, False, False)
                    set_wall_top(w, top, top_val)
                    stat[thk] += 1
                except Exception as ex:
                    errors += 1
                    print(u"ошибка: {}".format(ex))
        print(u"{}: {} отрезков -> {}".format(prefix, len(ss),
              u", ".join(u"t={} x{}".format(k, n) for k, n in sorted(stat.items()))))
    print(u"Верх стен: {}".format(
        u"уровень «{}» минус плита {} мм".format(top.Name, int(slab_t)) if top
        else u"высота {} мм".format(int(round(top_val / MM)))))
print(u"Готово. Ошибок: {}".format(errors))
