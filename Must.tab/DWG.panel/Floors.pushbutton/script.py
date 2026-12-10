# -*- coding: utf-8 -*-
__title__ = "Перекрытие"
__doc__ = ("Плита по наружному контуру стен этажа (с вогнутыми и наклонными участками) "
           "и отверстиями под лестничные клетки и шахты лифтов")
import math
from System.Collections.Generic import List
from pyrevit import revit, DB, forms
import mustcfg
from mustlib import (MM, tname, is_our_wall, is_our_floor, is_tagged, seg_dist,
                     pick_base_type, QuietTransaction)

doc, uidoc = revit.doc, revit.uidoc
HOLES_KEY = "floor_holes_pts"     # точки внутри лестниц и шахт (координаты модели, футы)
MAX_HOLE = 60.0 / (0.3048 ** 2)   # «комната» больше 60 м² — стены не замкнулись, отверстие не режем
BRIDGE = 4600          # разрывы на одной оси до этой длины (проёмы, витражи) замыкаем, мм
SAME_LINE = 20 * MM    # стены на одной оси, если оси ближе
MIN_PART = 1.0 / (0.3048 ** 2)   # куски плиты меньше 1 м² не строим

level = doc.ActiveView.GenLevel
if level is None:
    forms.alert("Открой план этажа", exitscript=True)

walls = [w for w in DB.FilteredElementCollector(doc).OfClass(DB.Wall)
         if w.LevelId == level.Id and (is_our_wall(w) or
                                       (w.WallType.Kind == DB.WallKind.Curtain and is_tagged(w)))]
if len([w for w in walls if is_our_wall(w)]) < 2:
    forms.alert(u"На этом этаже нет стен. Сначала запусти «Стены из DWG».", exitscript=True)

# ---------- отверстия: точки внутри лестничных клеток и шахт лифтов
# В DWG нет отдельных слоёв для лестниц и лифтов, поэтому архитектор один раз кликает
# внутри каждой. Ядро на всех этажах в одном месте, точки хранятся в модели.
def pick_points():
    pts = []
    while True:
        try:
            p = uidoc.Selection.PickPoint(
                u"Клик внутри лестничной клетки или шахты лифта ({} указано). Esc — готово".format(len(pts)))
        except Exception:
            break
        pts.append([p.X, p.Y])
    return pts

saved_holes = mustcfg.get(doc, HOLES_KEY) or []
SAME = u"Отверстия в тех же местах ({} шт.)".format(len(saved_holes))
NEW = u"Указать лестницы и шахты лифтов (клик внутри каждой)"
NONE = u"Без отверстий"
choice = forms.CommandSwitchWindow.show(([SAME] if saved_holes else []) + [NEW, NONE],
                                        message=u"Отверстия под лестницы и лифты")
if not choice:
    forms.alert(u"Отменено", exitscript=True)
hole_pts = saved_holes if choice == SAME else []
if choice == NEW:
    hole_pts = pick_points()
    if not hole_pts:
        forms.alert(u"Точки не указаны — плита будет без отверстий", title=u"Перекрытие")

SLAB = int(mustcfg.ask_num(doc, "floor_slab_t", u"Толщина плиты перекрытия, мм (сверь с разрезом):",
                           200, u"Перекрытие"))

