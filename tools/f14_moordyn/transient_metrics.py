"""Read the isolated F14 histories and score on the common output times."""
from bisect import bisect_right
import csv
import json
import math
from itertools import groupby
from pathlib import Path
import sys
from transient import L, Z0, W, EA, K, BED_GAP, TESTS, MESHES, target, deployed, write

# Frame fields: time, tow x, tip x, z, top segment tension, length, segments,
# bottom force, penetration, max absolute interior curvature, |y|, first rest length
def load_frames(root,r):
    path=root/r['path']
    key,n=r['key'],r['n']
    events=[]
    if r['rc']:
        raise ValueError(str(path)+' failed; see run.log')
    if r['model']=='moor':
        with (path/'trace.csv').open() as f:
            rows=csv.reader(f)
            next(rows)
            data=[list(map(float,row)) for row in rows]
        for row in data:
            row.append(row[5]/n)
    else:
        raw=path/'raw'
        summary=json.loads((raw/'summary.json').read_text())
        cfg=json.loads((raw/'case.json').read_text())
        if not summary['completed'] or cfg['line']['EI']!=TESTS[key][3] or cfg['seabed_enabled']!=(key=='bed'):
            raise ValueError('Invalid configuration '+str(path))
        data=[]
        with (raw/'nodes_history.csv').open() as nodes,(raw/'summary_history.csv').open() as summary_file:
            groups=groupby(csv.reader(nodes),key=lambda row:row[0])
            next(groups)
            for (step,iterator),sr in zip(groups,csv.DictReader(summary_file),strict=True):
                points=list(iterator)
                first,last=points[0],points[-1]
                t=float(sr['time'])
                count=int(sr['topology_event_count'])
                if step!=sr['step'] or t!=float(first[1]) or int(sr['contact_node_count'])>1:
                    raise ValueError('Incompatible output at '+step)
                if count>len(events):
                    delta=len(points)-1-data[-1][6]
                    if count!=len(events)+1 or abs(delta)!=1:
                        raise ValueError('Missing event at '+step)
                    events.append([float(sr['topology_event_time']),'release' if delta>0 else 'retrieval'])
                data.append([t,float(first[4]),float(last[4]),float(last[6]),float(sr['fairlead_tension']),
                             float(sr['payout_deployed_length']) if key=='payout' else L,len(points)-1,
                             float(sr['max_contact_normal_force']),float(sr['max_contact_penetration']),
                             max(abs(float(row[10])) for row in points[1:-1]),
                             max(abs(float(row[5])) for row in points),
                             float(sr['payout_first_edge_rest_length']) if key=='payout' else L/n])
        if len(events)!=summary['topology_event_count']:
            raise ValueError('Missing topology history')
        if key=='payout' and any(summary['payout_node_'+k+'_count']!=sum(e[1]==k for e in events)
                                 for k in ('release','retrieval')):
            raise ValueError('Counter mismatch')
    end,spacing,speed,_,_=TESTS[key]
    if not all(math.isfinite(val) for row in data for val in row) or data[0][0]!=0 or data[-1][0]!=end:
        raise ValueError('Nonfinite or incomplete history '+str(path))
    if max(row[10] for row in data)>1e-8 or max(abs(row[1]-target(row[0],speed)[0]) for row in data)>1e-5:
        raise ValueError('Motion mismatch '+str(path))
    if key!='payout':
        if len(data)!=round(end/spacing)+1 or any(abs(row[0]-i*spacing)>1e-8 for i,row in enumerate(data)):
            raise ValueError('Frame alignment '+str(path))
    return data,events


def align(rows, reference):
    times=[r[0] for r in rows]
    result=[]
    for ref in reference:
        t=ref[0]
        i=bisect_right(times,t)-1
        a=rows[i]
        if a[0]==t:
            result.append(a)
            continue
        b=rows[i+1]
        f=(t-a[0])/(b[0]-a[0])
        # Do not interpolate across a change in the material interval.
        result.append([t]+[a[k] if k in (6,11) or (k==4 and a[6]!=b[6]) else
                           a[k]+f*(b[k]-a[k]) for k in range(1,len(a))])
    return result


