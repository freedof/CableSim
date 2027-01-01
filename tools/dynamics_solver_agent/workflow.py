"""Read-only shortcuts. Resolve candidates on the server; never ask a model for an ID."""
import re

from . import assessment, experience, task_context
from .planner import PlanError
from dynamics_solver_backend import storage


def intent(request):
    if not isinstance(request,str) or len(request)>2000:
        return None
    # Deliberately match whole requests. A mixed edit, explicit window or named reference
    # must not be replaced with an automatic all-frames analysis.
    text = re.sub(r"\s+", "", request).strip("。，？?!！")
    text = re.sub(r"^(?:请|麻烦)?(?:帮我|给我)?", "", text)
    if re.fullmatch(r"(?:继续|接着|接回|恢复)(?:执行|处理|跟踪|查看)?(?:刚才|之前|上次|先前|我的)?"
                    r"(?:还没完成|尚未完成|未完成|没完成|未结束|未做完|排队中|进行中)?的?(?:计算|分析)?任务", text):
        return "resume"
    if re.fullmatch(r"(?:分析|查看|检查|看看|说明|展示|给出|描述)?(?:一下)?(?:当前|这次|本次)?(?:缆索|缆绳|缆)?"
                    r"(?:末端|自由端|尾端)的?(?:下沉|沉降|下落|竖向位移|垂向位移)(?:的)?(?:过程|趋势|时程|变化|情况|曲线)?", text):
        return "tip"
    if (len(text)<100 and re.search(r"比较|对比|对照",text) and re.search(r"上次|上一次|之前|历史|前一次|前一组",text)
            and re.fullmatch(r"(?:与|将|拿|和|跟|把|同|当前|这次|本次|本组|这组|上次|上一次|之前|历史|前一次|前一组|"
                             r"的|进行|做个|做|一下|比较|对比|对照|计算|运行|结果|工况|算例|、|缆口|张力|峰值|最大)+",text)):
        return "compare"
    return None


def _pick(items, selected, label):
    if not items:
        raise PlanError("当前工程没有可用的"+label+"，未提交新计算")
    if selected is not None:
        for item in items:
            if selected == item["id"]:
                return item
        raise PlanError("候选记录已变化，请重新选择")
    if len(items)==1:
        return items[0]
    return {"choices":[dict(id=i["id"],label=i["label"]) for i in items], "choose":label}


def _task(work, project, selected):
    if not work.tasks:
        return dict(notice="本机模式没有后台任务记录。未提交新计算。")
    items = []
    for state in ("queued","running","publish_pending"):
        page = work.list_tasks(dict(mine=1,project_id=project,status=state,limit=50))
        if page["total"]>len(page["items"]):
            raise PlanError("待处理记录较多，请在任务中心指定原任务")
        for row in page["items"]:
            if row["project_id"] == project:
                tid = row["task_id"]
                items.append(dict(id=tid,label=f'{row["name"]} · {tid[:8]}'))
    if not items:
        return dict(notice="当前工程没有你正在排队、计算或等待发布的任务。未提交新计算。")
    item = _pick(items,selected,"未完成的任务")
    if "choices" in item:
        return item
    snapshot = task_context.read(work,item["id"])
    if snapshot["project_id"]!=project or not snapshot["active"] and not snapshot["facts"]["counts"].get("publish_pending"):
        raise PlanError("任务已变化，请在任务中心核对最新状态")
    return dict(task=snapshot["ref"], labels=[item["label"]])


def _baseline(work, project, current, selected):
    cases = work.list_cases(project)
    if len(cases)>50:
        raise PlanError("工程较大，请用 @ 明确指定两次历史计算")
    previous = []
    for case in cases:
        cid = case["case_id"]
        for r in work.list_runs(cid):
            if (r["status"]!="completed" or not r.get("revision_id") or not r.get("created")
                    or r["created"]>=current["created"] or r["run_id"]==current["run_id"]):
                continue
            rid = r["run_id"]
            previous.append(dict(id=rid, label=f'{case["name"]} · {rid[:8]}',
                source=dict(kind="run",case_id=cid,revision_id=r["revision_id"],run_id=rid)))
            if len(previous)>50:
                raise PlanError("历史运行较多，请用 @ 明确指定两次计算")
    return _pick(previous,selected,"较早的已完成计算")


def suggest(work, project, kind, options):
    if not isinstance(options,dict) or set(options)-{"run","choice","pending"}:
        raise PlanError("请重新选择分析对象")
    if not project or project=="legacy":
        return dict(notice="请先打开有版本记录的工程，未发起新计算。")
    work.project_access(storage.checked_id(project))
    if kind=="resume":
        if options.get("pending") is True:
            return dict(resume_review=True)
        return _task(work,project,options.get("choice"))
    source = options.get("run")
    if not isinstance(source,dict) or source.get("kind")!="run":
        return dict(notice="请先打开要分析的已完成运行。不会使用未保存的草稿或自动重算。")
    current = experience.inspect(work,dict(project=project,source=source))
    if current["facts"]["sampling"]!="saved_frames":
        raise PlanError("当前运行仅有末帧，不能分析过程或比较峰值")
    refs = [current["ref"]]
    lo,hi = current["facts"]["window_s"]
    labels = ["当前运行 · "+source["run_id"][:8]]
    query = dict(sampling="saved_frames",axis="same",tool="review_displacement",material_from_tip_m=0)
    if kind=="compare":
        run = work.get_run(source["case_id"],source["run_id"])
        if not run.get("created"):
            raise PlanError("缺少当前运行的创建时间，请显式选择历史计算")
        match = _baseline(work,project,run,options.get("choice"))
        if "choices" in match:
            return match
        old = experience.inspect(work,dict(project=project,source=match["source"]))
        if old["facts"]["sampling"]!="saved_frames":
            raise PlanError("基准运行缺少时程，不能比较峰值")
        x,y = old["facts"]["window_s"]
        lo,hi = max(x,lo),min(y,hi)
        refs.insert(0,old["ref"])
        labels.insert(0,"历史运行 · "+match["label"])
        query = dict(sampling="saved_frames",axis="overview",tool="review_tension")
    if hi<=lo:
        raise PlanError("没有可用的正时长分析窗口")
    source = dict(runs=refs,query=dict(query,window_s=[lo,hi]))
    result = assessment.review(work,project,source)
    return dict(review=dict(source=source,digest=result["digest"]),labels=labels)
