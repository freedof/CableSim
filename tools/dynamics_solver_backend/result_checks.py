"""Physical readings over published frames. No access to drafts or task submission."""
from bisect import bisect_left, bisect_right
import math

from . import results


class Unavailable(Exception):
    """A valid request cannot be answered by this output."""


def exact_frame(idx, t):
    i = bisect_left(idx.times, t)
    if i == len(idx.times) or idx.times[i] != t:
        nearby = ", ".join(str(x) for x in idx.times[max(0, i-1):i+1])
        raise Unavailable(f"{t} s 无保存帧，邻近时刻：{nearby} s")
    if i+1 < len(idx.times) and idx.times[i+1] == t:
        raise Unavailable(f"{t} s 对应多帧，不能自动选择事件侧")
    return i


def window(idx, q):
    start, stop = (exact_frame(idx, t) for t in q["window_s"])
    return start, stop-start+1


def _subtract(x, y):
    return [a-b for a, b in zip(x, y)]


def profile(frame):
    """Reverse the published reference stations, not the deformed arc length."""
    s = results.stations(frame)
    if not s:
        raise Unavailable("缺少严格可用的材料坐标")
    distances, xyz = [], []
    for station, p in zip(reversed(s), reversed(frame["points"])):
        x = [p[k] for k in "xyz"]
        d = s[-1]-station
        if distances and d == distances[-1]:
            if x != xyz[-1]:
                raise Unavailable("同一材料位置有不同坐标")
            continue
        distances.append(d)
        xyz.append(x)
    return distances, xyz


def position(curve, d):
    s, xyz = curve
    if d < 0 or d > s[-1]+1e-12:
        raise Unavailable("材料点不在该帧的水中缆段")
    i = bisect_right(s, d)-1
    if math.isclose(d, s[i], abs_tol=1e-12, rel_tol=0):
        return xyz[i], False
    if math.isclose(d, s[i+1], abs_tol=1e-12, rel_tol=0):
        return xyz[i+1], False
    u = (d-s[i])/(s[i+1]-s[i])
    return [a+(b-a)*u for a, b in zip(xyz[i], xyz[i+1])], True


def shape(frame):
    s, xyz = curve = profile(frame)
    low = min(range(len(xyz)), key=lambda i: xyz[i][2])
    return dict(tip_m=xyz[0], inlet_m=xyz[-1], reference_m=s[-1], min_z_m=xyz[low][2],
                min_from_tip_m=s[low], polyline_m=math.fsum(map(math.dist, xyz, xyz[1:])),
                points=len(xyz), sampled=frame["rod"]), curve


def shape_difference(a, b):
    # Between knots the separation vector is linear. Its squared norm integrates
    # exactly and its maximum is at a knot, even on different meshes.
    if not math.isclose(a[0][-1], b[0][-1], rel_tol=0, abs_tol=1e-12):
        raise Unavailable("两档水中参考缆长不同，不能比较整缆")
    knots = sorted(set(a[0]+b[0]))
    largest, where, area = -1, None, 0.
    for d in knots:
        x = _subtract(position(b,d)[0], position(a,d)[0])
        norm = math.hypot(*x)
        if norm > largest:
            largest, where = norm, d
        if d:
            area += (d-left)*sum(u*u+u*v+v*v for u,v in zip(prev,x))/3
        left, prev = d, x
    return dict(max_gap_m=largest, gap_from_tip_m=where, rms_gap_m=math.sqrt(area/knots[-1]))


def node_station(run, idx, q):
    i = exact_frame(idx,q["window_s"][0])
    frame = next(idx.read(run,i,1))
    s = results.stations(frame)
    node = q["start_node"]
    if run.rod or not s or node >= len(s):
        raise Unavailable("首组起始节点不存在或为二次杆采样点，请改用距末端的材料位置")
    return s[-1]-s[node]


