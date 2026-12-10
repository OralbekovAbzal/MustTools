# -*- coding: utf-8 -*-
__title__ = "Слои DWG"
from collections import defaultdict
from pyrevit import revit, DB, forms
from Autodesk.Revit.UI.Selection import ObjectType
from mustlib import layer_of, iter_geometry

doc, uidoc = revit.doc, revit.uidoc

ref = uidoc.Selection.PickObject(ObjectType.Element, "Выбери связанный DWG")
inst = doc.GetElement(ref)
if not isinstance(inst, DB.ImportInstance):
    forms.alert("Это не DWG", exitscript=True)

stats = defaultdict(lambda: defaultdict(int))
for obj in iter_geometry(inst.get_Geometry(DB.Options())):
    stats[layer_of(doc, obj) or u"<без слоя>"][obj.GetType().Name] += 1

for layer in sorted(stats):
    parts = u", ".join(u"{} {}".format(n, t) for t, n in stats[layer].items())
    print(u"{}: {}".format(layer, parts))
