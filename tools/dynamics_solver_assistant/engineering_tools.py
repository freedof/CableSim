"""Structured page edits. Resolve project versions here; file bytes stay in the tab."""
from dynamics_solver_agent import editor_tools, modeling_arguments as modeling

from .modeling import NAME, Blocked, check
from .workbench_mcp import select, tool


def choices(*items):
    return dict(type="string", enum=list(items))


def table(fields, required, limit=48):
    return dict(type="array", minItems=1, maxItems=limit, items=dict(
        type="object", properties=fields, required=required, additionalProperties=False))


KINDS = {"geometry":"geometries", "material":"materials",
         "seabed":"attachments/seabed","trajectory":"attachments/trajectory"}
LIST = tool("page_resources", "只读列出本工程几何、材料、海床或轨迹的名称、版本和类型。查已归档材料传 archived=true。不返回文件内容。",
            ["kind"], kind=choices(*KINDS), offset=dict(type="integer",minimum=0), archived=dict(type="boolean"))
NUM = dict(type="number")
SOLID = dict(rho=NUM, diameter_mm=NUM, modulus_gpa=NUM)
CONVERT = tool("convert_material","仅换算实心圆材料，不修改。体密度 kg/m³、直径 mm、模量 GPa、水密度 kg/m³。"
               "给出每米质量、湿重、直径、EA 和 EI。缺少输入先问，不能用外径推算复合缆。",
               [*SOLID,"water_density"], **SOLID,water_density=NUM)
VERSION = dict(type="integer", minimum=1)
RESOURCE_NAME = dict(type="string",minLength=1,maxLength=200)
DRAFT_RESOURCE = tool("propose_draft_resource","仅对本会话独立模板草稿选用工程资源版本，不用于页面编辑器。",
                      ["kind","name"],kind=choices("geometry","material"),name=RESOURCE_NAME,version=VERSION)
DRAFT_RESOURCE.annotations.readOnlyHint = DRAFT_RESOURCE.annotations.idempotentHint = False
VECTOR = dict(type="array", minItems=3, maxItems=3, items=NUM)
POSE = dict(time=NUM, position=VECTOR, rpy_rad=VECTOR)
MOTION = dict(kind=choices("fixed","constant-velocity","sinusoidal"), velocity=VECTOR,
              amplitude=VECTOR, frequency_hz=NUM, phase=NUM)
TOOLS = [
    tool("propose_page_upload","只将海床规则网格或拖点轨迹 CSV 上传到本工程文件库。用户选择文件，不传路径。"
         "新增只填 kind，更新另填已有名称 update_name 和当前基版号 base_version。不修改草稿。",
         ["kind"],kind=choices("seabed","trajectory"),update_name=RESOURCE_NAME,base_version=VERSION),
    tool("propose_page_solid","用实心圆材料自动换算并应用到页面草稿。rho 为体密度 kg/m³，diameter_mm 为直径 mm，"
         "modulus_gpa 为模量 GPa。水密度取工况，不自动入库。只用于明确的均质实心圆。",list(SOLID),**SOLID),
    tool("propose_page_publish","将当前草稿的基础材料存入工程材料库，保留实心圆定义或等效参数与拉力曲线。"
         "新建仅填 name；明确发布新版时另填当前基版号 base_version。不会替换工况材料。",
         ["name"],name=NAME,base_version=VERSION),
    tool("propose_page_archive","归档或恢复本工程材料，须指定名称及当前基版号。不删除历史版本。",
         ["name","base_version","archived"],name=NAME,base_version=VERSION,archived=dict(type="boolean")),
    tool("propose_page_boundary", "更改拖点边界，一次一个 op：motion 设置固定位置、匀速或正弦运动；"
         "connection 铰接或指定弯矩；platform 平台位姿；trajectory 由用户选择轨迹 CSV，禁止路径。"
         + " ".join(op+"："+modeling.FORMATS["boundary."+op] for op in ("motion","connection","platform")),
         ["op"], op=choices("motion","connection","platform","trajectory"),
         motion=dict(type="object", properties=MOTION, required=["kind"], additionalProperties=False),
         position=VECTOR, moment=VECTOR, offset_body=VECTOR, samples=table(POSE,list(POSE))),
    tool("propose_page_resource", "按本工程资源完整名称和版本号选用材料、外部缆形、海床网格或拖点轨迹。未指定版本取唯一最新。"
         "同名有歧义先询问。不是发布或修改资源。", ["kind","name"], kind=choices(*KINDS),
         name=RESOURCE_NAME, version=VERSION),
    tool("propose_page_geometry", "导入本地外部缆形 CSV/TXT。"+modeling.FORMATS["geometry.import"]+
         "须明确材料原长处理方式。仅上传到工程几何库、不改草稿时填 library_only=true。"
         "发布几何新版另填已有资源 update_name 和基版号 base_version。", ["unit","frame","head","rest_mode"],
         unit=choices("m","mm"), frame=choices("global","tow"), head=choices("first","last"),
         rest_mode=choices("specified","unstrained"), rest_length=NUM, ds=NUM,
         library_only=dict(type="boolean"), update_name=RESOURCE_NAME,base_version=VERSION),
    tool("propose_page_curve", "基础材料拉力曲线。手填用 points，必须包括原点，strain_percent 填百分数，"
         "1% 填 1，force_N 填牛顿。或只传 csv=true 由用户选择 CSV。不可用于动态收放。",
         points=table(dict(strain_percent=NUM,force_N=NUM),["strain_percent","force_N"],256),
         csv=dict(type="boolean",enum=[True])),
    tool("propose_page_sections", "设置完整分段表："+modeling.FORMATS["material.sections"]+
         "恢复均匀材料只传 uniform=true。单段修改只传 index(从0开始)、field、value 或 factor。",
         materials=table(dict(name=NAME,**{k:NUM for k in modeling.PROPS}),["name"]),
         sections=table(dict(end=NUM,material=NAME),["end","material"]),
         uniform=dict(type="boolean",enum=[True]), index=dict(type="integer",minimum=0),
         field=choices(*modeling.PROPS),value=NUM,factor=NUM),
]
for op in ("payout","schedule","model","seabed","solver","defaults","history"):
    key = "editor."+op
    spec = editor_tools.contract(key)
    TOOLS.append(tool("propose_page_"+op,editor_tools.HELP[key],spec["required"],**spec["properties"]))