def displacement(run, idx, q, d):
    first, count = window(idx,q)
    interpolated, peak = 0, -1
    # Sample actual saved frames for display; compute extrema and trends on every frame.
    landmarks = {round(i*(count-1)/4) for i in range(5)}
    trace = []
    up = down = shorter = 0
    for j, frame in enumerate(idx.read(run,first,count)):
        if j and frame["time_s"] <= previous:
            raise Unavailable("窗口中存在同刻多帧，不能自动合并")
        previous = frame["time_s"]
        try:
            x, interp = position(profile(frame), d)
        except Unavailable as err:
            raise Unavailable(f"{previous} s：{err}") from None
        interpolated += int(interp)
        if j == 0:
            origin = x
            lowest, low_time = x[2], previous
        distance = math.dist(x,origin)
        if j:
            up += int(x[2] > last_z)
            down += int(x[2] < last_z)
            shorter += int(distance < last_distance)
        last_z, last_distance = x[2], distance
        if j in landmarks:
            trace.append(dict(time_s=previous,z_m=x[2]))
        if x[2] < lowest:
            lowest, low_time = x[2], previous
        if distance > peak:
            peak, at = distance, previous
    return dict(material_from_tip_m=d, start_m=origin, end_m=x, vector_m=_subtract(x,origin),
                net_m=distance, peak_m=peak, at_s=at, samples=count, interpolated=interpolated,
                sampled=run.rod, vertical=dict(points=trace, min_z_m=lowest, min_at_s=low_time,
                    up_steps=up, down_steps=down, flat_steps=count-1-up-down),
                net_decrease_steps=shorter)


def energy(run, idx, q):
    first, count = window(idx,q)
    if run.rod or not run.history:
        raise Unavailable("该结果没有材料收支时程")
    keys = ("material_initial_energy_J","material_energy_J","material_external_work_J")
    detailed = set(keys) <= set(run.columns[run.history])
    peak, initial, seen = -1, None, 0
    for f in run.timeline():
        if f["index"] < first:
            continue
        t, row = f["time_s"], f["summary"]
        if seen and previous >= t:
            raise Unavailable("窗口中存在同刻多帧")
        previous = t
        if t == 0 and f["step"] == 0:
            # The diagnostic is initialized on the first accepted step, not frame 0.
            start_error = 0.
            start_energy, start_work = None, 0.
        else:
            error = results.number(row.get("material_energy_balance_error"), "material_energy_balance_error")
            if results.number(row.get("material_balance_available"), "material_balance_available") != 1 or error is None:
                raise Unavailable(f"{t} s 未启用材料收支或记录不完整")
            if not seen:
                start_error = error
            if detailed:
                base, stored, work = [results.number(row.get(k), k) for k in keys]
                if None in (base, stored, work) or initial is not None and initial != base:
                    raise Unavailable("能量列缺失或参考初始能变化")
                initial = base
                # Original residuals may have only six significant digits.
                if not math.isclose(stored-initial-work, error, rel_tol=6e-6, abs_tol=1e-12):
                    raise Unavailable(f"{t} s 能量与求解器残差不一致")
                if not seen:
                    start_energy, start_work = stored, work
                elif start_energy is None:
                    start_energy = initial
                residual = (stored-start_energy)-(work-start_work)
            else:
                residual = error-start_error
            if abs(residual)>peak:
                peak, at = abs(residual), t
        seen += 1
        if seen == count:
            break
    if seen != count or peak < 0:
        raise Unavailable("窗口缺完整材料收支")
    row = dict(residual_J=residual, max_abs_residual_J=peak, at_s=at, samples=seen, detailed=detailed)
    if detailed:
        change, net = stored-start_energy, work-start_work
        scale = max(abs(change),abs(net))
        row.update(start_J=start_energy, end_J=stored, change_J=change, net_work_J=net,
                   relative_pct=100*abs(residual)/scale if scale else None)
    return row


def mesh_scalar(frame, quantity):
    if quantity == "fairlead_tension":
        value = frame["fairlead_tension"]
        if value is None:
            raise Unavailable("未输出该帧的缆口张力")
        return value
    if quantity == "tip_z":
        return frame["points"][-1]["z"]
    return min(p["z"] for p in frame["points"])


def refinement(rows):
    """Three-grid observed order is conditional, not evidence of absolute accuracy."""
    if len(rows) != 3:
        raise Unavailable("两档只能比较差值，估算观测阶需要三档")
    a, b, c = rows
    r = a["ds_m"]/b["ds_m"]
    if not math.isclose(r, b["ds_m"]/c["ds_m"], rel_tol=1e-8):
        raise Unavailable("非等比加密，未估算观测阶")
    x, y = b["delta"], c["delta"]
    if x == 0 or y == 0:
        raise Unavailable("至少一档差值为零，无法区分输出精度与真实收敛")
    if (x>0) != (y>0):
        raise Unavailable("相邻差反号，不能按单调收敛外推")
    if abs(y) >= abs(x):
        raise Unavailable("相邻差未缩小，不作外推")
    factor = abs(x/y)
    order = math.log(factor)/math.log(r)
    remaining = y/(factor-1)
    return dict(ratio=r, order=order, extrapolated=c["value"]+remaining, estimate=abs(remaining))
