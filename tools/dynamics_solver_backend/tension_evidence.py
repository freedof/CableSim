"""Time-aligned clues from the published run. No interpolation or inferred force balance."""
from . import playback, result_checks, results


def _pair(frame):
    row = frame["summary"]
    speed = results.number(row.get("payout_speed"), "payout_speed")
    loads = [results.number(row.get(key), key) for key in
             ("external_user_force_total_x", "external_user_force_total_y", "external_user_force_total_z")]
    return dict(frame=frame["index"], time_s=frame["time_s"], tension_N=frame["fairlead_tension"],
                speed_m_s=speed, load_N=None if None in loads else loads)


def trace(run, window=None):
    if not run.history or not run.has_force:
        raise ValueError("缺少原始缆口张力时程，不能做关联分析")
    idx = playback.indexed(run)
    start, end = window or (idx.times[0], idx.times[-1])
    if start < idx.times[0] or end > idx.times[-1] or end <= start:
        raise ValueError("指定范围必须在已保存时程内，不能外推")
    previous = peak = chosen = None
    count = 0
    for frame in run.timeline():
        t, value = frame["time_s"], frame["fairlead_tension"]
        if not start <= t <= end:
            continue
        if (value is None or t != idx.times[frame["index"]] or value != idx.history[frame["index"]][0]
                or previous and t < previous["time_s"]):
            raise ValueError("张力或时间记录不完整，不能判读")
        count += 1
        if count == 1:
            first_time = t
        if peak is None or value > peak["fairlead_tension"]:
            peak = frame
        if previous is not None:
            delta = value - previous["fairlead_tension"]
            if chosen is None or abs(delta) > abs(chosen[0]):
                chosen = delta, previous, frame
        previous = frame
    if chosen is None:
        raise ValueError("窗口内不足两帧，不能定位变化")
    delta, left, right = chosen
    a, b = _pair(left), _pair(right)
    duration = b["time_s"] - a["time_s"]
    change = results.event(left, right) if run.has_events else None
    info = dict(window_s=[start, end], saved_range_s=[first_time,previous["time_s"]],
                frames=count, peak=_pair(peak), before=a, after=b,
                change_N=delta, event=change, energy=None, acceleration_m_s2=None)
    clues, checks = [], []
    if change and change["kind"] in ("release", "retrieval"):
        kind = "释放" if change["kind"] == "release" else "回收"
        msg = f'{change["time_s"]:.7g} s 有{kind}事件'
        if change["before"] is not None and change["after"] is not None:
            jump = change["after"] - change["before"]
            msg += f'，事件记录的瞬时差 {jump:+.7g} N'
            info["event_jump_N"] = jump
        clues.append(msg+"。事件瞬时差与相邻保存帧之差应分开看。")
        checks.append("单独核对事件两侧和后续时间窗，区分拆合阶跃与后续波动。")
    elif change:
        clues.append("相邻帧跨越拓扑变化，缺少可分辨的单次事件，不能归因到某个节点。")
    elif run.has_events:
        clues.append("这两帧间未识别到拆合事件，不能排除更早的扰动。")
    else:
        clues.append("没有可用事件记录，不能据此排除拆合影响。")
    if None not in (a["speed_m_s"], b["speed_m_s"]):
        dv = b["speed_m_s"] - a["speed_m_s"]
        msg = f'收放速度 {a["speed_m_s"]:.7g} → {b["speed_m_s"]:.7g} m/s'
        if duration:
            info["acceleration_m_s2"] = dv/duration
            msg += f'，帧间平均加速度 {dv/duration:+.7g} m/s²'
        clues.append(msg+"。")
        if dv:
            checks.append("保持总行程不变，只改变加减速时间，比较同一阶段的张力。")
    else:
        clues.append("收放速度缺项。")
    if a["load_N"] is not None and b["load_N"] is not None:
        diff = [y-x for x,y in zip(a["load_N"], b["load_N"])]
        info["load_change_N"] = diff
        clues.append("用户外载合力变化 (x,y,z) = ("+", ".join(f"{n:+.6g}" for n in diff)+" ) N，不含水阻和接触。")
        if any(diff):
            checks.append("保持边界和网格不变，单独对照外载加载历程。")
    else:
        clues.append("用户外载合力缺项。")
    if duration:
        try:
            energy = result_checks.energy(run, idx, {"window_s":[a["time_s"], b["time_s"]]})
            info["energy"] = energy
            clues.append(f'该段材料能量收支残差 {energy["residual_J"]:+.7g} J，不含水体储能。')
        except result_checks.Unavailable as exc:
            clues.append("材料能量收支不可用："+str(exc)+"。")
    else:
        clues.append("同刻帧不求时间导数或区间能量收支。")
    info["clues"] = clues
    info["checks"] = checks or ["先在同一时间窗加密输出，再独立减小时间步复核。"]
    return info
