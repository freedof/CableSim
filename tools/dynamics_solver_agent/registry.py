"""Read-only public engineering references. Never inspect user workspaces or run examples here."""
import base64
import json
import re
from pathlib import Path

from dynamics_solver_backend import inputs, storage
from . import search_rank
from .planner import PARAMETERS, PlanError, parameter_value
from .tool_policy import TOOLS

ROOT = Path(__file__).resolve().parent
CASES = ROOT.parents[1] / "work/dynamics_solver_cpp/cases"
LIBRARY = ROOT / "case_library"
CHECKS = {
    "inputs": "输入差异与单位", "binding": "节点与载荷绑定", "events": "拆合节点事件",
    "travel": "放出量与回收量", "holds": "停缆区间", "bed": "海床类型与接触",
    "assets": "地形附件", "pose": "平台轨迹与安装偏移", "sampling": "峰值时间窗与采样口径"
}


def fingerprint(value):
    return storage.digest(json.dumps(value, sort_keys=True, allow_nan=False).encode())


def _read(root, path):
    file = (root / path).resolve()
    if root.resolve() not in file.parents or Path(path).is_absolute() or ".." in Path(path).parts:
        raise PlanError("资料路径超出登记范围")
    if not file.is_file() or file.stat().st_size > storage.MAX_BYTES:
        raise PlanError("资料缺失或过大")
    return file.read_bytes()


def skill_digest(item, content, *declarations):
    normalized = content.replace("\r\n", "\n")
    return fingerprint([item, storage.digest(normalized.encode()), *declarations])


def _load_skill(item):
    # Advice remains available when only the optional workflow declaration is broken.
    from . import skill_catalog
    content = _read(ROOT / "skills", item["id"]+"/SKILL.md").decode("utf-8")
    release = skill_catalog.current_release(item)
    if release.get("guide_digest", release["digest"]) != skill_digest(item, content):
        raise PlanError("技能说明与已发布版本不符")
    return dict(item, content=content, digest=storage.digest(content.encode()),
                checklist=[CHECKS[c] for c in item["checks"]])


def skill_for_tool(tool):
    matches = [s for s in skill_index() if tool in s["suggested_tools"]]
    if len(matches) != 1:
        raise PlanError("核对工具未关联唯一的专项技能")
    return _load_skill(matches[0])


def topic_text(query):
    """Recognize model selection even when qualifiers separate the keywords."""
    text = query.lower().strip()
    if (re.search(r"单元|缆索模型|二次(?:曲线)?杆|\bder\b|quadratic-rod", text)
            and re.search(r"支持|选型|怎么选|如何选|用哪|适用|适合|几种|几类|列举|可以用|能否用|有哪些单元"
                          r"|介绍|入口|能不能|能做|能否|可以做|定长|固定长度|往返|湿缆|三放三收", text)):
        text += " 单元选型"
    return text


def match_skills(query, selected=None, *, fallback=True):
    index = skill_index()
    text = topic_text(query)
    def score(item):
        return sum(1 for a in item["aliases"] if a in text) + (
            3 if selected and item["id"] == selected["skills"][0] else 0)
    ranked = sorted(index, key=score, reverse=True)
    chosen = [s for s in ranked if score(s) and s["id"] != "compare-peaks"][:1]
    chosen += [s for s in ranked if score(s) and s["id"] == "compare-peaks"]
    if not chosen and fallback:
        chosen = [index[0]]
    return [_load_skill(item) for item in chosen]


