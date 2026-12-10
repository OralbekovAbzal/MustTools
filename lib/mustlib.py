# -*- coding: utf-8 -*-
"""Общий код кнопок MustTools: имена типов, транзакции, предупреждения, уровни."""
import re, math
from collections import Counter
from pyrevit import DB, forms
import mustcfg

MM = 1 / 304.8
TAG = u"MustTools"                    # комментарий наших элементов
TAG_FILLER = u"MustTools:вставка"     # стены-вставки, которые ставят «Проёмы»
TAG_INS = u"MustTools:утеплитель"    # стены утеплителя
WALL_PREFIXES = (u"нс_", u"пг_", u"ст_")
PARAPET_PREFIX = u"пп_"
FLOOR_PREFIX = u"пл_"
MAX_STOREY = 6000                     # выше — считаем, что следующий уровень не этаж


# ---------- имена и признаки «наших» элементов
def tname(t):
    """Имя типа для любого ElementType."""
    if t is None:
        return u""
    p = t.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
    if p is not None and p.AsString():
        return p.AsString()
    try:
        return DB.Element.Name.__get__(t) or u""
    except Exception:
        return u""


def norm(s):
    """Латинская A -> русская А, без регистра."""
    return (s or u"").replace(u"A", u"А").strip().lower()


def comment(el):
    p = el.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    return (p.AsString() or u"") if p is not None else u""


def set_comment(el, text):
    p = el.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    if p is not None and not p.IsReadOnly:
        p.Set(text)


def is_tagged(el):
    return comment(el).startswith(TAG)


def is_filler(wall):
    return comment(wall) == TAG_FILLER


def is_insulation(wall):
    return comment(wall) == TAG_INS


def is_our_wall(wall):
    """Стены «Стен из DWG» и вставки «Проёмов»: тип нс_/пг_/ст_..._t=N."""
    n = tname(wall.WallType)
    return n.startswith(WALL_PREFIXES) and u"_t=" in n


def is_our_floor(floor):
    return tname(floor.FloorType).startswith(FLOOR_PREFIX)


def hosted(wall):
    """Окна, двери и прочие вставки в стене."""
    return list(wall.FindInserts(True, False, False, False))


# ---------- номера этажей
_NUM = re.compile(r"^\s*(-?\d+)")


def floor_no(level_or_name):
    """«02 Этаж» -> 2, «-01 Подвал» -> -1, «Кровля» -> None."""
    name = level_or_name if isinstance(level_or_name, basestring) else level_or_name.Name
    m = _NUM.match(name or u"")
    return int(m.group(1)) if m else None


def floor_prefix(n):
    """2 -> «02», -1 -> «-01»."""
    return (u"-" if n < 0 else u"") + u"{:02d}".format(abs(n))


def rename_floor(name, n):
    """«02 Этаж» + 7 -> «07 Этаж»."""
    return _NUM.sub(lambda m: m.group(0)[:m.start(1) - m.start(0)] + floor_prefix(n), name, 1)


def parse_floors(text):
    """«1», «2-98», «1,3,5-7» -> список номеров."""
    out = []
    for part in (text or u"").replace(u" ", u"").split(u","):
        if not part:
            continue
        m = re.match(r"^(-?\d+)-(-?\d+)$", part)
        if m:
            out += range(int(m.group(1)), int(m.group(2)) + 1)
        else:
            out.append(int(part))
    return out


# ---------- уровни и высота стен
def levels_sorted(doc):
    return sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=lambda l: l.Elevation)


def wall_top(doc, level, slab_mm, storey_mm=None):
    """Верх стены — низ плиты следующего этажа.

    Возвращает (уровень, смещение) или (None, высота), если над этажом нет уровня
    ближе MAX_STOREY (например, сразу «99 Чердак»).
    """
    above = next((l for l in levels_sorted(doc) if l.Elevation > level.Elevation + 0.01), None)
    if above is not None and above.Elevation - level.Elevation <= MAX_STOREY * MM + 1e-6:
        return above, -slab_mm * MM
    if storey_mm is None:
        storey_mm = mustcfg.get(doc, "storey_h", 3300)
    if above is not None:
        print(u"ВНИМАНИЕ: над «{}» следующий уровень «{}» выше {} мм — стены высотой {} мм без привязки"
              .format(level.Name, above.Name, MAX_STOREY, int(storey_mm - slab_mm)))
    return None, (storey_mm - slab_mm) * MM


def set_wall_top(wall, top, value):
    """value — смещение от top или высота, если top is None."""
    if top is not None:
        wall.get_Parameter(DB.BuiltInParameter.WALL_HEIGHT_TYPE).Set(top.Id)
        wall.get_Parameter(DB.BuiltInParameter.WALL_TOP_OFFSET).Set(value)
    else:
        wall.get_Parameter(DB.BuiltInParameter.WALL_HEIGHT_TYPE).Set(DB.ElementId.InvalidElementId)
        wall.get_Parameter(DB.BuiltInParameter.WALL_USER_HEIGHT_PARAM).Set(value)


# ---------- DWG
def layer_of(doc, obj):
    gs = doc.GetElement(obj.GraphicsStyleId)
    if gs is not None and gs.GraphicsStyleCategory is not None:
        return gs.GraphicsStyleCategory.Name
    return u""


