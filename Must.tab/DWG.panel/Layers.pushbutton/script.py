# -*- coding: utf-8 -*-
__title__ = "Слои DWG"
from collections import defaultdict
from pyrevit import revit, DB, forms
from Autodesk.Revit.UI.Selection import ObjectType

doc, uidoc = revit.doc, revit.uidoc

ref = uidoc.Selection.PickObject(ObjectType.Element, "Выбери связанный DWG")
inst = doc.GetElement(ref)
if not isinstance(inst, DB.ImportInstance):
    forms.alert("Это не DWG", exitscript=True)

stats = defaultdict(lambda: defaultdict(int))

def layer_of(obj):
    gs = doc.GetElement(obj.GraphicsStyleId)
    if gs and gs.GraphicsStyleCategory:
        return gs.GraphicsStyleCategory.Name
    return "<без слоя>"

def walk(geo):
    for obj in geo:
        if isinstance(obj, DB.GeometryInstance):
            walk(obj.GetInstanceGeometry())
        else:
            stats[layer_of(obj)][obj.GetType().Name] += 1

walk(inst.get_Geometry(DB.Options()))
for layer in sorted(stats):
    parts = ", ".join("{} {}".format(n, t) for t, n in stats[layer].items())
    print("{}: {}".format(layer, parts))