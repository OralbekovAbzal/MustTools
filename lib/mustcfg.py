# -*- coding: utf-8 -*-
import os, io, json
from pyrevit import forms

def _path(doc):
    folder = os.path.join(os.environ["APPDATA"], "MustTools")
    if not os.path.isdir(folder):
        os.makedirs(folder)
    title = doc.Title or u"default"
    safe = u"".join(ch for ch in title if ch.isalnum() or ch in u"-_ ")
    return os.path.join(folder, safe + u".json")

def load(doc):
    p = _path(doc)
    if not os.path.exists(p):
        return {}
    with io.open(p, encoding="utf-8") as f:
        return json.load(f)

def save(doc, cfg):
    with io.open(_path(doc), "w", encoding="utf-8") as f:
        f.write(unicode(json.dumps(cfg, indent=2)))

def _fmt(v):
    return str(int(v)) if float(v) == int(v) else str(v)

def ask_num(doc, key, prompt, default, title=u"MustTools", meters_ok=False):
    cfg = load(doc)
    s = forms.ask_for_string(default=_fmt(cfg.get(key, default)), prompt=prompt, title=title)
    if s is None:
        forms.alert(u"Отменено", exitscript=True)
    v = float(s.replace(" ", "").replace(",", "."))
    if meters_ok and v < 1000:
        v *= 1000          # 39.6 → 39600
    cfg[key] = v
    save(doc, cfg)
    return v