def iter_geometry(geo):
    """Все объекты геометрии, с раскрытием вложенных блоков."""
    for g in geo:
        if isinstance(g, DB.GeometryInstance):
            for x in iter_geometry(g.GetInstanceGeometry()):
                yield x
        else:
            yield g


# ---------- 2D-геометрия
def seg_dist(p, a, b):
    """Расстояние от точки p до отрезка ab (кортежи x, y)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = dx * dx + dy * dy
    if L < 1e-12:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def subtract_intervals(lo, hi, cuts, min_len):
    """[lo, hi] минус интервалы cuts -> куски длиннее min_len."""
    pieces = [(lo, hi)]
    for c0, c1 in cuts:
        nxt = []
        for a, b in pieces:
            if c1 <= a or c0 >= b:
                nxt.append((a, b))
                continue
            if c0 > a:
                nxt.append((a, c0))
            if c1 < b:
                nxt.append((c1, b))
        pieces = nxt
    return [(a, b) for a, b in pieces if b - a >= min_len]


def collinear_cuts(s, e, lines, tol):
    """Интервалы (в длинах от s) отрезка s-e, занятые лежащими на той же оси lines."""
    d = (e[0] - s[0], e[1] - s[1])
    L = math.hypot(d[0], d[1])
    if L < 1e-9:
        return []
    d = (d[0] / L, d[1] / L)
    cuts = []
    for a, b in lines:
        od = (b[0] - a[0], b[1] - a[1])
        oL = math.hypot(od[0], od[1])
        if oL < 1e-9 or abs(d[0] * od[1] - d[1] * od[0]) / oL > 0.02:
            continue
        if abs(d[0] * (a[1] - s[1]) - d[1] * (a[0] - s[0])) > tol:
            continue
        t1 = d[0] * (a[0] - s[0]) + d[1] * (a[1] - s[1])
        t2 = d[0] * (b[0] - s[0]) + d[1] * (b[1] - s[1])
        cuts.append((min(t1, t2), max(t1, t2)))
    return cuts


# ---------- диалоги
def confirm(msg, title=u"MustTools"):
    return bool(forms.alert(msg, title=title, yes=True, no=True))


def pick_base_type(doc, key, candidates, title):
    """Базовый тип для копирования: имя хранится в настройках модели.

    Если типа с сохранённым именем нет — спрашиваем один раз и запоминаем.
    """
    by_name = {}
    for t in candidates:
        by_name.setdefault(tname(t), t)
    if not by_name:
        return None
    name = mustcfg.get(doc, key)
    if name in by_name:
        return by_name[name]
    if len(by_name) == 1:
        name = list(by_name)[0]
    else:
        name = forms.SelectFromList.show(sorted(by_name), title=title, button_name=u"Выбрать")
        if not name:
            forms.alert(u"Отменено", exitscript=True)
    mustcfg.put(doc, key, name)
    print(u"Базовый тип ({}): {}".format(key, name))
    return by_name[name]


# ---------- предупреждения Revit
class Quiet(DB.IFailuresPreprocessor):
    """Не показывает окна Revit во время работы, но всё запоминает.

    Предупреждения удаляются, ошибки с вариантами решаются по умолчанию.
    В конце report() печатает список, чтобы ничего не потерялось.
    """
    def __init__(self):
        self.warnings = Counter()
        self.resolved = Counter()

    def PreprocessFailures(self, fa):
        result = DB.FailureProcessingResult.Continue
        for f in fa.GetFailureMessages():
            try:
                text = f.GetDescriptionText()
                n = f.GetFailingElementIds().Count
            except Exception:
                text, n = u"(без описания)", 0
            key = u"{} (элементов: {})".format(text, n) if n else text
            if f.GetSeverity() == DB.FailureSeverity.Warning:
                self.warnings[key] += 1
                fa.DeleteWarning(f)
            elif f.HasResolutions():
                self.resolved[key] += 1
                fa.ResolveFailure(f)
                result = DB.FailureProcessingResult.ProceedWithCommit
        return result

    def report(self):
        if not self.warnings and not self.resolved:
            print(u"Предупреждений Revit нет")
            return
        if self.warnings:
            print(u"Предупреждения Revit ({}), скрыты во время работы — проверь:"
                  .format(sum(self.warnings.values())))
            for text, n in self.warnings.most_common():
                print(u"  {} × {}".format(n, text))
        if self.resolved:
            print(u"Ошибки Revit ({}), исправлены вариантом по умолчанию — проверь:"
                  .format(sum(self.resolved.values())))
            for text, n in self.resolved.most_common():
                print(u"  {} × {}".format(n, text))


class QuietTransaction(object):
    """with QuietTransaction(doc, u"Имя"): ... — одна транзакция (один Ctrl+Z),
    в конце печатает подавленные предупреждения. При исключении — откат."""
    def __init__(self, doc, name):
        self.quiet = Quiet()
        self.tx = DB.Transaction(doc, name)
        o = self.tx.GetFailureHandlingOptions()
        o.SetFailuresPreprocessor(self.quiet)
        self.tx.SetFailureHandlingOptions(o)

    def __enter__(self):
        self.tx.Start()
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            status = self.tx.Commit()
            self.quiet.report()
            if status != DB.TransactionStatus.Committed:
                print(u"ВНИМАНИЕ: транзакция не сохранена ({})".format(status))
        elif self.tx.HasStarted() and not self.tx.HasEnded():
            self.tx.RollBack()
        return False
