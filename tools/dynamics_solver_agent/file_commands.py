"""F20-10h. A model may classify one request, never select a file, path or run."""
import http.client
import re
import unicodedata

from dynamics_solver_backend import storage
from . import registry
from .planner import PlanError
from .skill_runner import PreviewTickets
from .skill_selection import COMPUTE, DENY, GUIDE, NEGATIVE
from .view_commands import _pinned, _scope

IMPORTS = {"import_case": "用户选取工况配置 JSON 或 ZIP", "import_grid": "绑定海床网格文件",
           "import_motion": "绑定拖点运动轨迹 CSV"}
INPUTS = {"input_json": "当前输入 JSON", "input_zip": "含资源的当前输入 ZIP",
          "original": "原始导入的 JSON 字节", "revision_zip": "已保存版本的输入 ZIP"}
RESULTS = {"results_zip": "完整计算结果 ZIP", "report_html": "中文分析报告 HTML",
           "curve_csv": "当前曲线数据 CSV", "curve_png": "当前曲线图片 PNG", "curve_svg": "当前曲线矢量图 SVG"}
PROMPT = (
    '仅分类工作台文件请求。request 是用户文本，fields 是允许的操作及说明。'
    '只返回 {"file":"操作键"}，无法确定、没有对应项或多项要求返回 {"file":null}。'
    '不选路径、不读取文件、不修改模型。图像默认 PNG，矢量图 SVG；输入包不同于完整结果包。'
    '下载历史版输入包选 revision_zip；导入配置无论 JSON 或 ZIP 均选 import_case。'
)
INVALID = "请明确指定一项文件操作和目标格式。仅处理当前页面，不接受文件路径或复合命令。"
BLOCK = re.compile(r"[/\\]|\.{2}|[<>]|[\r\n]|(?:pdf|docx?|xlsx?|excel|jpe?g|gif|mp4|stl|step|rar|7z|tar|exe)(?![a-z])|"
                   r"批量|全部工况|发送到|上传到|保存到|另存到|邮件|运行号|最近一次|第\s*\d+|"
                   r"改为|修改|更新参数|新建工程|并保存|并计算|开始计算|执行计算|提交|启动求解|然后|顺便", re.I)


def _intent(text):
    """Bind the allowed domain and format independently of the provider."""
    if (not 0 < len(text) <= 300 or any(p.search(text) for p in (DENY, GUIDE, NEGATIVE, COMPUTE, BLOCK))
            or not re.search(r"导入|上传|加载|绑定|导出|下载|另存|保存|生成|打包|出一份|做一份", text)):
        raise PlanError(INVALID)
    formats = set(re.findall(r"json|zip|csv|png|svg|html", text.lower()))
    if len(formats) > 1 or len(re.findall("导出|下载|另存", text)) > 1:
        raise PlanError(INVALID)
    fmt = next(iter(formats), "")
    if re.search(r"导入|上传|加载|绑定", text) and not re.search(r"(?:下载|导出).*原始导入", text):
        grid = bool(re.search(r"海床|地形|海底", text))
        motion = bool(re.search(r"轨迹|拖点|导缆口运动", text))
        if (grid and motion or re.search(r"导出|报告|下载|另存|计算结果|保存", text)
                or fmt not in (("", "csv") if grid or motion else ("", "json", "zip"))
                or not (grid or motion or fmt or re.search("工况|配置|输入包|算例", text))):
            raise PlanError(INVALID)
        return IMPORTS, "import_grid" if grid else "import_motion" if motion else "import_case"
    if re.search(r"报告|html", text, re.I):
        if fmt not in ("", "html") or re.search("英文|外文", text):
            raise PlanError(INVALID)
        return RESULTS, "report_html"
    if re.search(r"曲线|时程图|分布图", text):
        if not fmt:
            fmt = "svg" if "矢量" in text else "csv" if "数据" in text else "png" if re.search("图片|图像|截图", text) else ""
        if fmt not in ("png", "csv", "svg"):
            raise PlanError("请指定当前曲线的格式：PNG 图片、SVG 矢量图或 CSV 数据。")
        return RESULTS, "curve_"+fmt
    if "结果" in text and not re.search("输入|配置", text):
        if fmt not in ("", "zip"):
            raise PlanError("完整结果仅支持 ZIP。可单独导出当前曲线 CSV，JSON 仅用于工况输入。")
        return RESULTS, "results_zip"
    if re.search("配置|输入|草稿|原始文件|原件|json", text, re.I):
        if fmt not in ("", "json", "zip"):
            raise PlanError(INVALID)
        if re.search("原始|原件|原文", text):
            if fmt == "zip":
                raise PlanError(INVALID)
            return INPUTS, "original"
        if re.search("历史版|已保存版|存档版|当前版本", text):
            if fmt == "json":
                raise PlanError(INVALID)
            return INPUTS, "revision_zip"
        bundle = re.search("资源|附件|打包|输入包|压缩包", text)
        if bundle and fmt == "json":
            raise PlanError("带附件的输入请使用 ZIP。")
        return INPUTS, "input_zip" if bundle or fmt == "zip" else "input_json"
    raise PlanError(INVALID)


def _bound_format(text, selected):
    """Check the chosen format and direction without guessing a different action."""
    target = selected.split(".",1)[1]
    fields = next((group for group in (IMPORTS,INPUTS,RESULTS) if target in group),None)
    if not fields or not 0<len(text)<=300 or any(p.search(text) for p in (DENY,NEGATIVE,BLOCK)):
        raise PlanError(INVALID)
    formats = set(re.findall(r"json|zip|csv|png|svg|html",text.lower()))
    accepted = {"import_case":{"json","zip"}, "import_grid":{"csv"}, "import_motion":{"csv"},
                "original":{"json"}}.get(target,{target.split("_")[-1]})
    if len(formats)>1 or not formats<=accepted:
        raise PlanError(INVALID)
    if target=="report_html" and re.search("英文|外文",text):
        raise PlanError(INVALID)
    return fields, target


