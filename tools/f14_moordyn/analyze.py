"""Reduce independent solver files at the same material stations and times."""
import csv
from itertools import groupby
import json
import math
from pathlib import Path
import sys

from compare import L, EA, RHO, G, D, CN, CT, AN, AT, W, MASS, SAMPLE, MATRIX, MODELS, ROOT, cable, write


def require(test, message):
    if not test:
        raise ValueError(message)


def reference(u, n):
    # Uniform flow, straight line in equilibrium. Normal balance determines the angle;
    # integrating the tangential load from the free tip gives T(s).
    k = .5*RHO*CN*D*u*u
    x = 2*k/(W + math.hypot(W, 2*k))
    z = math.sqrt(1-x*x)
    q = W*z + .5*RHO*CT*math.pi*D*u*u*x*x
    arc = [s + q*(L*s - .5*s*s)/EA for s in (i*L/n for i in range(n+1))]
    return dict(pos=[[x*s, 0., -z*s] for s in arc],
                ten=[q*(L-(i+.5)*L/n) for i in range(n)],
                q=q, angle=math.degrees(math.asin(x)), extension=1000*(arc[-1]-L))


def read_json(file):
    return json.loads(file.read_text(encoding='utf-8'))


def frames(path, key='time'):
    with path.open(newline='', encoding='utf-8-sig') as stream:
        for t, rows in groupby(csv.DictReader(stream), lambda row: float(row[key])):
            yield t, list(rows)


def vector(row, fields):
    return [float(row[key]) for key in fields]


def relative(rows):
    points = [vector(r,'xyz') for r in rows]
    return [[a-b for a,b in zip(p,points[0])] for p in points]


def read_frames(path, run):
    n, model = run['n'], run['model']
    if model != 'moor':
        require(read_json(path/'input.json')==cable(model,run['u'],n,run['dt'],run['end']), 'input drift')
    if model == 'moor':
        cfg = read_json(path/'settings.json')
        require(cfg['step']==run['dt'] and cfg['n']==n and cfg['length']==L and cfg['ea']==EA
                and 'implicit Euler' in cfg['scheme'], 'MoorDyn settings mismatch')
        for t, rows in frames(path/'history.csv'):
            require([int(r['i']) for r in rows]==list(range(n+1)), 'MoorDyn ordering')
            pos = relative(rows)
            ten = [EA*max(0., math.dist(a,b)*n/L-1) for a,b in zip(pos,pos[1:])]
            direct = math.hypot(*vector(rows[0], ('tx','ty','tz')))
            if t==run['end']:
                require(abs(sum(float(r['wz']) for r in rows)+L*W)<1e-8, 'wet weight mismatch')
                require(abs(ten[0]-direct)<1e-5, 'MoorDyn endpoint check')
                run['native_gap_n']=abs(ten[0]-direct)
                run['drag_x_n']=sum(float(r['fx']) for r in rows)
                ref=reference(run['u'],n)
                expected=ref['q']*L*math.sin(math.radians(ref['angle']))
                require(abs(run['drag_x_n']-expected)<1e-4, 'unexpected horizontal drag')
            yield t,pos,ten,direct
    elif model=='quadratic-rod':
        for t,rows in frames(path/'raw/shape.csv','time_s'):
            require(len(rows)==8*n+1, 'rod sample count')
            require(all(abs(float(r['material'])-i*L/(8*n))<1e-6 for i,r in enumerate(rows)), 'rod stations')
            pos=relative(rows[::8])
            ten=[float(row['tension_N']) for row in rows[4::8]]
            if t==run['end']:
                run['rod_end_n']=float(rows[0]['tension_N'])
            yield t,pos,ten,ten[0]
    else:
        cfg=read_json(path/'raw/case.json')
        expected=read_json(path/'input.json')
        require(all(math.isclose(cfg['line'][k],v,rel_tol=5e-6) for k,v in expected['line'].items())
                and cfg['current_velocity']==[run['u'],0,0] and cfg['rho_water']==RHO and
                cfg['dt']==run['dt'] and cfg['ds']==L/n and not cfg['seabed_enabled'], 'configuration drift')
        require(cfg['compression']=='TensionOnly' and cfg['line']['added_mass_enabled']
                and not cfg['consistent_mass_enabled'] and cfg['line']['EI']==0, 'unexpected local settings')
        nodes=frames(path/'raw/nodes_history.csv')
        edges=frames(path/'raw/edges_history.csv')
        for (t,rows),(te,es) in zip(nodes,edges,strict=True):
            require(t==te and all(abs(float(r['s'])-i*L/n)<1e-6 for i,r in enumerate(rows))
                    and all(abs(float(r['s_mid'])-(i+.5)*L/n)<1e-6 for i,r in enumerate(es)), 'local stations')
            ten=[float(r['tension']) for r in es]
            yield t,relative(rows),ten,ten[0]


