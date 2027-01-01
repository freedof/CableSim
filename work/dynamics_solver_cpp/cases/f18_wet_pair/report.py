"""Offline wet retrieval comparison: retain the two measurements at the event time."""
import json
import sys
from pathlib import Path
from run import rows


def plot(traces, unit, xlabel, markers=(), freeze=False):
    xs=[x for _,pts in traces for x,_ in pts]; ys=[y for _,pts in traces for _,y in pts]
    lo,hi=min(xs),max(xs); bottom,top=min(ys),max(ys)
    pad=max((top-bottom)*.12,1e-10)
    bottom,top=bottom-pad,top+pad
    if min(ys)>=0: bottom=max(0.,bottom)
    px=lambda x:69+735*(x-lo)/(hi-lo)
    py=lambda y:180-145*(y-bottom)/(top-bottom)
    svg=['<svg viewBox="0 0 853 225" role="img" aria-label="'+xlabel+'，'+unit+'">']
    for i in range(5):
        y=bottom+(top-bottom)*i/4;v=py(y)
        svg.append(f'<path class="grid" d="M69 {v}H804"/><text x="62" y="{v+4}" text-anchor="end">{y:.4g}</text>')
    for i in range(6):
        x=lo+(hi-lo)*i/5
        svg.append(f'<text x="{px(x)}" y="202" text-anchor="middle">{x:.4g}</text>')
    for x in markers:
        svg.append(f'<path class="marker" d="M{px(x)} 23V182"/>')
    svg.append(f'<text x="12" y="18">{unit}</text><text x="800" y="220" text-anchor="end">{xlabel}</text>')
    for tag,pts in traces:
        xy=" ".join(f"{px(x):.3f},{py(y):.3f}" for x,y in pts)
        svg.append(f'<polyline class="{tag}" points="{xy}"/>')
        if freeze:
            # Draw both one-sided limits, even if they coincide.
            pair=[y for x,y in pts if abs(x)<1e-8]
            for j,y in enumerate(pair[:2]):
                svg.append(f'<circle cx="{px(0)}" cy="{py(y)}" r="{4-j}" class="dot {tag}" style="fill:{"white" if j==0 else "currentColor"}"/>')
    return "".join(svg)+"</svg>"


