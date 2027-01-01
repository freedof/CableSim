"""Dynamic F14 comparisons. Run all cases in a fresh directory, not the workbench."""
import argparse
import csv
import hashlib
import json
import math
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from compare import cable, L, EA, MASS, D, RHO, G, W, AN, AT, CN, CT, Z0, write

HERE = Path(__file__).resolve()
BED_GAP, K = .000425, 3000.
PAYOUT = [(0,0),(12,0),(13,1),(17,1),(18,0),(30,0),(31,-1),(35,-1),(36,0),(48,0)]
# end time, output spacing, peak tow speed, EI, drag enabled
TESTS = {'swing': (56,.01,.04,0,True), 'no_drag': (56,.01,.04,0,False),
         'tow': (26,.005,.30,0,True), 'bend': (26,.005,.30,.1,True),
         'bed': (16,.001,0,0,True), 'payout': (48,.005,0,0,True)}
MESHES = [(12,.0005),(12,.00025),(24,.00025)]
IMPACT = [(n,.0005/(2**j)) for n in (12,24) for j in range(5) if not (n==24 and j==0)]
LIMITS = dict(period_pct=2, swing_peak_mm=2, envelope_mm=2, tow_tip_mm=5,
              tow_peak_N=.05, tow_tension_rms_N=.02, bed_peak_N=.02, bed_final_N=.002,
              bed_time_ms=2, payout_length_mm=.01, payout_stop_mm=.5, payout_stop_N=.005)


def ramp(t, flat):
    # Unit speed with a one-second linear acceleration and deceleration.
    if t <= 0:
        return 0.,0.
    if t < 1:
        return .5*t*t,t
    if t <= flat+1:
        return t-.5,1.
    if t < flat+2:
        return flat+1-.5*(flat+2-t)**2,flat+2-t
    return flat+1.,0.


def target(t,speed):
    x,v = ramp(t-12,2)
    return speed*x,speed*v


def deployed(t):
    return L+.0625*(ramp(t-12,4)[0]-ramp(t-30,4)[0])


def scenario(key,dt,impact):
    if impact:
        if key!='bed':
            raise ValueError('Impact series is for the bed only')
        return .25,dt,0,0,True
    return TESTS[key]


def make_case(key,n,dt,path,model,impact):
    end,sample,speed,ei,drag=scenario(key,dt,impact)
    cfg=cable(model,0,n,dt,end)
    cfg['output']['history_interval']=round(sample/dt)
    cfg['line'].update(EI=ei,Cd_n=CN if drag else 0.,Cd_t=CT if drag else 0.)
    if speed:
        cfg['boundary']['kind']='prescribed-motion'
        cfg['boundary']['tow_point']['motion']={'kind':'csv','csv':'motion.csv'}
        with (path/'motion.csv').open('w',newline='') as f:
            out=csv.writer(f)
            out.writerow(['time','x','y','z','vx','vy','vz'])
            for t in [0.]+[12+j*dt for j in range(round(4/dt)+1)]+[end]:
                x,v=target(t,speed)
                out.writerow([t,x,0,Z0,v,0,0])
    if key=='bed':
        cfg['environment']['seabed']={'enabled':True,'z':Z0-L-BED_GAP}
        cfg['contact']={'normal':{'stiffness':K,'damping':0},'friction':{'enabled':False}}
    if key=='payout':
        # Automatic event substeps count against the same overall step budget.
        cfg['time']['max_steps']*=3
        cfg['topology']={'kind':'payout-retrieval','payout_retrieval':{
            'speed':.0625,'speed_time_function':{'kind':'piecewise-linear','points':PAYOUT},
            'initial_first_edge_length':L/n,'min_first_edge_length':.5*L/n,
            'event_substepping_enabled':True,'material_transport_enabled':True,
            'bidirectional_transport_enabled':True,'water_collinear_events_enabled':True,
            'retrieval_merge_policy':'direct-2deg'}}
    write(path/'case.json',cfg)


