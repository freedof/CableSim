"""Isolated fixed-length cable comparisons. No workbench or project data required."""
import argparse
import csv
import hashlib
import json
import math
import subprocess
import sys
import time
from importlib.metadata import version
from pathlib import Path

L, EA, MASS, W, RHO, G = 3., 10000., .5, 1., 1025., 9.81
D = math.sqrt(4 * (MASS - W/G) / (math.pi * RHO))
CN, CT, AN, AT = 1.2, .05, 1., 0.
Z0, SAMPLE = -10., .05
MODELS = ['moor', 'centerline-lumped', 'der-axial', 'der-axial-bending', 'quadratic-rod']
ROOT = Path(__file__).resolve().parent
MATRIX = [(n, dt) for dt in (.000125, .00025) for n in (24, 12, 6)]
LIMITS = dict(still_position_mm=.2, current_position_mm=1., tension_n=.001,
              drift_mm=.5, swing_n=.001, window_s=5.)


def write(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False), encoding='utf-8')


def cable(model, u, n, dt, end):
    state = {'model': {'element': model, 'mass_discretization': 'lumped',
                       'integrator': 'imex-axial', 'compression': 'tension-only'},
             'topology': {'kind': 'fixed-length'},
             'geometry': {'line_length': L, 'ds': L/n, 'initial': {'kind': 'vertical-down'}},
             'boundary': {'kind': 'fixed', 'tow_point': {'position': [0, 0, Z0], 'motion': {'kind': 'fixed'}}},
             'environment': {'water': {'rho': RHO, 'current': {'kind': 'constant', 'velocity': [u, 0, 0]}}},
             'time': {'dt': dt, 't_end': end, 'max_steps': round(end / dt) + 10},
             'line': {'mass_per_length': MASS, 'wet_weight_per_length': W, 'diameter': D, 'EA': EA,
                      'EI': 0., 'Cd_n': CN, 'Cd_t': CT, 'Ca_n': AN, 'Ca_t': AT,
                      'added_mass_enabled': True, 'damping_per_length': 0.},
             'loads': {'nodal_forces': []}, 'output': {'history_interval': round(SAMPLE / dt)}}
    if model.startswith('der-'):
        del state['model']['mass_discretization']  # Original nodal inertia, also for nonzero current.
    if model == 'quadratic-rod':
        del state['boundary']  # Fixed wet rod uses its own fixed origin.
        state['model'] = {'element': model, 'mass_discretization': 'consistent', 'axial_strain': 'pointwise'}
    return state


def moor_inputs(u, n, dt, static=False):
    Path('current_profile.txt').write_text(
        'Uniform current\nz Ux Uy Uz\n(m) (m/s) (m/s) (m/s)\n' +
        ''.join(f'{z} {u} 0 0\n' for z in [-100, -20, -10, -5, 0, 5]), encoding='ascii')
    ic = '0 ICgenDynamic\n1e-8 threshIC\n0.25 dtIC\n30 TmaxIC' if static else '0 TmaxIC'
    Path('line.txt').write_text(f"""---------------- MoorDyn Input File -------------------
F14 submerged fixed length cable
---------------- LINE TYPES -----------------
TypeName Diam Mass/m EA BA/-zeta EI Cd Ca CdAx CaAx
(name) (m) (kg/m) (N) (N-s/-) (N-m^2) (-) (-) (-) (-)
cable {D} {MASS} {EA} 0 0 {CN} {AN} {CT} {AT}
---------------- POINT PROPERTIES ----------------
ID Type X Y Z Mass Volume CdA Ca
(#) (-) (m) (m) (m) (kg) (m^3) (m^2) (-)
1 Free 0 0 {Z0-L} 0 0 0 0
2 Fixed 0 0 {Z0} 0 0 0 0
---------------- LINES -----------------
ID LineType AttachA AttachB UnstrLen NumSegs LineOutputs
(#) (name) (#) (#) (m) (-) (-)
1 cable 1 2 {L} {n} -
---------------- OPTIONS ----------------
{dt} dtM
beuler6 tScheme
{G} g
{RHO} WtrDnsty
100 WtrDpth
0 WaveKin
{int(u != 0)} Currents
{ic}
0 writeLog
1 disableOutTime
---------------- END ----------------
""", encoding='ascii')