for item in TOOLS:
    item.annotations.readOnlyHint = item.annotations.idempotentHint = False
NAMES = {t.name for t in TOOLS}


def _rows(bridge, kind, archived=False):
    target = bridge.page or bridge.project
    check(target and isinstance(kind,str) and kind in KINDS, "请先选择工程和资源类别。")
    pid = target["project_id"]
    bridge._access(pid,"read")
    rows = bridge._api(f"projects/{pid}/{KINDS[kind]}")["items"]
    return [row for row in rows if row["project_id"]==pid and bool(row.get("archived"))==archived]


def convert(bridge,args):
    try:
        check(not bridge.stopped and bridge.active(),"请重新核对登录授权。")
        modeling.keys(args,"rho diameter_mm modulus_gpa water_density")
        modeling.require(all(map(modeling.positive,args.values())))
        return bridge._api("inputs/material",dict(args,element="der-axial-bending",route="line"))
    except (Blocked,modeling.PlanError,TypeError,ValueError):
        return dict(state="blocked",reason="请核对实心圆密度、直径、模量、水密度及登录状态。")


def resources(bridge,args):
    try:
        check(not bridge.stopped and bridge.active() and isinstance(args,dict)
              and "kind" in args and not args.keys()-{"kind","offset","archived"}, "无法核对工程或查询参数。")
        start = args.get("offset",0)
        check(type(start) is int and start>=0, "分页起点无效。")
        archived=args.get("archived",False)
        check(type(archived) is bool and (not archived or args["kind"]=="material"),"请核对归档筛选条件。")
        rows = _rows(bridge,args["kind"],archived)
        items = []
        for row in rows[start:start+20]:
            item = select(row,"name","version","points")
            if archived:
                item["archived"]=True
            if "definition" in row:
                d = row["definition"]
                item["mode"] = "curve" if isinstance(d.get("EA"),dict) else d["mode"]
            items.append(item)
        return dict(items=items,total=len(rows),offset=start)
    except Blocked as exc:
        return dict(state="blocked",reason=str(exc))


def _pin(bridge,args,archived=False):
    modeling.keys(args,"kind name","version")
    label = args["name"]
    modeling.require(isinstance(label,str) and label.strip())
    rows = _rows(bridge,args["kind"],archived)
    if "version" in args:
        ver = args["version"]
        modeling.require(type(ver) is int and ver>0)
        rows = [r for r in rows if r["version"]==ver]
    else:
        rows = list({r["resource_id"]:r for r in reversed(rows)}.values())
    hits = [r for r in rows if r["name"]==label]
    check(len(hits)==1,"本工程没有唯一匹配的可用版本，请核对名称和版本号。")
    return select(hits[0],"name","version","version_id","resource_id","sha256")


