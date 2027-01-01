"""Bounded playback and native-sample analysis. No browser state or solver calls."""
from bisect import bisect_right
import math

from .results import event, number, stations


def fields(run):
    out = {"tip_x": "m", "tip_y": "m", "tip_z": "m", "min_z": "m"}
    if run.has_force or "tension" in run.point_fields or "tension" in run.edge_fields:
        out["fairlead_tension"] = "N"
    if "speed" in run.point_fields:
        out["tip_speed"] = "m/s"
    if ("material" if run.rod else "s") in run.point_fields or "rest_length" in run.edge_fields:
        out["reference_length"] = "m"
    if "first_span_mean_tension_N" in run.columns.get(run.history, []):
        out["first_span_mean_tension"] = "N"
    return out


def catalog(run):
    clock = run.clock()
    modes = ["final"] if run.final else ["saved_frames"]
    if clock["all_steps"] and run.has_force:
        modes.append("accepted_steps")
    if run.has_events and "fairlead_tension" in fields(run):
        modes.append("event_sides")
    return dict(**run.ref, format=run.kind, point_type=run.point_type, columns=run.columns,
                quantities=fields(run), point_fields=run.point_fields, edge_fields=run.edge_fields,
                sampling=modes, **clock)


def check_keys(query, allowed):
    if not isinstance(query, dict) or query.keys() - allowed:
        raise ValueError("查询含不支持的字段")


def numeric(v):
    return type(v) in (int, float) and abs(v) <= 1e308 and math.isfinite(v)


def interval(value, key):
    if (not isinstance(value, list) or len(value) != 2 or not all(map(numeric, value))
            or value[0] < 0 or value[0] > value[1]):
        raise ValueError(f"{key} 应为非负、递增的两个有限数")
    return value


def window(query):
    if query.get("bounds", "closed") != "closed":
        raise ValueError("仅支持闭区间 closed")
    return interval(query["window_s"], "window_s") if "window_s" in query else None


def page(query, cap):
    offset, limit = query.get("offset", 0), query.get("limit", cap)
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= cap:
        raise ValueError(f"offset 从 0 开始，limit 必须在 1 到 {cap} 之间")
    return offset, limit


def times(frames):
    # One frame of lookahead distinguishes pre/post without losing either row.
    previous = current = None
    for following in frames:
        if current is not None:
            if following["time_s"] < current["time_s"]:
                raise ValueError("帧时间倒序")
            yield current, side(previous, current, following)
        previous, current = current, following
    if current is not None:
        yield current, side(previous, current, None)


def side(previous, current, following):
    if following and current["time_s"] == following["time_s"]:
        return "before"
    if previous and previous["time_s"] == current["time_s"]:
        return "after"
    return None


def stamp(frame, label):
    return dict(index=frame["index"], time_s=frame["time_s"], step=frame["step"],
                release_count=frame["release_count"], side=label)


def selected_fields(run, query, kind):
    available = run.point_fields if kind == "point_fields" else run.edge_fields
    keys = query.get(kind, list(available))
    if not isinstance(keys, list) or not all(isinstance(k, str) and k in available for k in keys):
        raise ValueError(f"{kind} 中有当前结果未提供的物理量")
    return {k: available[k] for k in keys}


def frames(run, query):
    check_keys(query, {"window_s", "bounds", "offset", "limit", "point_fields", "edge_fields"})
    w = window(query)
    offset, limit = page(query, 100)
    points, edges = (selected_fields(run, query, key) for key in ("point_fields", "edge_fields"))
    items, previous, skip, more = [], None, offset, None
    for f, label in times(run.frames()):
        prev, previous = previous, f
        if w and f["time_s"] > w[1]:
            break
        if w and f["time_s"] < w[0]:
            continue
        if skip:
            skip -= 1
            continue
        if len(items) == limit:
            more = offset + limit
            break
        items.append(dict(**stamp(f, label), fairlead_tension=f["fairlead_tension"],
                          stations_m=stations(f), event=event(prev, f),
                          points=[{k: row[k] for k in points} for row in f["points"]] if points else [],
                          edges=[{k: row[k] for k in edges} for row in f["edges"]] if edges else []))
    return dict(**run.ref, point_type=run.point_type, point_fields=points, edge_fields=edges,
                window_s=w, sampling="final" if run.final else "saved_frames",
                items=items, next_offset=more)