def peaks(rows):
    # Successive positive excursions relative to the stopped fairlead.
    waves=[]
    for positive,items in groupby((r for r in rows if r[0]>=16), lambda r:r[2]>r[1]):
        swing=list(items)
        if positive and swing[-1][0]<rows[-1][0] and swing[0][0]>16:
            p=max(swing,key=lambda r:r[2]-r[1])
            waves.append([p[0],1000*(p[2]-p[1])])
    if len(waves)<3:
        raise ValueError('Insufficient full cycles')
    return waves


def measure(root,group,limits):
    first,second=group
    md,_=load_frames(root,first)
    raw,events=load_frames(root,second)
    key=first['key']
    local=align(raw,md) if key=='payout' else raw
    a,b=md,local
    result=dict(key=key,n=first['n'],dt=first['dt'],events=events)
    checks={}
    def test(k,x):
        checks[k]=x
    if key in ('swing','no_drag'):
        m,l=peaks(a),peaks(b)
        if len(m)!=len(l):
            raise ValueError('Peak count mismatch')
        for tag,ex in [('md',m),('local',l)]:
            result[tag+'_peaks']=ex
            result[tag+'_period']=(ex[-1][0]-ex[0][0])/(len(ex)-1)
            result[tag+'_retained_pct']=100*ex[-1][1]/ex[0][1]
        test('period_pct',100*abs(result['local_period']/result['md_period']-1))
        test('swing_peak_mm',abs(m[0][1]-l[0][1]))
        test('envelope_mm',max(abs(p[1]-q[1]) for p,q in zip(m,l)))
    elif key in ('tow','bend'):
        parts=[]
        for start,stop in [(12,13),(13,15),(15,16),(16,26)]:
            pairs=[(m,l) for m,l in zip(a,b,strict=True) if start<=m[0]<=stop]
            p,q=[max((z[i] for z in pairs),key=lambda r:r[4]) for i in (0,1)]
            parts.append(dict(start=start,stop=stop,md_peak=p[4],local_peak=q[4],md_time=p[0],local_time=q[0],
                              rms=math.sqrt(sum((m[4]-l[4])**2 for m,l in pairs)/len(pairs)),
                              distance=1000*max(math.hypot(m[2]-l[2],m[3]-l[3]) for m,l in pairs)))
        result['parts']=parts
        test('tow_tip_mm',max(p['distance'] for p in parts))
        test('tow_peak_N',max(abs(p['local_peak']-p['md_peak']) for p in parts))
        test('tow_tension_rms_N',max(p['rms'] for p in parts))
        if key=='bend':
            result.update(md_curv=max(r[9] for r in a),local_curv=max(r[9] for r in b))
            if min(result['md_curv'],result['local_curv'])<=0:
                raise ValueError('Inactive bending')
    elif key=='bed':
        # Unilateral tip spring in equilibrium, T(s) = w(L-s) - R.
        ref=(W*L*L/(2*EA)-BED_GAP)/(1/K+L/EA)
        result['ref']=ref
        for tag,rows in [('md',a),('local',b)]:
            result[tag+'_contact_ms']=1000*next(r[0] for r in rows if r[7]>0)
            p=max(rows,key=lambda r:r[7])
            result[tag+'_peak_N']=p[7]
            result[tag+'_peak_ms']=1000*p[0]
            result[tag+'_final_N']=rows[-1][7]
            result[tag+'_depth_um']=rows[-1][8]*1e6
        test('bed_peak_N',abs(result['local_peak_N']-result['md_peak_N']))
        test('bed_final_N',max(abs(a[-1][7]-b[-1][7]),abs(a[-1][7]-ref),abs(b[-1][7]-ref)))
        test('bed_time_ms',abs(result['local_contact_ms']-result['md_contact_ms']))
    else:
        test('payout_length_mm',1000*max(abs(r[5]-deployed(r[0])) for rows in (a,raw) for r in rows))
        stops=[]
        for t in (12,30,48):
            # Last sample on or before the end of each hold. Compare support proxies
            # only for static, straight, submerged spans without a tip load.
            p,q=[next(r for r in reversed(rows) if r[0]<=t) for rows in (a,raw)]
            stops.append(dict(t=t,md_first=p[11],local_first=q[11],md_T=p[4],local_T=q[4],
                              md_support=p[4]+W*p[11]/2,local_support=q[4]+W*q[11]/2,
                              md_depth=Z0-p[3],local_depth=Z0-q[3],target=deployed(t)))
        result.update(stops=stops,md_segments=a[-1][6],local_segments=b[-1][6],
                      motion_tip_mm=max(abs(m[3]-l[3])*1000 for m,l in zip(a,b) if m[0]>=12))
        test('payout_stop_mm',1000*max(abs(p['local_depth']-p['md_depth']) for p in stops))
        test('payout_stop_N',max(max(abs(p['md_support']-p['local_support']),
                                     abs(p['md_support']-W*p['target']),abs(p['local_support']-W*p['target'])) for p in stops))
        if not events or raw[-1][6]!=raw[0][6] or sum(kind=='release' for _,kind in events)!=len(events)/2:
            raise ValueError('Unexpected topology events '+str(events))
    result['checks']=checks
    result['failed']=[k for k,v in checks.items() if v>limits[k]]
    result['status']='outside' if result['failed'] else 'pass'
    # Each row: time followed by paired fields xTip, zTip, T, L, normal, curvature.
    chart=[]
    for m,l in zip(a,b,strict=True):
        if key in ('swing','no_drag','tow','bend','payout') and m[0]<12:
            continue
        chart.append([round(m[0],6)]+[round(v[k],10) for k in (2,3,4,5,7,9) for v in (m,l)])
    result['chart']=chart
    return result


