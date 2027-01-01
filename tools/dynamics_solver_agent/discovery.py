"""Rank only authorized metadata. A search result never grants an operation."""
from functools import lru_cache

from . import search_rank, tool_registry
from .planner import PlanError

# Vocabulary for retrieval, not dispatch conditions. The model can rephrase and search again.
ALIASES = {
    "view.scene": "视窗网格 显示网格 关掉网格 隐藏网格 画面网格 背景格线 三维场景",
    "mesh.remesh": "网格间距 改间距 调网格尺寸 每隔 划一段 网格加密 重划网格",
    "skill.remesh-cable": "重新划分 均分 等分 载荷重绑 重绑载荷 分成 段数",
    "skill.review-mesh": "已有粗细 现有结果 已有结果 网格收敛 收敛分析 粗细网格",
    "skill.mesh-study": "新增网格 网格扫描 三档计算 网格收敛计算",
    "review_mesh": "网格收敛性 收敛分析 粗细结果 粗细网格",
    "file.results_zip": "导出计算结果 打包结果 下载结果 结果压缩包",
    "file.report_html": "导出报告 中文报告 生成报告 生成分析报告",
    "file.curve_csv": "导出曲线 曲线数据",
    "run_batch": "批算 批量 参数扫描 扫一遍 多组计算 一起跑",
    "run_solver": "重新求解 单次求解 算一次 运行 跑一次 计算一次",
    "update_parameters": "调整 参数设置 修改 改为 设为 网格尺寸 时间步 时长 流速",
    "save_case": "保存 保存版本 存盘",
    "get_run_input": "实际输入 使用的参数 上次计算 时间步 主时间步 缆长 运行输入",
    "get_tension_history": "缆口张力 缆口最大张力 最大拉力 峰值 张力峰值 时程 末帧",
    "revision.list": "最新版本 历史版本 版本列表",
    "task.status": "任务状态 任务进度 尝试次数 尝试 完成 失败原因",
    "get_parameter_schema": "参数字典 标准单位 单位 字段含义 参数定义 time.dt",
    "search_knowledge": "理论 资料 原理 公式 文档",
    "get_capabilities": "软件能力 是否支持 支持哪些",
}


def group(name):
    if name in ("search_knowledge", "get_capabilities", "get_parameter_schema", "read_document") or name.startswith("search_"):
        return "资料"
    if name.startswith(("review_", "get_result", "get_tension", "get_run_input")):
        return "结果"
    if name.startswith(("task.", "run_", "cancel_", "get_run_status")):
        return "任务"
    if name.startswith(("view.", "set_", "select_")):
        return "视图"
    return {"skill": "技能", "file": "文件", "project": "工程", "case": "工况",
            "revision": "工况"}.get(name.partition(".")[0], "建模")


@lru_cache(maxsize=64)
def _index(generation, grants, descriptors):
    # No questions, private skill bodies, runtime IDs, account data or results in the cache.
    rows = []
    for name, version, text, use in descriptors:
        tags = [name, text, *ALIASES.get(name, "").split()]
        rows.append(dict(id=name, version=version, title=text, category=group(name), aliases=tags,
                         summary=group(name)+" "+use+" "+" ".join(tags[2:])))
    return tuple(rows)


class Catalog:
    def __init__(self, snapshot, grants, ceiling=None):
        self.generation = snapshot["generation"]
        descriptors = tuple((r["id"], r["version"], r["description"], r["use_when"])
                            for r in tool_registry.descriptions(snapshot)
                            if ceiling is None or r["id"] in ceiling)
        self.rows = _index(self.generation, tuple(sorted(grants)), descriptors)
        self.groups = sorted({r["category"] for r in self.rows})

    def search(self, query="", category=None, page=0, limit=5):
        if (not isinstance(query, str) or len(query)>2000 or type(page) is not int or not 0<=page<=30
                or category is not None and category not in self.groups or not 1<=limit<=5):
            raise PlanError("工具检索范围无效")
        rows = [r for r in self.rows if not category or r["category"] == category]
        query = search_rank.normalize(query.strip())
        mode = "browse"
        if query:
            scores = {row["id"]: sum(len(a)**2 for a in row["aliases"] if a.lower() in query) for row in rows}
            hits = sorted((k for k in scores if scores[k]), key=lambda k: (-scores[k], k))
            ids, mode = search_rank.rank(query, rows, hits, exact=hits[:2])
        else:
            ids = [row["id"] for row in rows] if category else []
        start = page * limit
        return dict(names=ids[start:start+limit], more=len(ids)>start+limit, mode=mode)