def lookup(query):
    if not isinstance(query,str) or len(query)>2000:
        raise PlanError("检索请求过长")
    query = search_rank.normalize(query.strip())
    skills = match_skills(query)
    extra = search_rank.extra_conditions(query)
    if extra is None:
        return dict(skills=skills,items=[])
    constraints = []
    if re.search("定长|不收放",query):
        constraints.append(("定长", lambda f: "payout_m" not in f))
    elif re.search("放缆|停缆|三放|三收|收缆|收放|往返",query):
        constraints.append(("收放", lambda f: "payout_m" in f))
    if "ei" in extra:
        constraints.append(("弯曲刚度", lambda f:f.get("ei")==extra["ei"]))
    if "platform" in extra:
        constraints.append(("平台运动", lambda f:f["platform"]==extra["platform"]))
    elif re.search("平台|船体|升沉",query):
        constraints.append(("平台运动", lambda f:f["platform"]))
    if re.search("坡面|斜坡|网格海床",query):
        constraints.append(("网格海床", lambda f:f["seabed"]=="grid"))
    elif re.search("无床|无海床",query):
        constraints.append(("无床",lambda f:f["seabed"]=="none"))
    elif re.search("海床|摩擦|触底|平床",query):
        constraints.append(("有海床", lambda f:f["seabed"]!="none"))
    if "自由端" in query:
        constraints.append(("自由端",lambda f:not f["nodal_N"]))
    if re.search("静水|无来流",query) and not re.search("改|调|变为",query):
        constraints.append(("静水",lambda f:not any(f["current"])))
    if re.search("有流|有来流",query):
        constraints.append(("有流",lambda f:any(f["current"])))
    if re.search("二次杆|二次单元|二次曲线",query):
        constraints.append(("二次杆",lambda f:"quadratic" in f["element"]))
    duration = re.search(r"停(?:缆)?\s*(\d+(?:\.\d+)?)\s*(?:s|秒)",query)
    if duration and not re.search("改|调|变为",query):
        constraints.append(("停缆时长",lambda f:any(b-a==float(duration[1]) for a,b in f.get("holds_s",[]))))
    ranked = []
    records = [reference(item["id"]) for item in catalog()]
    order = search_rank.case_order(query,[r for r in records if r["usable"]])
    for row in records:
        hits = [word for word in row["aliases"] if word in query]
        named = any(k in query for k in (row["id"],row["id"].split(".")[0]) if k != "7b")
        f = row.get("facts")
        conflicts = [name for name,test in constraints if f and not test(f)]
        row.update(matches=hits, conflicts=conflicts)
        rank = (not named, bool(conflicts), order.get(row["id"],100), not hits, -len(hits),
                skills[0]["id"] not in row["skills"],not row["usable"],row["id"])
        if not query or named or hits or row["id"] in order or (constraints and f and not conflicts) or "峰" in query and "compare-peaks" in row["skills"]:
            ranked.append((rank,row))
    rows = [r for _,r in sorted(ranked)]
    return dict(skills=skills,items=rows[:3] if query else rows)


def _index(root, file):
    rows = json.loads(_read(root, file))
    ids = [r["id"] for r in rows]
    if len(set(ids)) != len(ids) or not all(re.fullmatch("[a-z0-9.-]+", k) for k in ids):
        raise PlanError("资料编号重复或无效")
    return rows


def catalog():
    return _index(LIBRARY, "catalog.json")


def skill_index():
    rows = _index(ROOT / "skills", "index.json")
    for row in rows:
        if set(row["checks"]) - CHECKS.keys() or set(row["suggested_tools"]) - TOOLS.keys():
            raise PlanError("技能有未登记的检查项或工具")
    return rows


def source(row):
    cfg = json.loads(_read(CASES, row["source"]).decode("utf-8-sig"))
    storage.safe_config(cfg)
    if sorted(path for _,path in storage.resource_paths(cfg)) != sorted(row["assets"]):
        raise PlanError("附件与登记清单不一致")
    files = {}
    for name in row["assets"]:
        try:
            raw = _read(CASES, Path(row["source"]).parent / name)
        except (OSError,PlanError):
            raise PlanError("缺少有效附件：" + name) from None
        files[name] = base64.b64encode(raw).decode()
    return dict(kind="input", config=cfg, files=files)


def _schedule(cfg):
    payout = cfg.get("topology",{}).get("payout_retrieval",{})
    points = payout.get("speed_time_function",{}).get("points",[])
    travel, holds = [0.,0.], []
    for (t,a),(end,b) in zip(points,points[1:]):
        if t >= end:
            raise PlanError("收放时程无效")
        if not a and not b:
            holds.append([t,end])
        a, b = a*payout["speed"], b*payout["speed"]
        if a*b < 0:
            for v in (a,b):
                travel[int(v<0)] += v*v*(end-t)/(2*abs(b-a))
        else:
            travel[int(a+b<0)] += abs(a+b)*(end-t)/2
    return dict(payout_m=travel[0], retrieval_m=travel[1], holds_s=holds) if points else {}


