"""Render a self-contained Chinese comparison from the two solver outputs."""
import argparse
import json
from pathlib import Path
from compare import compare


def chart(series, columns, window, ymax, unit):
    lo, hi = window
    selected = [r for r in series if lo <= r[0] <= hi]
    x = lambda t: 55+720*(t-lo)/(hi-lo)
    y = lambda v: 179-155*v/ymax
    out = ['<svg viewBox="0 0 802 213" role="img" aria-label="两种单元的时间历程">']
    for i in range(5):
        v = ymax*i/4
        out.append(f'<path class="grid" d="M55 {y(v)}H775"/><text x="47" y="{y(v)+4}" text-anchor="end">{v:g}</text>')
    for j in range(8):
        t = lo+(hi-lo)*j/7
        out.append(f'<text text-anchor="middle" x="{x(t)}" y="198">{t:g}</text>')
    out += [f'<text x="8" y="14">{unit}</text><text x="786" y="198">s</text>']
    for col, css in columns:
        points = " ".join(f"{x(r[0]):.2f},{y(r[col]):.2f}" for r in selected)
        out.append(f'<polyline class="{css}" points="{points}"/>')
    return "".join(out)+'</svg>'


def render(root):
    data, frames = compare(root, shapes=True)
    html = Path(__file__).with_name("template.html").read_text(encoding="utf-8")
    charts = [("DEPTH",[(1,"der"),(2,"rod")],(0,70),3.2,"m"),
              ("TENSION",[(3,"der"),(4,"rod"),(5,"point")],(0,70),28,"N"),
              ("DETAIL",[(3,"der"),(4,"rod"),(5,"point")],(10,24),4,"N")]
    for name,cols,win,lim,unit in charts:
        # Leave headroom if a future run exceeds the nominal range.
        maximum=max(r[j] for r in data if win[0]<=r[0]<=win[1] for j,_ in cols)
        html=html.replace("@"+name+"@",chart(data,cols,win,max(lim,round(maximum+.51)),unit))
    selected=(0,.25,5,7.5,10,15,20,35,70)
    table="".join("<tr>"+f'<td><button data-t="{t}">{t:g}</button></td>'+
                  "".join(f"<td>{v:.3f}</td>" for v in [row[6],*row[1:6]])+"</tr>"
                  for t in selected for row in [data[round(t/.025)]])
    html=html.replace("@ROWS@",table).replace("@FRAMES@",json.dumps(frames,separators=(",",":")))
    html=html.replace("@READINGS@",json.dumps([[round(v,6) for v in r] for r in data[::5]],separators=(",",":")))
    for a,b,tag in [(1,2,"DEP"),(3,4,"TEN")]:
        r=max(data,key=lambda r:abs(r[a]-r[b]))
        html=html.replace("@MAX"+tag+"@",f"{abs(r[a]-r[b]):.4f}").replace("@TIME"+tag+"@",f"{r[0]:.3f}")
    (root/"report.html").write_text(html,encoding="utf-8")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("directory",type=Path)
    render(p.parse_args().directory)