# ---------- оси стен
def unit(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    return (dx / L, dy / L), L

def at(p, d, t):
    return (p[0] + d[0] * t, p[1] + d[1] * t)

segs = []    # [a, b, половина толщины]
for w in walls:
    c = w.Location.Curve
    a, b = c.GetEndPoint(0), c.GetEndPoint(1)
    try:
        half = max(w.Width / 2, 25 * MM)     # у витража толщина может быть ~0
    except Exception:
        half = 25 * MM
    if math.hypot(b.X - a.X, b.Y - a.Y) > MM:
        segs.append(((a.X, a.Y), (b.X, b.Y), half))

# ---------- прямоугольники стен; концы у стыков удлиняем до наружной грани соседа
rects = []
for i, (a, b, h) in enumerate(segs):
    d, L = unit(a, b)
    ext = []
    for P in (a, b):
        e = 0.0
        for j, (oa, ob, oh) in enumerate(segs):
            if j != i and seg_dist(P, oa, ob) <= oh + 30 * MM:
                e = max(e, oh)
        ext.append(e)
    rects.append((at(a, d, -ext[0]), at(a, d, L + ext[1]), h))

# ---------- перемычки над разрывами (проёмы и витражи до BRIDGE)
lines = []
for a, b, h in segs:
    d, L = unit(a, b)
    if d[0] < -1e-9 or (abs(d[0]) <= 1e-9 and d[1] < 0):
        d = (-d[0], -d[1])
    g = None
    for gr in lines:
        gd, go = gr["d"], gr["o"]
        if abs(gd[0] * d[1] - gd[1] * d[0]) > 0.01:
            continue
        if abs(gd[0] * (a[1] - go[1]) - gd[1] * (a[0] - go[0])) > SAME_LINE:
            continue
        g = gr
        break
    if g is None:
        g = {"o": a, "d": d, "items": []}
        lines.append(g)
    t1 = g["d"][0] * (a[0] - g["o"][0]) + g["d"][1] * (a[1] - g["o"][1])
    t2 = g["d"][0] * (b[0] - g["o"][0]) + g["d"][1] * (b[1] - g["o"][1])
    g["items"].append((min(t1, t2), max(t1, t2), h))

bridges = 0
for g in lines:
    items = sorted(g["items"])
    end, hend = items[0][1], items[0][2]
    for t0, t1, h in items[1:]:
        gap = t0 - end
        if 0 < gap <= BRIDGE * MM:
            rects.append((at(g["o"], g["d"], end), at(g["o"], g["d"], t0), min(h, hend)))
            bridges += 1
        if t1 > end:
            end, hend = t1, h

# ---------- контур: объединение прямоугольников (Revit Boolean)
z = level.Elevation

def rect_solid(a, b, h, grow):
    d, L = unit(a, b)
    a, b, h = at(a, d, -grow), at(a, d, L + grow), h + grow
    n = (-d[1] * h, d[0] * h)
    pts = [(a[0] + n[0], a[1] + n[1]), (b[0] + n[0], b[1] + n[1]),
           (b[0] - n[0], b[1] - n[1]), (a[0] - n[0], a[1] - n[1])]
    loop = DB.CurveLoop()
    for k in range(4):
        p, q = pts[k], pts[(k + 1) % 4]
        loop.Append(DB.Line.CreateBound(DB.XYZ(p[0], p[1], z), DB.XYZ(q[0], q[1], z)))
    return DB.GeometryCreationUtilities.CreateExtrusionGeometry(
        List[DB.CurveLoop]([loop]), DB.XYZ.BasisZ, 1.0)

def union_all():
    acc, failed = None, 0
    for a, b, h in rects:
        res = None
        for grow in (0.0, 0.5 * MM, 2 * MM):    # при сбое Boolean чуть раздуваем
            try:
                piece = rect_solid(a, b, h, grow)
                res = piece if acc is None else DB.BooleanOperationsUtils.ExecuteBooleanOperation(
                    acc, piece, DB.BooleanOperationsType.Union)
                break
            except Exception:
                continue
        if res is None:
            failed += 1
        else:
            acc = res
    return acc, failed

def area(pts):
    return sum(pts[i - 1][0] * pts[i][1] - pts[i][0] * pts[i - 1][1] for i in range(len(pts))) / 2.0

def cross3(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

def simplify(poly):
    """убрать сегменты короче 5 мм и точки на одной прямой"""
    pts = list(poly)
    changed = True
    while changed and len(pts) > 3:
        changed = False
        n = len(pts)
        for i in range(n):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
            if abs(a[0] - b[0]) + abs(a[1] - b[1]) < 5 * MM or abs(cross3(a, b, c)) < 1e-6:
                del pts[i]
                changed = True
                break
    return pts

def outlines_by_union():
    solid, failed = union_all()
    if solid is None:
        raise Exception(u"объединение стен не получилось")
    if failed:
        print(u"ВНИМАНИЕ: {} стен не вошли в контур (сбой Boolean) — проверь край плиты".format(failed))
    out = []
    for f in solid.Faces:
        if not isinstance(f, DB.PlanarFace) or f.FaceNormal.Z > -0.99:
            continue
        loops = []
        for cl in f.GetEdgesAsCurveLoops():
            pts = [(c.GetEndPoint(0).X, c.GetEndPoint(0).Y) for c in cl]
            loops.append(pts)
        if not loops:
            continue
        outer = max(loops, key=lambda p: abs(area(p)))   # остальные петли — комнаты
        if abs(area(outer)) >= MIN_PART:
            rooms = [simplify(l) for l in loops if l is not outer]
            out.append((simplify(outer), rooms))
    if not out:
        raise Exception(u"не нашёл нижнюю грань")
    return out

def inside(pt, poly):
    """точка внутри многоугольника (луч вправо)"""
    x, y = pt
    res = False
    n = len(poly)
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i - 1], poly[i]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            res = not res
    return res

def holes_for(outer, rooms, pts, used):
    """комнаты (петли между стенами), в которых лежат точки"""
    holes = []
    for k, pt in enumerate(pts):
        if not inside(pt, outer):
            continue
        room = next((r for r in rooms if inside(pt, r)), None)
        if room is None:
            continue
        used.add(k)
        if abs(area(room)) > MAX_HOLE:
            print(u"ВНИМАНИЕ: точка {} попала в помещение {:.0f} м² — похоже, стены вокруг лестницы/шахты "
                  u"не замкнуты; отверстие не вырезано".format(k + 1, abs(area(room)) * 0.3048 ** 2))
            continue
        if not any(r is room for r in holes):
            holes.append(room)
    return holes

# ---------- запасной вариант: ступенчатая огибающая углов стен (старый метод)
def outlines_by_envelope():
    STEP = 30 * MM
    pts = []
    for a, b, h in segs:
        d, L = unit(a, b)
        n = (-d[1] * h, d[0] * h)
        for p in (a, b):
            for s in (1, -1):
                pts.append((round(p[0] + s * n[0], 6), round(p[1] + s * n[1], 6)))

    def chain(points, key, better):
        out = []
        for p in sorted(points, key=key):
            if not out or better(p[1], out[-1][1]):
                out.append(p)
        return out

    def stairs(c):
        res = [c[0]]
        for i in range(1, len(c)):
            res.append((c[i][0], c[i - 1][1]))
            res.append(c[i])
        return res

    up = lambda y, best: y > best + STEP
    down = lambda y, best: y < best - STEP
    TL = chain(pts, lambda p: (p[0], -p[1]), up)
    TR = chain(pts, lambda p: (-p[0], -p[1]), up)
    BR = chain(pts, lambda p: (-p[0], p[1]), down)
    BL = chain(pts, lambda p: (p[0], p[1]), down)
    return [(simplify(stairs(TL) + stairs(TR)[::-1] + stairs(BR) + stairs(BL)[::-1]), [])]

def to_loop(pts, ccw=True):
    if (area(pts) < 0) == ccw:      # наружный контур против часовой, отверстия — по часовой
        pts = pts[::-1]
    loop = DB.CurveLoop()
    for i in range(len(pts)):
        p, q = pts[i], pts[(i + 1) % len(pts)]
        loop.Append(DB.Line.CreateBound(DB.XYZ(p[0], p[1], z), DB.XYZ(q[0], q[1], z)))
    return loop

# ---------- тип плиты
ftypes = [f for f in DB.FilteredElementCollector(doc).OfClass(DB.FloorType) if not f.IsFoundationSlab]
name = u"пл_жб_t={}".format(SLAB)
ftype = next((f for f in ftypes if tname(f) == name), None)
base = None
if ftype is None:
    base = pick_base_type(doc, "floors_base_type", ftypes,
                          u"Базовый тип перекрытия для копирования (из шаблона BI)")

with QuietTransaction(doc, u"Перекрытие"):
    # удалить плиту прошлого запуска на этом уровне
    old = List[DB.ElementId]()
    for f in DB.FilteredElementCollector(doc).OfClass(DB.Floor):
        if f.LevelId == level.Id and is_our_floor(f):
            old.Add(f.Id)
    if old.Count:
        doc.Delete(old)

    if ftype is None:
        ftype = base.Duplicate(name)
        cs = DB.CompoundStructure.CreateSingleLayerCompoundStructure(
            DB.MaterialFunctionAssignment.Structure, SLAB * MM, DB.ElementId.InvalidElementId)
        cs.EndCap = DB.EndCapCondition.NoEndCap
        ftype.SetCompoundStructure(cs)

    try:
        outlines = outlines_by_union()
        method = u"по граням стен"
    except Exception as ex:
        print(u"ВНИМАНИЕ: контур по граням стен не построился ({}), беру огибающую".format(ex))
        outlines = outlines_by_envelope()
        method = u"огибающая (проверь вогнутые участки)"

    if choice == NEW:
        mustcfg.put(doc, HOLES_KEY, hole_pts)

    made, n_holes, used = 0, 0, set()
    for outer, rooms in outlines:
        holes = holes_for(outer, rooms, hole_pts, used)
        loops = List[DB.CurveLoop]()
        loops.Add(to_loop(outer))
        for h in holes:
            loops.Add(to_loop(h, ccw=False))
        try:
            DB.Floor.Create(doc, loops, ftype.Id, level.Id)
            made += 1
            n_holes += len(holes)
        except Exception as ex:
            if not holes:
                print(u"ошибка плиты: {}".format(ex))
                continue
            print(u"ошибка плиты с отверстиями ({}), строю без них".format(ex))
            loops = List[DB.CurveLoop]()
            loops.Add(to_loop(outer))
            DB.Floor.Create(doc, loops, ftype.Id, level.Id)
            made += 1
    missed = [k + 1 for k in range(len(hole_pts)) if k not in used]
    if missed:
        print(u"ВНИМАНИЕ: точки {} не попали внутрь помещения между стенами — для них отверстий нет"
              .format(u", ".join(str(k) for k in missed)))

    # стены этажа ниже, привязанные к этому уровню, — до низа плиты
    below = 0
    for w in DB.FilteredElementCollector(doc).OfClass(DB.Wall):
        if w.LevelId == level.Id or not is_our_wall(w):
            continue
        p = w.get_Parameter(DB.BuiltInParameter.WALL_HEIGHT_TYPE)
        if p is not None and p.AsElementId() == level.Id:
            w.get_Parameter(DB.BuiltInParameter.WALL_TOP_OFFSET).Set(-SLAB * MM)
            below += 1

print(u"Плита {}: {} шт., контур {}, углов: {}, перемычек над проёмами: {}, отверстий: {}".format(
    name, made, method, u", ".join(str(len(o)) for o, r in outlines), bridges, n_holes))
if below:
    print(u"Стен этажа ниже опущено до низа плиты: {}".format(below))