def facts(cfg):
    env = cfg["environment"]
    bed = env.get("seabed",{})
    motion = cfg.get("boundary",{}).get("tow_point",{}).get("motion",{})
    loads = cfg.get("loads",{}).get("nodal_forces",[])
    return dict(element=cfg["model"]["element"], length_m=cfg["geometry"]["line_length"],
                ei=cfg["line"].get("EI"),
                initial=cfg["geometry"]["initial"]["kind"], ds_m=cfg["geometry"]["ds"],
                dt_s=cfg["time"]["dt"], end_s=cfg["time"]["t_end"],
                current=env["water"]["current"].get("velocity"),
                seabed=bed.get("kind") if bed.get("enabled") else "none",
                platform=motion.get("kind")=="platform-pose",
                nodal_N=[dict(node=f["node"],force=f["force"]) for f in loads],
                **_schedule(cfg))


def reference(ref):
    row = next((r for r in catalog() if r["id"] == ref), None)
    if not row:
        raise PlanError("算例未登记")
    result = dict(row, status="pending", usable=False)
    try:
        if row["entry"] == "special":
            result.update(status="special", digest=storage.digest(_read(CASES,row["source"])))
            return result
        src = source(row)
        result.update(facts=facts(src["config"]), digest=fingerprint(src))
        evidence = json.loads(_read(LIBRARY,"verified.json")).get(ref,{})
        if evidence.get("digest") == result["digest"] and evidence.get("version") == row["version"]:
            result.update(status="verified", usable=True, evidence=evidence)
    except (OSError,ValueError,KeyError,TypeError,PlanError) as exc:
        result.update(status="blocked", reason=str(exc) if isinstance(exc,PlanError) else "输入或复现记录不可用")
    return result


def preview(ref, digest, changes):
    row = reference(ref)
    if not row["usable"] or row["digest"] != digest:
        raise PlanError("基准或附件已变化，或该算例尚不能用于新建")
    src = source(row)
    if fingerprint(src) != digest:
        raise PlanError("来源已改变，请重新选择")
    if not isinstance(changes, dict) or not all(k in PARAMETERS and parameter_value(k,v) for k,v in changes.items()):
        raise PlanError("修改超出参数范围")
    result = inputs.preview(src,[dict(path=k,value=v) for k,v in changes.items()],None)
    if not result["valid"] or result["removed_assets"]:
        raise PlanError("副本校验失败，请核对参数与附件")
    return dict(config=result["config"], files=src["files"], original=src["config"],
                candidate_digest=result["candidate_digest"], changes=result["changes"],
                reviews=result["reviews"], issues=result["issues"])


def compare_peak(row, config, metric):
    """Compare independently sampled whole-run maxima, never a step or startup peak."""
    if not row["usable"]:
        return dict(reason="参考算例尚无可核对的保存帧记录")
    src = source(row)
    if fingerprint(src) != row["digest"]:
        raise PlanError("基准输入发生变化")
    base, evidence = src["config"], row["evidence"]
    if (metric["quantity"] != "fairlead_tension" or metric["operation"] != "max"
            or metric["sampling"] != "saved_frames" or metric.get("window_s") is not None):
        return dict(reason="仅可比较全程保存帧，不能混用逐步值或局部时间窗")
    if config["time"]["dt"] != base["time"]["dt"]:
        return dict(reason="两组计算时间步不同")
    if (config["time"]["t_end"] != base["time"]["t_end"]
            or metric["sample_range_s"] != [0, base["time"]["t_end"]]):
        return dict(reason="两组时间范围不同或记录不完整")
    if (config.get("output",{}).get("history_interval") != base.get("output",{}).get("history_interval")
            or metric["missing_count"] or metric["valid_count"] != evidence["frames"]):
        return dict(reason="两组保存间隔、有效帧数不同或有缺帧")
    return dict(baseline_N=evidence["peak_N"], actual_N=metric["value"],
                difference_N=metric["value"]-evidence["peak_N"], sampling="saved_frames",
                window_s=metric["sample_range_s"], dt_s=base["time"]["dt"])
