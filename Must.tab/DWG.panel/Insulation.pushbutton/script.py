# -*- coding: utf-8 -*-
__title__ = "Утеплитель"
__doc__ = ("Утеплитель наружных стен по слою DWG (АР_утеплитель): стены от уровня до уровня, "
           "сплошные над окнами, с отверстиями под окна, двери и витражи. "
           "Запускать после «Проёмов» и «Витражей».")
import math
from collections import Counter
from System.Collections.Generic import List
from pyrevit import revit, DB, forms
from Autodesk.Revit.UI.Selection import ObjectType
import mustcfg
import dwgwalls as gw
from mustlib import (MM, norm, tname, layer_of, set_comment, is_insulation, TAG_INS, confirm,
                     pick_base_type, wall_top, set_wall_top, QuietTransaction)

doc, uidoc = revit.doc, revit.uidoc
T = u"Утеплитель"
LAYER_KEY = "ins_layer"
BRIDGE = 4000          # разрыв утеплителя до этой длины замыкаем, если в нём окно/дверь/витраж, мм
NEAR = 700             # окно/дверь не дальше этого от оси утеплителя, мм
MIN_WALL = 300         # куски короче — мусор чертежа, мм

# ---------- уровень и DWG
level = doc.ActiveView.GenLevel
if level is None:
    forms.alert(u"Открой план этажа", exitscript=True)
ref = uidoc.Selection.PickObject(ObjectType.Element, u"Выбери связанный DWG")
inst = doc.GetElement(ref)
if not isinstance(inst, DB.ImportInstance):
    forms.alert(u"Это не DWG", exitscript=True)

raw = {}

def add(layer, a, b):
    dx, dy = b.X - a.X, b.Y - a.Y
    L = math.hypot(dx, dy)
    if L >= 80 * MM:
        raw.setdefault(layer, []).append(((a.X, a.Y), (dx / L, dy / L), L))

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

# ---------- слой утеплителя
names = sorted(n for n in raw if n)
saved = mustcfg.get(doc, LAYER_KEY)
guess = [n for n in names if u"утепл" in norm(n)]
first = [saved] if saved in names else guess[:1]
layer = forms.SelectFromList.show(first + [n for n in names if n not in first],
                                  title=u"Слой утеплителя в DWG (обычно «АР_утеплитель»)",
                                  button_name=u"Выбрать")
if not layer:
    forms.alert(u"Отменено", exitscript=True)

axes = gw.centerlines(raw.get(layer, []), 60, 200, None)
if not axes:
    forms.alert(u"На слое «{}» нет пар параллельных линий 60–200 мм".format(layer), exitscript=True)

# ---------- окна, двери, витражи этажа: где резать утеплитель
def wall_dir(w):
    c = w.Location.Curve if isinstance(w, DB.Wall) and w.Location else None
    if not isinstance(c, DB.Line):
        return None
    d = c.Direction
    return (d.X, d.Y)

boxes = []      # (min XYZ, max XYZ, центр (x, y), направление стены)
for cat in (DB.BuiltInCategory.OST_Windows, DB.BuiltInCategory.OST_Doors):
    for fi in DB.FilteredElementCollector(doc).OfCategory(cat).WhereElementIsNotElementType():
        if fi.LevelId == level.Id:
            boxes.append([fi, wall_dir(getattr(fi, "Host", None))])
for w in DB.FilteredElementCollector(doc).OfClass(DB.Wall):
    if w.LevelId == level.Id and w.WallType.Kind == DB.WallKind.Curtain:
        boxes.append([w, wall_dir(w)])
boxes = [(bb.Min, bb.Max, ((bb.Min.X + bb.Max.X) / 2, (bb.Min.Y + bb.Max.Y) / 2), d)
         for el, d in boxes if d is not None
         for bb in [el.get_BoundingBox(None)] if bb is not None]

def facing(d, c, s, bd):
    """проём в стене, параллельной утеплителю, и рядом с его осью"""
    return abs(gw.cross(d, bd)) <= 0.02 and abs(gw.cross(d, gw.sub(c, s))) <= NEAR * MM

def hole_between(a, b):
    """есть ли окно/дверь/витраж в разрыве a-b"""
    d, L = gw.unit(a, b)
    for mn, mx, c, bd in boxes:
        t = gw.dot(d, gw.sub(c, a))
        if -50 * MM <= t <= L + 50 * MM and facing(d, c, a, bd):
            return True
    return False

def long_enough(cls):
    return [c for c in cls if gw.unit(c[0], c[1])[1] >= MIN_WALL * MM]

axes = long_enough(gw.merge(axes))                          # стыки; обрывки чертежа — прочь
axes = gw.bridge(axes, BRIDGE * MM, hole_between)           # через окна, двери, витражи
axes = long_enough(gw.extend(axes))