def main(root):
    manifest=json.loads((root/'manifest.json').read_text())
    metrics=[]
    for pair,items in groupby(manifest['runs'],lambda r:(r['key'],r['n'],r['dt'])):
        rows=list(items)
        if len(rows)!=2:
            raise ValueError(str(pair)+' incomplete')
        r=measure(root,rows,manifest['limits'])
        print(pair,r['status'],{k:round(v,7) for k,v in r['checks'].items()},flush=True)
        metrics.append(r)
    if {(r['key'],r['n'],r['dt']) for r in metrics}!={(k,n,dt) for k in TESTS for n,dt in MESHES}:
        raise ValueError('Incomplete test matrix')
    for r in metrics:
        if r['key']=='bend':
            control=next(p for p in metrics if p['key']=='tow' and (r['n'],r['dt'])==(p['n'],p['dt']))
            for j,label in [(1,'md'),(2,'local')]:
                r[label+'_EI_mm']=1000*max(abs(x[j]-y[j]) for x,y in zip(control['chart'],r['chart'],strict=True))
    small=[{k:v for k,v in r.items() if k!='chart'} for r in metrics]
    write(root/'metrics.json',small)
    with (root/'checks.csv').open('w',encoding='utf-8-sig',newline='') as f:
        out=csv.writer(f)
        out.writerow(['test','segments','dt_s','metric','difference','limit','status'])
        for r in metrics:
            for k,v in r['checks'].items():
                limit=manifest['limits'][k]
                out.writerow([r['key'],r['n'],r['dt'],k,v,limit,'pass' if v<=limit else 'outside'])
    write(root/'plot_data.json',dict(manifest=manifest,results=metrics))
    if any(r['failed'] for r in metrics):
        raise SystemExit('One or more screening limits exceeded; see checks.csv')


if __name__=='__main__':
    main(Path(sys.argv[1]).resolve())