def locate(run, query):
    name = query.get("quantity")
    if not isinstance(name, str):
        raise ValueError("请指定 quantity")
    where = query.get("location")
    if where is None:
        unit = fields(run).get(name)
        if not unit:
            raise ValueError("未输出该全缆物理量，节点、采样点或单元量须指定 location")
        return name, unit, None
    check_keys(where, {"object", "distance_m", "material_from_tip_m", "material_interval_m"})
    obj = where.get("object")
    if obj not in (run.point_type, "edge") or len(where) != 2:
        raise ValueError("请指定正确的对象类别和唯一的物理位置，不接受跨帧编号")
    unit = (run.edge_fields if obj == "edge" else run.point_fields).get(name)
    if not unit:
        raise ValueError("当前对象未输出该物理量")
    if "material_interval_m" in where:
        lo, hi = interval(where["material_interval_m"], "material_interval_m")
        if obj != "edge" or hi == lo:
            raise ValueError("材料区间平均仅适用于正宽度的单元区间")
    else:
        d = where.get("distance_m", where.get("material_from_tip_m"))
        if not numeric(d) or d < 0:
            raise ValueError("位置必须是非负有限数")
    return name, unit, where


def sample(f, key, where):
    s = stations(f)
    if not s:
        return None, {"reason": "没有可用的参考坐标"}
    if "material_interval_m" in where:
        lo, hi = where["material_interval_m"]
        if hi > s[-1]:
            return None, {"reason": "所选材料区间尚未全部在水中"}
        left, right = s[-1] - hi, s[-1] - lo
        total = 0.
        for i, row in enumerate(f["edges"]):
            width = min(s[i+1], right) - max(s[i], left)
            if width > 0:
                if row[key] is None:
                    return None, {"reason": "所选材料区间有缺失量"}
                total += width * row[key]
        return total / (hi-lo), {"interval_m": [left, right]}
    d = where["distance_m"] if "distance_m" in where else s[-1] - where["material_from_tip_m"]
    if d < 0 or d > s[-1]:
        return None, {"reason": "位置不在本帧水中缆段"}
    edge = where["object"] == "edge"
    i = min(bisect_right(s, d) - 1, len(s)-2)
    if not edge and d - s[i] > s[i+1] - d:
        i += 1
    # A station cursor may snap to the nearest sample, but a requested
    # material point must actually be present on every mesh being compared.
    if not edge and "material_from_tip_m" in where and not math.isclose(s[i], d, rel_tol=1e-12, abs_tol=1e-12):
        return None, {"reason": "当前网格未在指定材料点输出读数"}
    rows = f["edges"] if edge else f["points"]
    return rows[i][key], dict(object_index=i, interval_m=[s[i], s[i+int(edge)]])


def reading(f, key, where):
    if where:
        return sample(f, key, where)
    if key == "fairlead_tension":
        return f[key], {}
    if key == "first_span_mean_tension":
        return number(f["summary"].get("first_span_mean_tension_N"), key), {}
    if key == "min_z":
        return min(p["z"] for p in f["points"]), {}
    if key == "reference_length":
        s = stations(f)
        return s[-1] if s else None, {}
    return f["points"][-1].get(key[4:]), {}


def samples(run, key, where, sampling, w):
    direct = key == "fairlead_tension" and run.has_force
    start_s = w[0] if w and sampling != "event_sides" else None
    timeline = run.timeline() if direct or key == "first_span_mean_tension" else run.frames(start_s)
    previous = None
    fallback = None
    for f, label in times(timeline):
        t = f["time_s"]
        if sampling == "event_sides":
            change = event(previous, f)
            previous = f
            if not change or w and not w[0] <= change["time_s"] <= w[1]:
                continue
            for which in ("before", "after"):
                paired = change["source"] == "paired_frames"
                yield dict(time_s=change["time_s"], value=change[which], side=which,
                           index=f["index"] - int(which == "before") if paired else None,
                           recorded_at=f["index"], event=change["kind"], source=change["source"])
            continue
        if w and t > w[1]:
            break
        if w and t < w[0]:
            continue
        value, details = reading(f, key, where)
        if direct and value is None and sampling != "accepted_steps":
            # The viewer falls back to the inlet edge/sample, never max_tension.
            if fallback is None:
                fallback = run.frames()
            match = next((frame for frame in fallback if frame["index"] == f["index"]), None)
            if match is None:
                raise ValueError("无法将历史记录与缆形对齐")
            value = match["fairlead_tension"]
            details["source"] = run.geometry if run.rod else run.edges
        yield dict(**stamp(f, label), value=value, **details)