# ---------- тип стены утеплителя: из шаблона, толщина — по DWG
wtypes = dict((tname(w), w) for w in DB.FilteredElementCollector(doc).OfClass(DB.WallType)
              if w.Kind == DB.WallKind.Basic)
cands = [w for n, w in wtypes.items() if u"утепл" in norm(n)] or list(wtypes.values())
_base = []

def base_type():
    if not _base:
        _base.append(pick_base_type(doc, "ins_base_type", cands,
                                    u"Тип утеплителя из шаблона (толщина подгонится под DWG)"))
    return _base[0]

def get_type(thk):
    b = base_type()
    if abs(b.Width / MM - thk) < 1:
        return b.Id
    name = u"{}_t={}".format(tname(b), thk)
    if name not in wtypes:
        nt = b.Duplicate(name)
        cs = b.GetCompoundStructure()
        if cs is not None and cs.LayerCount == 1:
            cs.SetLayerWidth(0, thk * MM)
        else:
            mat = DB.ElementId.InvalidElementId
            if cs is not None:
                for lay in cs.GetLayers():
                    if lay.Function == DB.MaterialFunctionAssignment.Insulation:
                        mat = lay.MaterialId
                        break
            cs = DB.CompoundStructure.CreateSingleLayerCompoundStructure(
                DB.MaterialFunctionAssignment.Insulation, thk * MM, mat)
        nt.SetCompoundStructure(cs)
        wtypes[name] = nt
    return wtypes[name].Id

# ---------- прошлый запуск
old = List[DB.ElementId]([w.Id for w in DB.FilteredElementCollector(doc).OfClass(DB.Wall)
                          if w.LevelId == level.Id and is_insulation(w)])
if old.Count and not confirm(u"Этаж «{}»: утеплитель прошлого запуска ({} стен) будет заменён.\n\n"
                             u"Продолжить?".format(level.Name, old.Count), title=T):
    forms.alert(u"Отменено", exitscript=True)

if not boxes:
    print(u"ВНИМАНИЕ: на этаже нет окон, дверей и витражей — утеплитель пойдёт с разрывами, как в DWG. "
          u"Обычно сначала запускают «Проёмы» и «Витражи».")

z = level.Elevation
top, top_val = wall_top(doc, level, 0)      # от уровня до уровня: закрывает торец плиты
stat = Counter()
with QuietTransaction(doc, T):
    mustcfg.put(doc, LAYER_KEY, layer)
    if old.Count:
        doc.Delete(old)
    made = []
    for s, e, thk in axes:
        try:
            line = DB.Line.CreateBound(DB.XYZ(s[0], s[1], z), DB.XYZ(e[0], e[1], z))
            w = DB.Wall.Create(doc, line, get_type(thk), level.Id, 3000 * MM, 0.0, False, False)
            set_wall_top(w, top, top_val)
            set_comment(w, TAG_INS)
            made.append((w, s, e, thk))
            stat[thk] += 1
        except Exception as ex:
            print(u"ошибка стены: {}".format(ex))
    doc.Regenerate()

    # отверстия под окна, двери, витражи
    cut = 0
    for w, s, e, thk in made:
        d, L = gw.unit(s, e)
        bb = w.get_BoundingBox(None)
        zb, zt = bb.Min.Z, bb.Max.Z
        for mn, mx, c, bd in boxes:
            if not facing(d, c, s, bd):
                continue
            ts = [gw.dot(d, gw.sub((x, y), s)) for x in (mn.X, mx.X) for y in (mn.Y, mx.Y)]
            t0, t1 = max(min(ts), 0.0), min(max(ts), L)
            z0, z1 = max(mn.Z, zb), min(mx.Z, zt)
            if t1 - t0 < 50 * MM or z1 - z0 < 50 * MM:
                continue
            p0, p1 = gw.at(s, d, t0), gw.at(s, d, t1)
            try:
                doc.Create.NewOpening(w, DB.XYZ(p0[0], p0[1], z0), DB.XYZ(p1[0], p1[1], z1))
                cut += 1
            except Exception as ex:
                stat[u"ошибок отверстий"] += 1
                print(u"отверстие не вырезано: {}".format(ex))

print(u"Слой «{}»: стен утеплителя {} ({}), общая длина {:.1f} м".format(
    layer, len(made), u", ".join(u"t={} x{}".format(k, n) for k, n in sorted(stat.items())
                                if not isinstance(k, basestring)),
    sum(gw.unit(s, e)[1] for _, s, e, _ in made) / MM / 1000.0))
print(u"Отверстий под окна/двери/витражи: {} (окон, дверей и витражей на этаже: {})".format(cut, len(boxes)))
if stat[u"ошибок отверстий"]:
    print(u"Отверстий с ошибкой: {}".format(stat[u"ошибок отверстий"]))
print(u"Верх: {}".format(u"уровень «{}»".format(top.Name) if top
                         else u"высота {} мм".format(int(round(top_val / MM)))))