def moor(u, n, dt, end, static=False):
    import moordyn as md
    import cmoordyn
    moor_inputs(u, n, dt, static)
    system = md.Create('line.txt')
    try:
        md.Init(system, [], [])
        line = md.GetLine(system, 1)
        # 2.7.2 Python wrappers discard both getter return values.
        actual = {'step': cmoordyn.get_dt(system), 'scheme': str(cmoordyn.get_tscheme(system)),
                  'n': md.GetLineN(line), 'length': md.GetLineUnstretchedLength(line),
                  'ea': md.GetLineConstantEA(line)}
        write(Path('settings.json'), actual)
        with open('history.csv', 'w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['time','i','x','y','z','vx','vy','vz','tx','ty','tz','fx','fy','fz','wx','wy','wz'])
            for k in range(round(end / SAMPLE)+1):
                if k:
                    md.Step(system, [], [], (k-1)*SAMPLE, SAMPLE)
                for i in range(n+1):
                    j = n-i
                    writer.writerow([k*SAMPLE, i, *md.GetLineNodePos(line,j), *md.GetLineNodeVel(line,j),
                                     *md.GetLineNodeTen(line,j), *md.GetLineNodeDrag(line,j),
                                     *md.GetLineNodeWeight(line,j)])
    finally:
        md.Close(system)


def run(base, exe, model, u, n, dt, end):
    case = base / ('current' if u else 'still') / f'n{n}_dt{dt:g}' / model
    case.mkdir(parents=True)
    if model == 'moor':
        cmd = [sys.executable, '-B', str(Path(__file__).resolve()), '--worker', str(u), str(n), str(dt), str(end)]
    else:
        write(case/'input.json', cable(model, u, n, dt, end))
        cmd = [str(exe), '--case-config', 'input.json', '--output', 'raw']
    start = time.monotonic()
    with (case/'run.log').open('wb') as log:
        p = subprocess.run(cmd, cwd=case, stdout=log, stderr=subprocess.STDOUT, timeout=360)
    print(model,u,n,dt,p.returncode,round(time.monotonic()-start,2),flush=True)
    return case, p.returncode


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--worker', nargs=4)
    parser.add_argument('--solver', type=Path)
    parser.add_argument('--out', type=Path)
    args=parser.parse_args()
    if args.worker:
        u,n,dt,end=args.worker
        return moor(float(u), int(n), float(dt), float(end))
    base=args.out.resolve()
    exe=args.solver.resolve(strict=True)
    base.mkdir(parents=True)
    manifest={'moordyn':version('moordyn'),'python':sys.version,'solver':exe.name,
              'sha256':hashlib.sha256(exe.read_bytes()).hexdigest(),'limits':LIMITS,
              'parameters':dict(length=L,EA=EA,EI=0,mass=MASS,wet=W,rho=RHO,g=G,d=D,
                                Cd_n=CN,Cd_t=CT,Ca_n=AN,Ca_t=AT,damping=0),
              'runs':[]}
    for n,dt in MATRIX:
        for u,end in [(0.,40),(.3,80)]:
            for model in MODELS:
                if model=='quadratic-rod' and u:
                    continue
                case,rc=run(base,exe,model,u,n,dt,end)
                manifest['runs'].append(dict(u=u,end=end,n=n,dt=dt,model=model,rc=rc,
                                             path=case.relative_to(base).as_posix()))
                write(base/'manifest.json', manifest)
    if any(row['rc'] for row in manifest['runs']):
        raise SystemExit('One or more cases failed. See manifest.json and individual run.log files.')


if __name__ == '__main__':
    main()
