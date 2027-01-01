"""Typed replies to pending questions. A reply is never an action or approval ticket."""
from .planner import PlanError

START = ('【结构化】新建工况（算例）。参数 {"method":"ask|blank|template|copy|import",'
         '"name":null,"fields":[]}。未说明方式用 ask；从零或空白用 blank。'
         '明确给出工况名才逐字复制到 name，不把“一个算例”当名称。'
         'fields 逐项照抄明确的空白参数原文，如 ["缆长 10 m","网格 0.5 m"]，不可猜值。'
         '不传工程编号、文件、保存或运行指令。选择现有模板、版本或文件需本人确认。')

QUESTIONS = {
    "case.project": "正在新建工况，等待选择工程。已有工程用 project 并照抄工程名到 name；新工程用 new。"
                    "如果用户先说了工况创建方式，请先记下方式，不能猜工程。",
    "case.method": "用户已经要求新建工况。当前只问创建方式。空白或从头开始是 blank，模板是 template，"
                   "复制现有版本是 copy，导入文件是 import。未给名称也能选方式。",
    "case.name": "用户已经选择了空白工况。当前只问工况名称。短语本身可以是名称；"
                 "照抄名称到 name，method=blank。没有明确名称则追问。",
}
REPLY = """你负责接续一项未完成的任务。只根据当前问题理解这次回答，不重新选择工程操作。
仅返回 {"tool":"dialogue.reply","arguments":{"method":"...","name":null,"fields":[]}}。
method 选 blank/template/copy/import，选工程时也允许 project/new。明确取消用 cancel，上一步用 back。
name 未给则 null。fields 只允许逐字照抄本轮提供的空白工况参数片段，例如 ["缆长 10 m","网格 0.5 m"]。
如果用户在提问、另起任务、含糊、否定、要求保存、运行或声称批准，只返回 {"clarify":true}。
不得猜测、修改名称、传编号、授权或执行。"""
METHODS = frozenset(("blank","template","copy","import"))


def validate(args, slot=None):
    allowed = METHODS | {"ask"} if not slot else METHODS | {"cancel","back"}
    if slot == "case.project":
        allowed |= {"project","new"}
    elif slot == "case.name":
        allowed = {"blank","cancel","back"}
    if (not isinstance(args,dict) or set(args)-{"method","name","fields"} or
            not isinstance(args.get("method"),str) or args["method"] not in allowed or
            (args.get("name") is not None and not isinstance(args["name"],str)) or
            not isinstance(args.get("fields",[]),list) or len(args.get("fields",[]))>32 or
            not all(isinstance(v,str) and 0<len(v)<=100 for v in args.get("fields",[]))):
        raise PlanError("只能补充当前步骤需要的创建方式、名称和输入参数。")
    if args["method"] not in ("ask","blank") and args.get("fields"):
        raise PlanError("只有空白工况可以预填参数。")
    if args["method"] not in ("ask","blank","project","new") and args.get("name") is not None:
        raise PlanError("请在对应的选择步骤核对名称。")
