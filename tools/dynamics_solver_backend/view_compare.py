"""Compare native time series or spatial profiles without transferring mesh histories."""
from bisect import bisect_left, bisect_right
import math
import sys

from .analysis import check_keys, numeric, sample, window
from .playback import indexed, _HISTORY
from .results import stations


def match(times, t, before=False):
    if not times[0] <= t <= times[-1]:
        return None
    i = bisect_left(times, t)
    if i and t-times[i-1] <= times[i]-t:
        i -= 1
    if times[i] == t and not before:
        return bisect_right(times, t)-1
    return i


def aligned(a, b, exact):
    return not exact or abs(a-b) <= 16*sys.float_info.epsilon*max(1, abs(a), abs(b))


def stats(series):
    if not series:
        return None
    s, edge = series["s"], series["edge"]
    best = None
    count = 0
    total = absolute = square = 0.
    for i, v in enumerate(series["values"]):
        if v is None:
            continue
        weight = s[i+1]-s[i] if edge else 1.
        if best is None or abs(v) > best["max"]:
            best = dict(index=i, max=abs(v), at=(s[i]+s[i+1])/2 if edge else s[i])
        total += weight
        absolute += abs(v)*weight
        square += v*v*weight
        count += 1
    if total:
        return dict(**best, count=count, total=total, mae=absolute/total, rmse=math.sqrt(square/total))


def peaks(a, b):
    if not a or not b or not a["s"] or not b["s"]:
        return None
    start = max(a["s"][0], b["s"][0])
    end = min(a["s"][-1], b["s"][-1])

    def peak(line):
        pairs = zip(line["s"], line["values"])
        return max((dict(time=t, value=v) for t, v in pairs if start <= t <= end and v is not None),
                   key=lambda x: x["value"], default=None)
    ref, other = peak(a), peak(b)
    if ref and other:
        return dict(start=start, end=end, ref=ref, other=other,
                    delta=other["value"]-ref["value"], lag=other["time"]-ref["time"])


def temporal_delta(a, b, clock, first, other_clock, offset, exact):
    if not a or not b or not b["s"]:
        return None
    values, lag = [], 0.
    for i, (t, v) in enumerate(zip(a["s"], a["values"]), first):
        before = i+1 < len(clock) and clock[i+1] == t
        j = match(other_clock, t, before)
        delta = None
        if j is not None and offset <= j < offset+len(b["s"]) and aligned(t, other_clock[j], exact):
            w = b["values"][j-offset]
            if v is not None and w is not None:
                delta = w-v
                lag = max(lag, abs(t-other_clock[j]))
        values.append(delta)
    return dict(s=a["s"], values=values, edge=False, maxLag=lag)


def _position(series, d):
    s = series["s"]
    if len(s) == 1:
        return [series["points"][0][k] for k in "xyz"]
    i = min(bisect_right(s, d)-1, len(s)-2)
    p, q = series["points"][i:i+2]
    w = (d-s[i])/(s[i+1]-s[i]) if s[i+1] != s[i] else 0
    return [p[k]+w*(q[k]-p[k]) for k in "xyz"]


def spatial_delta(a, b, shape):
    if not a or not b:
        return None
    def breaks(line):
        s = line["s"]
        if shape or line["edge"]:
            return s
        return [0., *((p+q)*.5 for p, q in zip(s, s[1:])), s[-1]]
    u, v = breaks(a), breaks(b)
    end = min(u[-1], v[-1])
    s = sorted(x for x in set(u+v) if x <= end)
    if shape:
        return dict(s=s, edge=False, values=[math.dist(_position(a,d), _position(b,d)) for d in s])
    values = []
    for x, y in zip(s, s[1:]):
        mid = (x+y)*.5
        p = a["values"][bisect_right(u, mid)-1]
        q = b["values"][bisect_right(v, mid)-1]
        values.append(q-p if p is not None and q is not None else None)
    return dict(s=s, values=values, edge=True)


def _series(run, index, mode, key, d, first, stop, frame):
    if mode == "history":
        if key not in _HISTORY:
            raise ValueError("未知时程量")
        k = _HISTORY.index(key)
        return dict(s=index.times[first:stop], values=[row[k] for row in index.history[first:stop]], edge=False)
    edge = key in ("length", "rest_length", "strain") or not run.rod and key in ("tension", "axial_force_N")
    group = "edges" if edge else "nodes"
    if mode != "shape" and key not in index.ranges[group]:
        return None
    if mode == "station":
        location = dict(object="edge" if edge else run.point_type, distance_m=d)
        values = []
        if stop > first:
            values = [sample(f,key,location)[0] for f in index.read(run, first, stop-first)]
        return dict(s=index.times[first:stop], values=values, edge=False)
    if frame is None:
        return None
    f = next(index.read(run, frame, 1))
    s = stations(f)
    if s is None:
        return None
    if mode == "shape":
        return dict(s=s, points=f["points"])
    return dict(s=s, edge=edge, values=[row.get(key) for row in f["edges" if edge else "points"]])


def compare(runs, query):
    check_keys(query, {"mode","quantity","frame","distance_m","exact","window_s"})
    mode, key, selected = query["mode"], query.get("quantity"), query.get("frame", 0)
    d, exact = query.get("distance_m", 0), query.get("exact", False)
    if mode not in ("history", "station", "profile", "shape") or (mode != "shape" and not isinstance(key,str)):
        raise ValueError("无效对比模式或物理量")
    if type(exact) is not bool or not numeric(d) or d < 0:
        raise ValueError("无效对比距离或对齐方式")
    base = indexed(runs[0])
    if type(selected) is not int or not 0 <= selected < len(base.times):
        raise ValueError("基准帧号不在范围内")
    spatial = mode in ("profile","shape")
    t = base.times[selected]
    before = selected+1 < len(base.times) and base.times[selected+1] == t
    w = window(query)
    lo, hi = w or (base.times[0], base.times[-1])
    if lo < base.times[0] or hi > base.times[-1] or spatial and not lo <= t <= hi:
        raise ValueError("超出基准时间范围")
    items = []
    for run in runs:
        index = indexed(run)
        times = index.times
        first, stop = bisect_left(times,lo), bisect_right(times,hi)
        frame = selected if not items else match(times,t,before)
        if frame is not None and w and not lo <= times[frame] <= hi:
            frame = None
        series = _series(run, index, mode, key, d, first, stop, frame)
        delta = peak = None
        if not items:
            ref, start = series, first
        elif spatial:
            if frame is not None and aligned(t,times[frame],exact):
                delta = spatial_delta(ref,series,mode=="shape")
        else:
            delta = temporal_delta(ref,series,base.times,start,times,first,exact)
            peak = peaks(ref,series)
        visible = dict(s=series["s"]) if series and mode=="shape" else series
        items.append(dict(**run.ref, frame=frame if spatial else None, series=visible,
                          delta=delta, stats=stats(delta), peaks=peak))
    return dict(items=items)
