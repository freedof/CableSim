"""Check static startup separately from the cold-start F14 ending states."""
import argparse
import csv
from importlib.metadata import version
import math
from pathlib import Path
import subprocess
import sys

from analyze import frames, read_frames, read_json, reference, relative, require
from compare import cable, moor, write, SAMPLE


def run(base, cold, solver, u, n, dt):
    root = base / ('current' if u else 'still') / f'n{n}_dt{dt:g}'
    md = root / 'moor'
    md.mkdir(parents=True)
    with (md / 'run.log').open('wb') as log:
        subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()),
                        '--worker', str(u), str(n), str(dt)], cwd=md, check=True,
                       stdout=log, stderr=subprocess.STDOUT, timeout=180)
    prior = cold / root.relative_to(base) / 'moor'
    actual = read_json(md / 'settings.json')
    require(actual == read_json(prior / 'settings.json'), 'MoorDyn configuration mismatch')
    new = list(frames(md / 'history.csv'))
    require(new[0][0] == 0 and new[-1][0] == 1, 'MoorDyn hold window')
    warm = relative(new[0][1])
    last = relative(new[-1][1])
    published = dict(n=n, model='moor', u=u, dt=dt, end=80. if u else 40.)
    t, old, loads, _ = list(read_frames(prior, published))[-1]
    require(t == published['end'], 'missing cold reference')
    expected = reference(u, n)
    raw = root / 'raw'
    config = cable('der-axial', u, n, dt, 1.)
    config['initialization'] = {'mode': 'static'}
    write(root / 'input.json', config)
    with (root / 'run.log').open('wb') as log:
        subprocess.run([solver, '--case-config', 'input.json', '--output', 'raw'],
                       cwd=root, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=60)
    data = read_json(raw / 'summary.json')
    require(data['completed'] and data['final_time'] == 1., 'incomplete local run')
    positions = list(frames(raw / 'nodes_history.csv'))
    edges = list(frames(raw / 'edges_history.csv'))
    require(len(positions) == len(edges) == round(1/SAMPLE)+1, 'history count')
    x = relative(positions[0][1])
    tension = [float(e['tension']) for e in edges[0][1]]
    def gap(a, b):
        return max(math.dist(p, q) for p, q in zip(a, b, strict=True))
    def diff(a, b):
        return max(abs(p-q) for p, q in zip(a, b, strict=True))
    info = data['initialization']
    row = dict(u=u, n=n, dt=dt, iterations=info['iterations'],
               residual_N=info['max_residual_N'], balance_N=info['balance_error_N'],
               tip_x_m=x[-1][0], tip_z_m=x[-1][2], first_N=tension[0],
               analytic_m=gap(x, expected['pos']), analytic_N=diff(tension, expected['ten']),
               moor_end_m=gap(x, old), moor_end_N=diff(tension, loads),
               moor_static_m=gap(x, warm), moor_static_drift_m=gap(warm, last),
               hold_m=max(gap(x, relative(rows)) for _, rows in positions),
               hold_N=max(diff(tension, [float(e['tension']) for e in rows]) for _, rows in edges))
    require(all(math.isfinite(v) for v in row.values()), 'non-finite comparison')
    row['passed'] = (max(row['analytic_m'], row['hold_m']) <= 1e-7 and
                     max(row['analytic_N'], row['hold_N']) <= 1e-6 and
                     max(row['residual_N'], row['balance_N']) <= 1e-7 and
                     row['moor_end_m'] <= 1e-5 and row['moor_end_N'] <= 1e-4)
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--solver', type=Path)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--worker', nargs=3)
    args = parser.parse_args()
    if args.worker:
        u, n, dt = args.worker
        return moor(float(u), int(n), float(dt), 1., static=True)
    cold = args.baseline.resolve(strict=True)
    require(version('moordyn') == read_json(cold/'manifest.json')['moordyn'], 'MoorDyn version')
    solver = args.solver.resolve(strict=True)
    base = args.out.resolve()
    base.mkdir(parents=True)
    rows = []
    with (base/'checks.csv').open('w', encoding='utf-8', newline='') as output:
        for u in (0., .3):
            for n in (6, 12, 24):
                row = run(base, cold, solver, u, n, .000125)
                if not rows:
                    writer = csv.DictWriter(output, fieldnames=list(row))
                    writer.writeheader()
                rows.append(row)
                writer.writerow(row)
                output.flush()
                print(row, flush=True)
    require(all(row['passed'] for row in rows), 'local equilibrium criteria failed')


if __name__ == '__main__':
    main()