def summarize(rows, operation):
    best = last = first = example = None
    missing = valid = 0
    for row in rows:
        first = first or row
        last = row
        v = row["value"]
        if v is None:
            missing += 1
            example = example or row.get("reason")
        else:
            valid += 1
            if best is None or (v < best["value"] if operation == "min" else v > best["value"]):
                best = row
    if operation == "final":
        best = last
    available = best is not None and best["value"] is not None
    return dict(operation=operation, valid_count=valid, missing_count=missing,
                last_value=last["value"] if last else None,
                sample_range_s=[first["time_s"], last["time_s"]] if first else None,
                value=best["value"] if available else None, at=best if available else None,
                complete=bool(valid and not missing),
                reason=None if available else (example or ("读数缺失" if last else "指定范围没有记录")))


def analyze(run, query, *, metric):
    allowed = {"quantity", "location", "sampling", "window_s", "bounds"}
    check_keys(query, allowed | ({"operation"} if metric else {"offset", "limit", "stride"}))
    w = window(query)
    key, unit, where = locate(run, query)
    sampling = query.get("sampling", "final" if run.final else "saved_frames")
    operation = query.get("operation", "max")
    if operation not in ("min", "max", "final"):
        raise ValueError("operation 只支持 min、max、final")
    if run.final:
        if not metric or sampling != "final" or operation != "final":
            raise ValueError("仅有终态，不能查询时程、事件或过程峰值")
    elif sampling == "accepted_steps":
        if key != "fairlead_tension" or not run.has_force or not run.clock()["all_steps"]:
            raise ValueError("没有完整的逐步缆口张力记录，不能用保存帧代替")
    elif sampling == "event_sides":
        if key != "fairlead_tension" or not run.has_events:
            raise ValueError("事件查询需要拆合记录，当前只支持缆口张力")
    elif sampling != "saved_frames":
        raise ValueError("不支持该采样方式")
    stream = samples(run, key, where, sampling, w)
    source = [name for name in (run.geometry, run.edges, run.history) if name]
    if key == "first_span_mean_tension" or key == "fairlead_tension" and run.has_force:
        source = [run.history]
    result = dict(**run.ref, quantity=key, unit=unit, location=where, sampling=sampling,
                  window_s=w, bounds="closed", source=source)
    if metric:
        result.update(summarize(stream, operation))
        return result
    offset, limit = page(query, 10000)
    stride = query.get("stride", 1)
    if type(stride) is not int or not 1 <= stride <= 10000 or sampling == "event_sides" and stride != 1:
        raise ValueError("stride 应为 1 到 10000 的整数，事件两侧不抽稀")
    items, more = [], None
    for i, row in enumerate(stream):
        if i % stride or i // stride < offset:
            continue
        if len(items) == limit:
            more = offset + limit
            break
        items.append(row)
    return dict(**result, stride=stride, items=items, next_offset=more)


def compare(runs, query):
    """Independent peaks on the common recorded interval, not paired frame indices."""
    if any(r.final for r in runs):
        raise ValueError("仅终态不能用于时程对照")
    if not isinstance(query, dict) or query.get("operation", "max") not in ("min", "max"):
        raise ValueError("对照需要 max 或 min 查询")
    w = window(query)
    clocks = [r.clock() for r in runs]
    common = [max(c["range_s"][0] for c in clocks), min(c["range_s"][1] for c in clocks)]
    if common[0] > common[1] or w and (w[0] < common[0] or w[1] > common[1]):
        raise ValueError("没有足够的共同时间范围")
    w = w or common
    items = [analyze(run, dict(query, window_s=w), metric=True) for run in runs]
    ref = items[0]
    for item, clock in zip(items, clocks):
        item["clock"] = clock
        if ref["complete"] and item["complete"] and item["unit"] == ref["unit"]:
            item["delta"] = item["value"] - ref["value"]
            item["lag_s"] = item["at"]["time_s"] - ref["at"]["time_s"]
        else:
            item.update(delta=None, lag_s=None, reason=item["reason"] or "对照缺少完整数据")
    return dict(window_s=w, items=items)