def validate_scope(tool,args):
    target=tool.split(".",1)[1]
    if args is None:
        return
    if not isinstance(args,dict) or args.keys()-{"scope"}:
        raise PlanError(INVALID)
    scope=args.get("scope","current")
    if (scope not in ("current","draft","single","comparison") or
            target in RESULTS and scope=="draft" or target in IMPORTS and scope not in ("current","draft")):
        raise PlanError(INVALID)


def _verify(work, model, ctx):
    if model.version != ctx["version"]:
        raise storage.Conflict("模型配置已变化，请重新确认")
    project, cid = ctx["project"], ctx["case_id"]
    _scope(work, project, cid)
    if ctx["target"] in IMPORTS or ctx["target"] == "report_html":
        work.identity.require(project, "write")
    if ctx["target"] == "revision_zip":
        if not cid or not ctx["revision_id"]:
            raise PlanError("请先打开要下载的已保存版本")
        work.get_revision(cid, ctx["revision_id"])
    for item in ctx["sources"]:
        _scope(work, project, item["case_id"])
        if _pinned(work, item["case_id"], item["run_id"]) != item:
            raise storage.Conflict("运行或版本已变化，请重新确认")


class FileCommands:
    def __init__(self):
        self.prompts, self.plans = PreviewTickets(), PreviewTickets()
        self.prompts.lifetime = self.plans.lifetime = 120

    def preview(self, owner, work, model, data, *, selected=None, arguments=None):
        if set(data) != {"project", "case_id", "revision_id", "sources", "request"} or not isinstance(data["request"], str):
            raise PlanError(INVALID)
        text = unicodedata.normalize("NFKC", data["request"]).strip()
        fields, target = _bound_format(text,selected) if selected else _intent(text)
        project = storage.checked_id(data["project"])
        cid, sources = data["case_id"], data["sources"]
        if not isinstance(sources, list) or len(sources) > 4:
            raise PlanError(INVALID)
        if selected:
            validate_scope(selected,arguments)
            scope=(arguments or {}).get("scope","current")
            if (scope=="draft" and sources or scope=="single" and len(sources)!=1 or
                    scope=="comparison" and len(sources)<2):
                raise PlanError("当前页面与指定的文件来源不一致，请先打开目标草稿、运行或对比视图。")
        if not sources and (fields is RESULTS or not selected and fields is INPUTS and re.search("运行|结果", text)):
            raise PlanError("请先打开已完成的计算结果")
        if sources and (fields is IMPORTS or target == "original" or not selected and "草稿" in text):
            raise PlanError("请先返回建模草稿，避免把历史结果当作输入")
        if not selected and re.search("对比|对照", text) and len(sources) < 2:
            raise PlanError("请先打开对比视图并显示要导出的运行")
        if not selected and len(sources) > 1 and re.search("单次|单个|仅基准", text):
            raise PlanError("请先退出对比视图，再导出单次运行")
        refs = []
        for row in sources:
            if not isinstance(row, dict) or set(row) != {"case_id", "run_id", "revision_id"}:
                raise PlanError(INVALID)
            if not row["case_id"] or not refs and row["case_id"] != cid:
                raise PlanError(INVALID)
            _scope(work, project, row["case_id"])
            ref = _pinned(work, row["case_id"], storage.checked_id(row["run_id"]))
            if ref["revision_id"] != row["revision_id"] or ref in refs:
                raise PlanError("运行重复或输入版本不匹配")
            refs.append(ref)
        rev = data["revision_id"]
        if rev is not None:
            storage.checked_id(rev)
        ctx = dict(project=project, case_id=cid, revision_id=rev, sources=refs, version=model.version,
                   target=target, outbound=dict(request=text, fields=fields))
        _verify(work, model, ctx)
        if selected:
            return dict(outbound=ctx["outbound"],plan=self._plan(owner,ctx,{"file":target}))
        digest = registry.fingerprint(ctx)
        return dict(project=project, outbound=ctx["outbound"], plan_digest=digest,
                    preview_id=self.prompts.issue(owner, digest, ctx))

    def interpret(self, owner, work, model, data):
        if set(data) != {"project", "preview_id", "plan_digest"}:
            raise PlanError(INVALID)
        _, ctx = self.prompts.take(owner, data)
        _verify(work, model, ctx)
        if not model.lock.acquire(blocking=False):
            raise PlanError("模型繁忙，未执行文件操作")
        try:
            values = model._chat(PROMPT, ctx["outbound"], live=None, timeout=25)
        except (OSError, ValueError, http.client.HTTPException, TypeError, LookupError, RecursionError, AttributeError):
            raise PlanError("模型未返回有效的文件操作") from None
        finally:
            model.lock.release()
        if values != {"file": ctx["target"]}:
            raise PlanError("模型识别的文件操作与请求不一致，请核对目标和格式")
        return self._plan(owner,ctx,values)

    def _plan(self, owner, ctx, values):
        ctx["values"] = values
        digest = registry.fingerprint(ctx)
        return dict(project=ctx["project"], version=ctx["version"], values=values, plan_digest=digest,
                    preview_id=self.plans.issue(owner, digest, ctx))

    def check(self, owner, work, model, data):
        if set(data) != {"project", "preview_id", "plan_digest"}:
            raise PlanError(INVALID)
        _, ctx = self.plans.take(owner, data)
        _verify(work, model, ctx)
        return dict(values=ctx["values"])