def moor(key,n,dt,impact):
    import moordyn as md
    import cmoordyn
    end,sample,speed,ei,drag=scenario(key,dt,impact)
    depth=L-Z0+BED_GAP if key=='bed' else 100.
    # In the bed test only the tip (half a segment) contacts the bottom.
    kb=K/(D*.5*L/n) if key=='bed' else 0.
    Path('line.txt').write_text(f"""---------------- MoorDyn Input File -------------------
F14 dynamic comparisons
---------------- LINE TYPES -----------------
TypeName Diam Mass/m EA BA/-zeta EI Cd Ca CdAx CaAx
(name) (m) (kg/m) (N) (N-s/-) (N-m^2) (-) (-) (-) (-)
cable {D} {MASS} {EA} 0 {ei} {CN if drag else 0} {AN} {CT if drag else 0} {AT}
---------------- POINT PROPERTIES ----------------
ID Type X Y Z Mass Volume CdA Ca
(#) (-) (m) (m) (m) (kg) (m^3) (m^2) (-)
1 Free 0 0 {Z0-L} 0 0 0 0
2 {'Vessel' if speed else 'Fixed'} 0 0 {Z0} 0 0 0 0
---------------- LINES -----------------
ID LineType AttachA AttachB UnstrLen NumSegs LineOutputs
(#) (name) (#) (#) (m) (-) (-)
1 cable 1 2 {L} {n} -
---------------- OPTIONS ----------------
{dt} dtM
beuler6 tScheme
{G} g
{RHO} WtrDnsty
{depth} WtrDpth
{kb} kBot
0 cBot
0 WaveKin
0 Currents
0 TmaxIC
0 writeLog
1 disableOutTime
---------------- END ----------------
""",encoding='ascii')
    s=md.Create('line.txt')
    try:
        x=[0.,0.,Z0] if speed else []
        v=[0.,0.,0.] if speed else []
        md.Init(s,x,v)
        line=md.GetLine(s,1)
        if cmoordyn.get_dt(s)!=dt or md.GetLineN(line)!=n:
            raise ValueError('MoorDyn integration settings mismatch')
        write(Path('settings.json'),dict(dt=cmoordyn.get_dt(s),scheme=str(cmoordyn.get_tscheme(s)),n=n))
        with open('trace.csv','w',newline='') as stream:
            writer=csv.writer(stream)
            writer.writerow(['time','top','tip','z','tension','length','count','normal','penetration','curve','max_y'])
            for k in range(round(end/sample)+1):
                t=k*sample
                if k and ((speed and 12<t<=16) or
                          (key=='payout' and (12<t<=18 or 30<t<=36))):
                    for j in range(round(sample/dt)):
                        t0=(k-1)*sample+j*dt
                        if speed:
                            x[0]=target(t0,speed)[0]
                            v[0]=(target(t0+dt,speed)[0]-x[0])/dt
                        else:
                            md.SetLineUnstretchedLengthVel(line,(deployed(t0+dt)-deployed(t0))/dt)
                        md.Step(s,x,v,t0,dt)
                    if speed:
                        x[0],v[0]=target(t,speed)
                    else:
                        md.SetLineUnstretchedLengthVel(line,0.)
                elif k:
                    md.Step(s,x,v,(k-1)*sample,sample)
                points=[md.GetLineNodePos(line,j) for j in range(n+1)]
                if key=='bed' and min(p[2] for p in points[1:])<=-depth:
                    raise ValueError('More than one node in contact')
                force=md.GetLineNodeSeabedForce(line,0)[2] if key=='bed' else 0.
                curv=max(abs(md.GetLineNodeCurv(line,j)) for j in range(1,n)) if ei else 0.
                writer.writerow([t,points[n][0],points[0][0],points[0][2],math.hypot(*md.GetLineNodeTen(line,n)),
                                 md.GetLineUnstretchedLength(line),n,force,max(0.,-depth-points[0][2]),curv,
                                 max(abs(p[1]) for p in points)])
    finally:
        md.Close(s)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--worker',nargs=3)
    parser.add_argument('--solver',type=Path)
    parser.add_argument('--out',type=Path)
    parser.add_argument('--test',nargs='+',choices=TESTS,default=list(TESTS))
    parser.add_argument('--single',action='store_true')
    parser.add_argument('--impact',action='store_true',help='0.25 s bed sensitivity at full step resolution')
    args=parser.parse_args()
    if args.worker:
        key,n,dt=args.worker
        return moor(key,int(n),float(dt),args.impact)
    exe=args.solver.resolve(strict=True)
    base=args.out.resolve()
    base.mkdir(parents=True)
    runs=[]
    meta=dict(moordyn=version('moordyn'),solver=exe.name,sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),
              inputs=dict(length=L,EA=EA,mass=MASS,wet=W,rho=RHO,g=G,d=D,Cd_n=CN,Cd_t=CT,Ca_n=AN,Ca_t=AT,
                          bed_gap=BED_GAP,tip_stiffness=K),limits=LIMITS,tests=TESTS,runs=runs)
    if args.impact:
        meta.update(tests={'bed':dict(end=.25,output='each step')})
        args.test=['bed']
    for n,dt in (IMPACT if args.impact else MESHES[:1] if args.single else MESHES):
        for key in args.test:
            local='der-axial-bending' if key=='bend' else 'der-axial'
            for model in ('moor',local):
                path=base/key/f'n{n}_dt{dt}'/model
                path.mkdir(parents=True)
                if model=='moor':
                    cmd=[sys.executable,'-B',str(HERE),'--worker',key,str(n),str(dt)]
                    if args.impact:
                        cmd.append('--impact')
                else:
                    make_case(key,n,dt,path,model,args.impact)
                    cmd=[str(exe),'--case-config','case.json','--output','raw']
                with (path/'run.log').open('wb') as log:
                    p=subprocess.run(cmd,cwd=path,stdout=log,stderr=subprocess.STDOUT,timeout=300)
                print(key,n,dt,model,p.returncode,flush=True)
                if p.returncode:
                    print((path/'run.log').read_text(encoding='utf-8',errors='replace')[-450:],flush=True)
                runs.append(dict(key=key,n=n,dt=dt,model=model,rc=p.returncode,path=path.relative_to(base).as_posix()))
                write(base/'manifest.json',meta)
    if any(r['rc'] for r in runs):
        raise SystemExit(1)


if __name__=='__main__':
    main()
