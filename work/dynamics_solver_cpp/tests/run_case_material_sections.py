"""F23-4: verify assembled forces and inertia through the public JSON solver."""
import copy
import csv
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile


def run(root, config, error=None, cli=()):
    path = root/"input.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf8")
    result = subprocess.run([sys.argv[1], "--case-config",str(path),"--output",str(root),*cli],
                            capture_output=True)
    if error:
        assert result.returncode and error.encode() in result.stderr+result.stdout, (error,result.stderr)
        return
    assert result.returncode == 0, result.stderr
    def csv_rows(name):
        with (root/(name+"_history.csv")).open() as f:
            return list(csv.DictReader(f))
    return csv_rows("nodes"), csv_rows("edges"), csv_rows("summary")


def close(actual, expected, atol=1e-9):
    assert math.isclose(float(actual),expected,abs_tol=atol,rel_tol=2e-8), (actual,expected)


def check(root):
    base = dict(version=1, model=dict(element="der-axial",integrator="imex-axial"),
                topology=dict(kind="fixed-length"),geometry=dict(line_length=3,ds=2.1,
                    initial=dict(kind="polyline",rest_mode="specified",rest_lengths=[1,2],
                                 positions=[[0,0,0],[1.01,0,0],[3.02,0,0]])),
                line=dict(EA=1000,EI=0,mass_per_length=1,wet_weight_per_length=0,
                          damping_per_length=0,materials=[dict(name="A"),dict(name="B",EA=2000,mass_per_length=3)],
                          sections=[dict(end=1,material="A"),dict(end=3,material="B")]),
                loads=dict(nodal_forces=[dict(node=2,force=[10,0,0])]),
                time=dict(dt=.001,t_end=.02,history_interval=1))
    for element in ("centerline-lumped","der-axial","der-axial-bending"):
        base["model"]["element"]=element
        nodes,edges,_=run(root,base)
        assert len(edges)==42
        for i,e in enumerate(edges):
            close(e["strain"],(.01,.005)[i%2])
            close(e["tension"],10)
        for n in nodes:
            close(n["vx"],0)
        line = json.loads((root/"case.json").read_bytes())["line"]
        assert line["sections"] == base["line"]["sections"]
        assert line["materials"][1]["EA"]==2000
    print("series: T=10 N, strains=1% / 0.5%, all three elements")
    _,edges,_=run(root,base,cli=("--ea","1500","--added-mass"))
    close(edges[0]["tension"],15)
    close(edges[1]["tension"],10)
    uniform=copy.deepcopy(base)
    uniform.pop("loads")
    uniform["line"].update(wet_weight_per_length=1,EI=.1)
    uniform["line"]["materials"]=[dict(name="A"),dict(name="B")]
    segmented=run(root,uniform)
    uniform["line"].pop("materials")
    uniform["line"].pop("sections")
    assert segmented == run(root,uniform)
    print("same material: identical node, edge and summary histories")

    c=copy.deepcopy(base)
    c.pop("loads")
    c["geometry"]["initial"]["positions"]=[[0,0,0],[1,0,0],[3,0,0]]
    c["model"]=dict(element="centerline-lumped",integrator="semi-implicit-euler")
    c["time"].update(t_end=.001)
    c["line"]["materials"]=[dict(name="A",wet_weight_per_length=2,diameter=.02,Ca_n=1,Cd_n=1),
                            dict(name="B",wet_weight_per_length=-1,mass_per_length=3,diameter=.04,Ca_n=2,Cd_n=3)]
    c["environment"]=dict(water=dict(rho=1000,current=dict(kind="constant",velocity=[0,1,0])))
    c["line"]["added_mass_enabled"]=True
    nodes,_,_=run(root,c)
    m=3.5+1000*math.pi/4*(.5*.02**2+2*.04**2)
    close(nodes[4]["vz"],0)
    close(nodes[4]["vy"],.001*.5*1000*(.5*.02+3*.04)/m)
    close(nodes[5]["vz"],.001/(3+1000*math.pi/4*2*.04**2))
    print("interface: 3.5 kg structural mass, 0 N wet weight, 65 N drag, directional added mass")

    # Two free mass rows after eliminating the fixed node: [[7/3,1],[1,2]].
    c.pop("environment")
    c["model"]=dict(element="der-axial",integrator="imex-axial",mass_discretization="consistent")
    c["line"]["added_mass_enabled"]=False
    nodes,_,_=run(root,c)
    close(nodes[4]["vz"],-.001*3/11)
    close(nodes[5]["vz"],.001*7/11)

    c["model"]=dict(element="der-axial-bending",integrator="imex-axial")
    c["geometry"]["initial"]["positions"][-1]=[1,0,-2]
    c["line"]["materials"][0]["EI"]=.1
    c["line"]["materials"][1]["EI"]=.4
    bend=run(root,c)[0]
    ref=copy.deepcopy(c)
    ref["line"].pop("materials")
    ref["line"].pop("sections")
    ref["line"]["EI"]=3/(1/.1+2/.4)
    reference=run(root,ref)[0]
    assert float(reference[1]["bending_force"])>0
    for a,b in zip(bend[:3],reference[:3]):
        close(a["bending_force"],float(b["bending_force"]))
    print("consistent mass and bending compliance passed")

    for patch,error in [
        (dict(sections=[]),"empty material"),(dict(sections=[dict(end=1,material="B")]),"cover"),
        (dict(sections=[dict(end=1.3,material="A"),dict(end=3,material="B")]),"mesh node"),
        (dict(materials=[dict(name="A"),dict(name="A")]),"duplicate material"),
        (dict(materials=[dict(name="A",EA=-1)]),"invalid material"),
        (dict(materials=[dict(name="A",CD=0)]),"unsupported material"),
        (dict(materials=[dict(name="A")]),"unknown section"),
    ]:
        run(root,dict(base,line=dict(base["line"],**patch)),error)
    run(root,dict(base,topology=dict(kind="payout-retrieval")),"fixed length")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        check(Path(folder))
