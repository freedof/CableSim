"""Evidence from saved frames only. No thresholds for strength, stability or convergence."""


TITLES = {"terminal_max":"末帧仍在上升", "initial_max":"首帧为最大值", "loss":"受拉后出现非正读数",
          "coverage":"时程覆盖不足", "sparse":"采样时刻不足", "same_time":"同刻张力变化",
          "penetration":"发现海床穿透"}


def insufficient(reason="不能判断峰值或失张"):
    return dict(status="insufficient", findings=[], summary="证据不足："+reason+"。",
                next_check="核对任务状态、结束时刻和原始缆口张力时程。")


def inspect(idx, peak_index):
    times = idx.times
    force = [row[0] for row in idx.history]
    peak = force[peak_index]
    findings = []

    def note(code, t, evidence, check, **values):
        findings.append(dict(code=code, title=TITLES[code], time_s=t, evidence=evidence, check=check, **values))

    losses = [i for i in range(1,len(force)) if force[i-1] > 0 and force[i] <= 0]
    if losses:
        i = losses[0]
        note("loss", times[i], f"缆口由受拉转为非正读数共 {len(losses)} 次，首次见于 {times[i]:.7g} s"
             f"（{force[i-1]:.7g} → {force[i]:.7g} N）。",
             "核对相邻帧的缆形、轴向力符号和载荷；不能仅据此认定断缆或确定失张时长。",
             count=len(losses), before_N=force[i-1], after_N=force[i])
    if times[-1] == times[0] or times[0] != 0:
        note("coverage", times[0], "没有覆盖从零时刻开始的完整时程。", "检查起始帧和输出设置。")
    if force[-1] == peak and force[-2] < peak and times[-2] < times[-1]:
        note("terminal_max", times[-1], f"末帧仍在上升，{times[-2]:.7g} 至 {times[-1]:.7g} s"
             f" 从 {force[-2]:.7g} 增至 {peak:.7g} N，尚未看到回落。",
             "延长计算时长复核峰值，当前只代表观察窗口内的最大读数。", previous_N=force[-2])
    elif force[0] == peak and force[1] < peak and times[0] < times[1]:
        note("initial_max", times[0], f"首帧最大，下一帧为 {force[1]:.7g} N。",
             "先核对初始形态、预张力和加载过程，再解读启动峰。")
    intervals = [i for i in range(1,len(force)) if times[i] > times[i-1]]
    if len(intervals) < 2:
        note("sparse", times[-1], "不同保存时刻不足三个，不能辨认波峰。", "增加时程输出密度。")
    changes = [i for i in range(1,len(force)) if times[i]==times[i-1] and force[i]!=force[i-1]]
    if changes:
        i = max(changes,key=lambda i:abs(force[i]-force[i-1]))
        note("same_time",times[i],f"同一时刻前后读数变化最大在 {times[i]:.7g} s："
             f"{force[i-1]:.7g} → {force[i]:.7g} N。",
             "分别查看该时刻的网格与前后帧，不把同刻差值解释为振荡。",
             delta_N=force[i]-force[i-1],count=len(changes))
    penetration = idx.ranges["nodes"].get("contact_penetration")
    if penetration and not penetration["missing"] and penetration["high"] > 0:
        t = times[idx.extrema["nodes"]["contact_penetration"]["high"]]
        note("penetration", t, f"节点最大海床穿透量 {penetration['high']:.7g} m，首次见于 {t:.7g} s。",
             "核对初始位置、接触刚度和容许穿透量；罚力接触有穿透并不直接表示错误。",
             depth_m=penetration["high"])
    metrics = dict(frames=len(force),start_s=times[0],end_s=times[-1],peak_N=peak,
                   peak_s=times[peak_index],min_N=min(force),end_N=force[-1])
    if intervals:
        i = max(intervals,key=lambda i:abs(force[i]-force[i-1]))
        metrics.update(largest_step_N=force[i]-force[i-1],from_s=times[i-1],to_s=times[i])
    summary = (f"{len(force)} 帧，缆口张力 {min(force):.7g} 至 {peak:.7g} N，"
               f"最大值首次见于 {times[peak_index]:.7g} s，末帧 {force[-1]:.7g} N。")
    return dict(status="review" if findings else "observed", metrics=metrics, findings=findings,
                summary=summary, next_check="仅检查已保存帧，不代表帧间无峰值、已收敛或满足强度要求。")


def describe(report):
    if not report["findings"]:
        return report["summary"] + report["next_check"]
    return " ".join(f["evidence"] + f["check"] for f in report["findings"])