def budget_section(root):
    tags=("DER","rod")
    budgets=[json.loads((root/grade/"budget.json").read_text()) for grade in ("base","half")]
    result=['<section><h2>六次事件的累计账</h2><p>只累计同一时刻换网格带来的水动能差，不含两次事件之间的水阻、牵引或材料进出。正值是增能，负值是失能；1 µJ = 10⁻⁶ J。</p>']
    def grid(head,body):
        return '<div class="scroll"><table><tr>'+''.join('<th>'+s+'</th>' for s in head)+'</tr>'+''.join(
            '<tr>'+''.join('<td>'+s+'</td>' for s in r)+'</tr>' for r in body)+'</table></div>'
    body=[]
    for i,(a,b) in enumerate(zip(budgets[0]["rod"],budgets[0]["DER"])):
        label=("放" if i<3 else "收")+str(1+i%3)
        body.append([label,f'{a["time"]:.3f}',f'{a["inlet_jump_N"]:+.4f} / {b["inlet_jump_N"]:+.4f}',
                     f'{a["band_jump_N"]:+.4f} / {b["band_jump_N"]:+.4f}',f'{a["shape_jump_mm"]:.4f} / {b["shape_jump_mm"]:.4f}',
                     f'{1e6*a["water_jump_J"]:+.4f} / {1e6*b["water_jump_J"]:+.4f}',
                     f'{1e6*a["cumulative_water_J"]:+.4f} / {1e6*b["cumulative_water_J"]:+.4f}'])
    result.append('<p><b>表内各对数值依次为二次杆 / DER。</b> 张力列为该次跳量；不同事件面对不同材料和外载，不能把张力跳量相加当成末态误差。</p>')
    result.append(grid(["事件","时刻 / s","缆口跳量 / N","首 0.25 m 跳量 / N","缆形最大位移 / mm","单次 ΔK / µJ","累计 ΔK / µJ"],body))
    result.append('<h3>有符号水动能累计</h3>'+plot([(tag,[(i,1e6*r["cumulative_water_J"]) for i,r in enumerate(budgets[0][tag],1)]) for tag in tags],"µJ","事件序号（先放 1–3，再收 1–3）"))
    result.append(grid(["步长","单元","有符号累计 / µJ","绝对值之和 / µJ","占首次回收前水动能（绝对比例）"],[
        [grade, "二次杆" if tag=="rod" else tag,f'{b[tag][-1]["cumulative_water_J"]*1e6:+.5f}',
         f'{b[tag][-1]["cumulative_abs_water_J"]*1e6:.5f}',
         f'{100*abs(b[tag][-1]["cumulative_water_J"])/float(next(r for r in ev if r["model"]==tag and r["event"]=="retrieval")["pre_water_J"]):.6f}%']
        for grade,folder,b in zip(("0.3125 ms","0.15625 ms"),("base","half"),budgets)
        for ev in [rows(root/folder/"events.csv")] for tag in tags]))
    cr=rows(root/"base/comparison.csv")
    a,b=(grade["rod"][4]["water_jump_J"]*1e6 for grade in budgets)
    result.append(f'<p>二次杆第二次回收的单次水动能差从 {a:+.5f} 变为 {b:+.5f} µJ，符号对步长敏感。更可靠的是总量与量级，不是每个接近零的单次符号。</p>')
    result.append('<h3>两种模型本身相差多少？</h3><p>下表比较同一时刻、同材料位置的两个解，不是冻结合边引起的位移。缆形差取全缆材料结点与 513 个均匀采样点的最大间距；张力和水动能均为二次杆减 DER。</p>')
    result.append(grid(["时刻 / s（换网格后或末帧）","最大缆形差 / mm","末端间距 / mm","首 0.25 m 张力差 / N","整缆水动能差 / µJ"],[
        [f'{float(r["time"]):.3f}',f'{1000*float(r["max_material_separation_m"]):.4f}',f'{1000*float(r["tip_separation_m"]):.4f}',
         f'{float(r["rod_minus_der_band_N"]):+.5f}',f'{1e6*float(r["rod_minus_der_water_J"]):+.5f}'] for r in cr if r["phase"]!="before"]))
    result.append('<p>三次回收后的模型间缆形差并未逐次放大。末帧的首段平均张力仍有约 0.125 N 的空间离散差：DER 给整条 0.5 m 首边一个值，二次杆能表示这条边内的张力变化；这不是把六次张力跳量相加的结果。</p><p><a href="base/comparison.csv">两模型事件前、事件后及末帧的原始差值</a> · <a href="base/budget.json">主步长累计账</a> · <a href="half/budget.json">半步长累计账</a></p></section>')
    return ''.join(result)


