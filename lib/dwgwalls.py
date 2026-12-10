# -*- coding: utf-8 -*-
"""Оси стен по парам параллельных линий DWG. Чистая 2D-геометрия (без Revit API).

Отрезок DWG: ((x, y), (dx, dy) — единичный, длина). Ось: [(x, y), (x, y), толщина_мм].
Те же правила, что в «Стенах из DWG».
"""
import math

MM = 1 / 304.8
TOL = 20 * MM


def cross(a, b): return a[0] * b[1] - a[1] * b[0]
def dot(a, b): return a[0] * b[0] + a[1] * b[1]
def sub(a, b): return (a[0] - b[0], a[1] - b[1])
def at(p, d, t): return (p[0] + d[0] * t, p[1] + d[1] * t)


def unit(s, e):
    d = sub(e, s)
    L = math.hypot(d[0], d[1])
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
            best[i] = min(best[i], t)
            best[j] = min(best[j], t)
    out = []
    for i, j, t, a, b, dist, thk in cand:
        if t > best[i] + 5 * MM and t > best[j] + 5 * MM:
            continue
        pi, di, Li = ss[i]
        n = (-di[1], di[0])
        out.append([at(at(pi, di, a), n, dist / 2), at(at(pi, di, b), n, dist / 2), thk])
    return out


def try_merge(c1, c2):
    """Две оси на одной линии одной толщины, с перекрытием или стыком до TOL -> одна."""
    if c1[2] != c2[2]:
        return None
    d, L = unit(c1[0], c1[1])
    d2, _ = unit(c2[0], c2[1])
    if abs(cross(d, d2)) > 0.02 or abs(cross(d, sub(c2[0], c1[0]))) > TOL:
        return None
    t1, t2 = dot(d, sub(c2[0], c1[0])), dot(d, sub(c2[1], c1[0]))
    lo, hi = min(t1, t2), max(t1, t2)
    if hi < -TOL or lo > L + TOL:
        return None
    return [at(c1[0], d, min(0.0, lo)), at(c1[0], d, max(L, hi)), c1[2]]


def merge(cls):
    cls = list(cls)
    i = 0
    while i < len(cls):
        j, merged = i + 1, False
        while j < len(cls):
            m = try_merge(cls[i], cls[j])
            if m:
                cls[i] = m
                del cls[j]
                merged = True
            else:
                j += 1
        if not merged:
            i += 1
    return cls


def bridge(cls, max_gap, gap_ok):
    """Соседние куски одной линии (одной толщины) соединяются через разрыв до max_gap,
    если gap_ok(a, b) — например, в разрыве окно. Только соседние: выступы не перескакиваем."""
    lines = []                       # [опорная точка, направление, толщина, [(t0, t1)]]
    for s, e, thk in cls:
        d, L = unit(s, e)
        for ln in lines:
            o, ld, lt, parts = ln
            if lt == thk and abs(cross(ld, d)) <= 0.02 and abs(cross(ld, sub(s, o))) <= TOL:
                ta, tb = dot(ld, sub(s, o)), dot(ld, sub(e, o))
                parts.append((min(ta, tb), max(ta, tb)))
                break
        else:
            lines.append([s, d, thk, [(0.0, L)]])
    out = []
    for o, d, thk, parts in lines:
        parts.sort()
        cur = list(parts[0])
        for t0, t1 in parts[1:]:
            gap = t0 - cur[1]
            if gap <= TOL or (gap <= max_gap and gap_ok(at(o, d, cur[1]), at(o, d, t0))):
                cur[1] = max(cur[1], t1)
            else:
                out.append([at(o, d, cur[0]), at(o, d, cur[1]), thk])
                cur = [t0, t1]
        out.append([at(o, d, cur[0]), at(o, d, cur[1]), thk])
    return out


def extend(cls):
    """Концы осей — до пересечения с соседней осью (углы, Т-примыкания)."""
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