def reduce_run(base, run, limits):
    path=base/run['path']
    if run['rc']:
        run['error']=(path/'run.log').read_text(encoding='utf-8',errors='replace')[-300:].strip()
        summary=path/'raw/summary.json'
        if summary.exists():
            run['stop']=read_json(summary)['final_time']
        return
    if run['model']!='moor':
        summary=read_json(path/'raw/summary.json')
        require(summary['completed'] and abs(summary['final_time']-run['end'])<1e-8, 'incomplete local case')
    history=[]
    window=[]
    n=run['n']
    for k,(t,pos,ten,top) in enumerate(read_frames(path,run)):
        require(len(pos)==n+1 and len(ten)==n and abs(t-k*SAMPLE)<1e-8, 'output grid mismatch')
        require(all(math.isfinite(v) for p in pos for v in p) and
                all(math.isfinite(v) and v>=0 for v in [*ten,top]), 'invalid state')
        history.append([t, pos[-1][0], pos[-1][2], top])
        if t>=run['end']-limits['window_s']:
            window.append((pos,ten))
    require(len(history)==round(run['end']/SAMPLE)+1, 'incomplete output')
    drift=max(math.dist(a,b) for ps,_ in window for a,b in zip(ps,pos))*1000
    swing=max(max(v)-min(v) for v in zip(*(ts for _,ts in window)))
    run.update(pos=pos,ten=ten,history=history,drift_mm=drift,swing_n=swing)
    run['settled']=drift<=limits['drift_mm'] and swing<=limits['swing_n']


def evaluate(run, ref, moor, limits):
    if run['rc']:
        run['status']='failed'
        return
    limit=limits['current_position_mm' if run['u'] else 'still_position_mm']
    passed=True
    for other,name in ((ref,'ref'),(moor,'md')):
        dx=[math.dist(a,b)*1000 for a,b in zip(run['pos'],other['pos'],strict=True)]
        df=[a-b for a,b in zip(run['ten'],other['ten'],strict=True)]
        run[name+'_mm']=max(dx)
        run[name+'_n']=max(map(abs,df))
        passed &= max(dx)<=limit and max(map(abs,df))<=limits['tension_n']
    run['history_mm']=max(1000*math.hypot(a[1]-b[1],a[2]-b[2]) for a,b in
                          zip(run['history'],moor['history'],strict=True))
    sample=max(range(len(run['history'])),key=lambda i: abs(run['history'][i][3]-moor['history'][i][3]))
    run['history_n']=abs(run['history'][sample][3]-moor['history'][sample][3])
    run['gap_time_s']=run['history'][sample][0]
    run['status']=('pass' if passed else 'out') if run['settled'] and moor['settled'] else 'unsettled'


def main(base):
    data=read_json(base/'manifest.json')
    params=data['parameters']
    require(abs((MASS-RHO*math.pi*D**2/4)*G-W)<1e-12 and params['d']==D and params['EA']==EA
            and params['length']==L and params['rho']==RHO and params['wet']==W
            and params['Cd_n']==CN and params['Cd_t']==CT and params['Ca_n']==AN and params['Ca_t']==AT
            and params['mass']==MASS and params['g']==G, 'physical parameters differ')
    runs=data['runs']
    limits=data['limits']
    groups=[]
    for n,dt in MATRIX:
        for u in (0.,.3):
            subset=[r for r in runs if (r['n'],r['dt'],r['u'])==(n,dt,u)]
            require([r['model'] for r in subset]==(MODELS[:-1] if u else MODELS), 'incomplete matrix')
            ref=reference(u,n)
            for run in subset:
                reduce_run(base,run,limits)
                evaluate(run,ref,subset[0],limits)
                print(run['path'],run['status'],*(f'{run[x]:.4g}' for x in
                      ('md_mm','md_n','drift_mm','swing_n') if x in run))
            groups.append(dict(n=n,dt=dt,u=u,ref=ref,runs=subset))
    columns=['model','u','n','dt','end','status','stop','tip_x_m','tip_z_m','first_n','md_mm','md_n',
             'ref_mm','ref_n','drift_mm','swing_n','history_mm','history_n','native_gap_n','rod_end_n',
             'gap_time_s','drag_x_n','path','error']
    with (base/'metrics.csv').open('w',newline='',encoding='utf-8-sig') as stream:
        writer=csv.DictWriter(stream,fieldnames=columns,extrasaction='ignore')
        writer.writeheader()
        for r in runs:
            if not r['rc']:
                r.update(tip_x_m=r['pos'][-1][0],tip_z_m=r['pos'][-1][2],first_n=r['ten'][0])
            writer.writerow(r)
    data.pop('runs')
    data['groups']=groups
    write(base/'comparison.json',data)
    template=ROOT/'report.html'
    if template.exists():
        payload=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(',',':')).replace('<',r'\u003c')
        (base/'report.html').write_text(template.read_text(encoding='utf-8').replace('__DATA__',payload),encoding='utf-8')
    if any(r['status']!='pass' for r in runs):
        raise SystemExit('Review non-passing runs in metrics.csv')


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve())