def publication(bridge,kind,label,version,archived=False):
    modeling.require(isinstance(label,str) and label.strip()==label and label.isprintable()
                     and 0<len(label)<=(80 if kind=="material" else 200))
    if version is None:
        check(not any(r["name"].casefold()==label.casefold() for flag in (False,True)
                      for r in _rows(bridge,kind,flag)), "存在同名材料，请核对当前版本，明确是否发布新版。")
        return dict(name=label)
    pin=_pin(bridge,dict(kind=kind,name=label),archived)
    check(type(version) is int and version==pin["version"],"基版已变化，请先核对最新版本。")
    return dict(name=label,base=pin)


def command(bridge,name,args):
    info = bridge.page["editor"]
    modeling.require(isinstance(args,dict))
    if name=="propose_page_upload":
        modeling.keys(args,"kind","update_name base_version")
        kind=args["kind"]
        modeling.require(kind in ("seabed","trajectory"))
        dest={}
        if len(args)>1:
            modeling.require(type(args.get("base_version")) is int)
            dest=publication(bridge,kind,args["update_name"],args["base_version"])
        return dict(id=kind+".publish.file",args=dest)
    if name=="propose_page_solid":
        modeling.keys(args,"rho diameter_mm modulus_gpa")
        modeling.require(all(map(modeling.positive,args.values())))
        return dict(id="material.solid",args=args)
    if name=="propose_page_publish":
        modeling.keys(args,"name","base_version")
        return dict(id="material.publish",args=publication(bridge,"material",args["name"],args.get("base_version")))
    if name=="propose_page_archive":
        modeling.keys(args,"name base_version archived")
        modeling.require(type(args["archived"]) is bool and type(args["base_version"]) is int)
        pin=publication(bridge,"material",args["name"],args["base_version"],not args["archived"])
        return dict(id="material.archive",args=dict(pin,archived=args["archived"]))
    if name=="propose_page_boundary":
        op = args.get("op")
        modeling.require(op in ("motion","connection","platform","trajectory"))
        key = "boundary."+op
        params = {k:v for k,v in args.items() if k!="op"}
        if op=="platform":
            modeling.require(isinstance(params.get("samples"),list) and len(params["samples"]) <= 48)
        return dict(id=key,args=modeling.checked(key,params,info,""))
    if name=="propose_page_resource":
        check(not info.get("blank") or args.get("kind") in ("material","geometry"),
              "请先完成空白草稿，再应用海床或轨迹。")
        return dict(id=args.get("kind","")+".library",args=_pin(bridge,args))
    if name=="propose_page_geometry":
        modeling.require({"unit","frame","head","rest_mode"} <= args.keys())
        fields=dict(args)
        upload=fields.pop("library_only",False)
        modeling.require(type(upload) is bool)
        dest={}
        if upload and ("update_name" in fields or "base_version" in fields):
            modeling.require(type(fields.get("base_version")) is int)
            dest=publication(bridge,"geometry",fields.pop("update_name"),fields.pop("base_version"))
        params=modeling.checked("geometry.import",fields,info,"")
        return dict(id="geometry.publish.file" if upload else "geometry.file",args=dict(params,**dest))
    if name=="propose_page_curve":
        if args.keys()=={"csv"} and args["csv"] is True:
            return dict(id="curve.file",args={})
        modeling.keys(args,"points")
        pts = args["points"]
        modeling.require(isinstance(pts,list) and 2<=len(pts)<=256)
        prev = (0,0)
        for i,row in enumerate(pts):
            modeling.keys(row,"strain_percent force_N")
            x,y = row["strain_percent"],row["force_N"]
            modeling.require(modeling.scalar(x) and modeling.scalar(y))
            check((x==y==0 if not i else x>prev[0] and y>prev[1]),"拉力表应从 0%、0 N 开始，两列严格递增。")
            prev = x,y
        return dict(id="curve.points",args=args)
    if name=="propose_page_sections":
        if args.keys()=={"uniform"} and args["uniform"] is True:
            return dict(id="material.uniform",args={})
        if "index" in args:
            return dict(id="material.change",args=modeling.checked("material.change",args,info,""))
        modeling.section_table(args,info)
        return dict(id="material.sections",args=args)
    key = "editor."+name.removeprefix("propose_page_")
    editor_tools.validate(key,args)
    return dict(id=key,args=args)
