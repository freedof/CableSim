"""Explicit downloads built from authorized snapshots, never from the editor draft."""
import base64
import io
import json
from pathlib import Path
import re
import subprocess
import zipfile

from .analysis import check_keys
from .storage import child_environment
from .view_compare import compare


def export(service, sources, view, kind, renderer, snapshot=""):
    check_keys(view, {"tab", "index", "ids", "names", "compare", "difference", "selection",
                      "profile", "cloud", "event_index", "event_window"})
    if kind not in ("html", "zip"):
        raise ValueError("不支持此格式")
    if snapshot and not re.fullmatch(r"data:image/png;base64,[A-Za-z0-9+/]+={0,2}", snapshot):
        raise ValueError("无效截图")
    runs = service.view_runs(sources)
    ids, names = view["ids"], view["names"]
    if (not isinstance(ids, list) or not isinstance(names, list) or len(ids) != len(runs)
            or len(names) != len(runs) or ids[0] != "A" or len(set(ids)) != len(ids)
            or any(tag not in list("ABCD") for tag in ids)
            or any(not isinstance(n, str) or len(n) > 256 for n in names)):
        raise ValueError("无效算例标识")
    data = []
    for run, ref in zip(runs, sources):
        if kind == "html":
            service._case(ref["case_id"], action="write")
        item = service.get_run(**ref)
        if item["status"] != "completed" or not item["config"]:
            raise ValueError("仅可导出有输入快照的已完成运行")
        # Only allow server-selected, checked regular output paths to reach the renderer.
        data.append(dict(run={k:item.get(k) for k in (*ref, "revision_id","config","resources","files")},
                         geometry=str(run.paths[run.geometry]),
                         edges=str(run.paths[run.edges]) if run.edges else None,
                         history=str(run.paths[run.history]) if run.history else None,
                         rod=run.rod, final=run.summary["final_time"] if run.final else None))
    comparison = compare(runs, view["compare"]) if view.get("compare") else None
    payload = dict(kind=kind, view=view, sources=data, comparison=comparison, snapshot=snapshot)
    reply = subprocess.run(["node", str(renderer)], env=child_environment(), timeout=120,
                           input=json.dumps(payload, ensure_ascii=False, allow_nan=False).encode(),
                           capture_output=True)
    if reply.returncode:
        raise ValueError("无法生成报告或曲线，请检查选中帧、对比区间和 Node.js 环境")
    if kind == "html":
        return reply.stdout
    curve = json.loads(reply.stdout)
    result = io.BytesIO()
    records = []
    with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for tag, name, ref, entry in zip(ids, names, sources, data):
            run = entry["run"]
            records.append(dict(**ref, id=tag, name=name, revision_id=run["revision_id"], files=run["files"]))
            archive.writestr(tag+"/input/case.json", json.dumps(run["config"], ensure_ascii=False, indent=2))
            for path, content in run["resources"].items():
                if Path(path).is_absolute() or ".." in Path(path).parts or ":" in path or "\\" in path:
                    raise ValueError("无效附件名称")
                archive.writestr(tag+"/input/"+path, base64.b64decode(content, validate=True))
            for filename in run["files"]:
                if "/" in filename or "\\" in filename or ":" in filename or filename in ("", ".", ".."):
                    raise ValueError("无效输出名称")
                archive.writestr(tag+"/output/"+filename, service.read_output(**ref, filename=filename))
        manifest = dict(runs=records, scope="full_run", view=curve["view"])
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        if curve["csv"]:
            archive.writestr("curve.csv", curve["csv"])
    return result.getvalue()
