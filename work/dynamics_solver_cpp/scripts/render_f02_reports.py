"""Build offline F02 reports from the four existing fine-step solver outputs."""
from bisect import bisect_left
from html import escape
from pathlib import Path
import sys

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT.parents[1] / "tools" / "dynamics_solver_report"))
import render_report as report

CASES = [
    ("hold", "完整放缆、停缆、收缆、再停缆", "run_f02_three_node_hold/half", 3,
     [(0, "开始放缆"), (5, "放完停缆"), (35, "启动收缆"), (40, "收完停缆"), (70, "末态")]),
    ("three", "三个节点连续放出再收回", "run_f02_three_nodes/half", 3,
     [(0, "开始放缆"), (5, "换向"), (10, "末态")]),
    ("single", "一个节点放出再收回", "run_f02_single_pair/half", 1,
     [(0, "开始放缆"), (1, "换向"), (2, "末态")]),
    ("continuous", "不跨节点的连续收放", "run_f02_no_event/current_half", 0,
     [(0, "开始放缆"), (1, "换向"), (2, "末态")]),
]
OUT = PROJECT / "run_f02_visual_reports"


def nearest(times, target):
    i = bisect_left(times, target)
    return min((max(0, i-1), min(i, len(times)-1)), key=lambda n: abs(times[n]-target))


def make_case(key, title, source, count, phases):
    path = PROJECT / source
    files = report.require_files(path)
    case, summary = (report.read_json(files[k]) for k in ("case", "summary"))
    line, edges = (report.read_csv(files[k]) for k in ("line", "edges"))
    history = report.make_history(path)
    frames = history["frames"]
    times = [f["time"] for f in frames]
    if not (summary["completed"] and summary["run_status"] == "completed"
            and case["current_velocity"] == [.3, 0, 0] and case["dt"] == .000625
            and times[0] == 0 and times[-1] == summary["final_time"] == phases[-1][0]
            and summary["payout_node_release_count"] == summary["payout_node_retrieval_count"] == count):
        raise ValueError(f"unexpected run: {path}")
    checks = report.make_checks(case, summary, line, edges, history)
    keep = {nearest(times, t) for t, _ in phases}
    keep.update(nearest(times, times[-1]*i/200) for i in range(201))
    # Keep early transients even when long settled periods dominate physical time.
    width = max(1, (len(frames)+99)//100)
    for start in range(0, len(frames), width):
        bucket = range(start, min(start+width, len(frames)))
        for extreme in (min, max):
            keep.add(extreme(bucket, key=lambda i: frames[i]["edges"][0]["tension"]))
    rows = []
    for i, f in enumerate(frames):
        s = f["summary"]
        if i == 0 or s["topology_event_count"] == frames[i-1]["summary"]["topology_event_count"]:
            continue
        if s["topology_event_count"] != len(rows)+1:
            raise ValueError(f"missing event in {path}")
        keep.update((i-1, i))
        split = len(f["line"]) > len(frames[i-1]["line"])
        pre = s["release_parent_tension" if split else "retrieval_near_tension"]
        post = s["release_near_tension" if split else "retrieval_merged_tension"]
        dk = s["topology_event_water_kinetic_energy_jump"] * 1e6
        rows.append(f"<tr><td>{'释放' if split else '回收'}</td><td>{s['topology_event_time']:.5f}</td>"
                    f"<td>{pre:.4f} → {post:.4f}</td><td>{dk:+.4f}</td></tr>")
    if len(rows) != 2*count:
        raise ValueError(f"wrong sampled event count: {path}")
    selected = [frames[i] for i in sorted(keep)]
    playback = dict(history, frames=selected, summary=[f["summary"] for f in selected])
    html = report.render_html(path, case, summary, line, edges, checks, playback, presentation={"title": title})
    marks = [f'<option value="{nearest([f["time"] for f in selected], t)}">{t} s · {label}</option>'
             for t, label in phases]
    jumps = ('<label>阶段定位 <select onchange="stopPlayback();setFrame(+this.value)">'
             '<option value="0">选择时刻</option>' + ''.join(marks) + '</select></label>')
    nav = (f'<a style="color:inherit" href="index.html">F02 总览</a> · '
           f'<a style="color:inherit" href="#geometry">3D 回放</a> · '
           f'<a style="color:inherit" href="#payoutHistorySection">缆口张力</a>'
           f'<p>来源：{escape(source)} · 0.625 ms · 回放 {len(selected)} / {len(frames)} 个已保存帧。'
           '时程曲线也按选帧绘制；瞬态算例末态不要求静止。</p>')
    html = html.replace("</header>", nav+"</header>", 1)
    html = html.replace('<div id="frameReadout"', jumps+'<div id="frameReadout"', 1)
    if rows:
        section = ('<section><h2>节点事件 · 同一时刻的前后读数</h2><div class="content"><table>'
                   '<tr><th>事件</th><th>时刻 (s)</th><th>缆口张力前 → 后 (N)</th>'
                   '<th>整缆相对水动能变化 (μJ)</th></tr>'+''.join(rows)+'</table></div></section>')
        html = html.replace('<details id="arc">', section+'<details id="arc">', 1)
    (OUT / (key + ".html")).write_text(html, encoding="utf-8")
    print(key, len(selected), "/", len(frames), "frames;", len(rows), "events")
    return (f'<tr><td><a href="{key}.html#geometry">{title}</a></td><td>{times[-1]:g} s</td>'
            f'<td>{count} / {count}</td><td>{len(selected)}</td></tr>')


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = "".join(make_case(*c) for c in CASES)
    (OUT / "index.html").write_text("""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>F02 · 湿缆收放</title>
<style>*{box-sizing:border-box}body{font:16px/1.6 system-ui,sans-serif;color:#202b30;margin:0}
main{max-width:960px;margin:48px auto;padding:0 18px}h1{font-size:28px}p{color:#475358}
table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:12px 6px;border-bottom:1px solid #ced6d6}
th{font-size:14px;background:#edf3f1}a{color:#005c72}caption{text-align:left}</style>
<main><h1>F02 · 均匀来流下的湿缆收放</h1><p>来流 0.30 m/s · 全局步长 0.625 ms · 无海床</p>
<table><tr><th>算例与回放</th><th>时长</th><th>释放 / 回收</th><th>回放帧</th></tr>"""
            + rows + """</table><p>70 s 工况：0–5 s 放缆，5–35 s 保持，35–40 s 收缆，40–70 s 再保持。</p>
</main></html>""", encoding="utf-8")


if __name__ == "__main__":
    main()