def render(root):
    base=root/"base";events=rows(base/"events.csv")
    def timekey(r):return round(float(r["time"]),7)
    half={(r["model"],timekey(r)):r for r in rows(root/"half/events.csv")}
    hist=rows(base/"history.csv")
    times=sorted({timekey(r) for r in events})
    multi=len(times)>2
    tags=("DER","rod")
    def traces(key,t0=None):
        data=[]
        for tag in tags:
            points=[]
            for r in hist:
                if r["model"]!=tag:continue
                t=float(r["time"])
                if t0 is not None and abs(t-t0)>.10000001:continue
                if any(abs(t-te)<1e-9 for te in times) and r["phase"]=="step":continue
                x=(t-t0)*1000 if t0 is not None else t
                points.append((0. if t0 is not None and abs(x)<1e-6 else x,float(r[key])))
            data.append((tag,points))
        return data
    def num(r,k):return float(r[k])
    def jump(r,k):return num(r,"post_"+k)-num(r,"pre_"+k)
    def pair(r,k,fmt):return (fmt+" → "+fmt).format(num(r,"pre_"+k),num(r,"post_"+k))
    full=plot(traces("inlet_N"),"N","时间 / s",times)+plot(traces("water_J"),"J","时间 / s",times)
    sections=[]
    profile=rows(base/"event_profile.csv")
    for i,t0 in enumerate(times):
        kind=next(r["event"] for r in events if timekey(r)==t0)
        label=("释放" if kind=="release" else "回收")+(" "+str(i%(len(times)//2)+1) if multi else "")
        table=""
        for tag in tags:
            r=next(r for r in events if r["model"]==tag and timekey(r)==t0)
            small=half[tag,t0]
            table+="<tr>"+ "".join(f"<td>{cell}</td>" for cell in [
                "二次杆" if tag=="rod" else "DER",pair(r,"inlet_N","{:.4f}"),pair(r,"band_N","{:.4f}"),
                pair(r,"water_J","{:.9f}"),f'{float(r["delta_water_J"]):+.3e}',
                f'{1000*float(r["shape_jump_m"]):.4g}',f'{jump(small,"inlet_N"):+.5f}'])+"</tr>"
        head="<tr>"+"".join("<th>"+s+"</th>" for s in ["单元","缆口读数前 → 后 / N","首 0.25 m 平均前 → 后 / N","附加水动能前 → 后 / J","水动能差 / J","最大形变 / mm","半步长缆口跳量 / N"])+"</tr>"
        sections.append(f'<section><h2>{t0:.3f} s · {label}</h2><div class="scroll"><table>{head}{table}</table></div>')
        if kind=="release":
            sections.append("<p>二次杆插点保留了原中心线，但新子跨会重新采样伸长，拟合各自的轴向应变。几何不跳，不代表从应变算出的点张力也不跳。首 0.25 m 的平均跳量比缆口点值小。这是离散模型的变化，不是给缆口施加了一次真实冲击。</p>")
        elif not multi:
            sections.append("<p>二次杆这次没有把旧曲线直接拉直。删点后能描述缆形的自由度少了一个，因此同材料位置仍有小幅变动。半步长下缆口跳量保持很小，但相对变化不小，不应把主步长的毫牛数当作准确值。</p>")
        if multi:sections.append('<details'+(' open' if i==2 else '')+'><summary>展开或收起本次事件曲线（前后各 100 ms）</summary>')
        for k,title,unit in [("inlet_N","缆口轴向张力","N"),("band_N","同一材料段平均张力","N"),("water_J","整缆附加水动能","J")]:
            sections.append("<h3>"+title+" · 事件前后各 100 ms</h3>"+plot(traces(k,t0),unit,"相对事件时间 / ms",(0.,),True))
        if kind=="retrieval":
            dp=[(tag,[(num(r,"distance_m"),num(r,"displacement_mm")) for r in profile
                      if timekey(r)==t0 and r["model"]==tag]) for tag in tags]
            sections.append("<h3>删点瞬间，原来那段缆移动了多少？</h3>"+plot(dp,"位置变化 / mm","事件时距缆口 / m"))
        sections.append(("</details>" if multi else "")+"</section>")
    frames={}
    for r in rows(base/"shape.csv"):
        key=(round(num(r,"time"),8),r["phase"])
        f=frames.setdefault(key,[[],[]])
        f[tags.index(r["model"])].append([round(num(r,"x"),7),round(num(r,"z"),7)])
    sequence=[]
    for (t,phase),xy in sorted(frames.items(),key=lambda p:(p[0][0],["before","after","step"].index(p[0][1]))):
        sequence.append([t,phase,*xy])
    page=Path(__file__).with_name("template.html").read_text(encoding="utf-8")
    stages=[1,8,50,57] if multi else [1,3,45,47]
    for k,v in [("FULL",full),("EVENTS","".join(sections)),("FRAMES",json.dumps(sequence,separators=(",",":"))),
                ("NAME","静水三放三收" if multi else "静水一放一收"),
                ("STROKE","1–8 s 放出 1.35 m，停缆至 50 s，50–57 s 收回 1.35 m，随后计算至 80 s。" if multi else
                 "1–3 s 放出 0.35 m，停缆至 45 s，再用 2 s 收回相同长度。"),
                ("STAGES",json.dumps(stages)),("EXTENT","4.5" if multi else "3.5"),("BUDGET",budget_section(root) if multi else ""),
                ("FINDING","三次回收的水动能跳量合计很小；二次杆第三次放点的张力跳量最大，恰在卸载期，不能解释为前两次误差相加。" if multi else
                 "二次杆放点时缆形没有可辨变化，但缆口点张力上跳；收点时缆形和附加水动能均有微小变化。")]:
        page=page.replace("@"+k+"@",v)
    (root/"report.html").write_text(page,encoding="utf-8")


if __name__=="__main__":
    render(Path(sys.argv[1]))
