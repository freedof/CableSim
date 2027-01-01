"""Add the full-step impact audit to the stand-alone Chinese report."""
import csv
import json
import math
from pathlib import Path
import sys
from transient import IMPACT, write


def impacts(root,main):
    meta=json.loads((root/'manifest.json').read_text())
    if meta['sha256']!=main['sha256'] or meta['inputs']!=main['inputs'] or meta['moordyn']!=main['moordyn']:
        raise ValueError('Different impact baseline')
    rows=[]
    for n,dt in IMPACT:
        group=[r for r in meta['runs'] if r['n']==n and r['dt']==dt]
        if [g['model'] for g in group]!=['moor','der-axial'] or any(g['rc'] for g in group):
            raise ValueError('Missing impact run')
        summary={'n':n,'step_ms':dt*1000}
        series=[]
        for r,file,field,name in zip(group,['trace.csv','raw/summary_history.csv'],
                                     ['normal','max_contact_normal_force'],['md','local']):
            with (root/r['path']/file).open() as f:
                trace=[(float(row['time']),float(row[field])) for row in csv.DictReader(f)]
            if len(trace)!=1+round(.25/dt) or not all(abs(t-i*dt)<.00000051 and math.isfinite(f)
                                                     for i,(t,f) in enumerate(trace)):
                raise ValueError('Impact sampling mismatch')
            force=[f for t,f in trace]
            peak=max(force)
            summary[name+'_peak_N']=peak
            summary[name+'_peak_ms']=force.index(peak)*dt*1000
            summary[name+'_impulse_Ns']=dt*(sum(force)-.5*(force[0]+force[-1]))
            series.append(force)
        summary['gap_N']=abs(summary['local_peak_N']-summary['md_peak_N'])
        summary['chart']=[[i*dt*1000,m,l] for i,(m,l) in enumerate(zip(*series,strict=True))]
        rows.append(summary)
    with (root/'peaks.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=[k for k in rows[0] if k!='chart'],extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    return rows


def render(root):
    data=json.loads((root/'plot_data.json').read_text())
    data['impact']=impacts(root/'impact',data['manifest'])
    template=Path(__file__).with_name('transient.html').read_text(encoding='utf-8')
    payload=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(',',':')).replace('<',r'\u003c')
    (root/'report.html').write_text(template.replace('__DATA__',payload),encoding='utf-8')


if __name__=='__main__':
    render(Path(sys.argv[1]).resolve())
