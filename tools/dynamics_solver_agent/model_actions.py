"""Parse one explicit engineering intent. No model-provided paths, JS or file access."""
import json
import math
import re

from .planner import PlanError

NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
DIST = r"(?:" + NUMBER + r")(?:m|米)"
RANGE = rf"({NUMBER})(?:m|米)?(?:至|到|~|～|−|–|-)([+]?\d*\.?\d+)(?:m|米)"
VECTOR = rf"[\[(（]({NUMBER}),({NUMBER}),({NUMBER})[\])）]"
TARGET = r"(缆?末端|缆尾|拖点|缆口|节点#?\d+|材料位置" + DIST + ")"
LOADS = {"集中力":"nodal_forces", "点力":"nodal_forces", "分布力":"distributed_forces",
         "弹簧":"spring_dampers", "弹簧阻尼":"spring_dampers"}
LOAD = "(" + "|".join(LOADS) + ")"
PROPERTIES = {
    "EA": ("EA","N"), "EI": ("EI","N·m²"), "直径": ("diameter","m"),
    "线密度": ("mass_per_length","kg/m"), "湿重": ("wet_weight_per_length","N/m"),
    "单位长度阻尼": ("damping_per_length","N·s/m²"),
    **{k:(k,"") for k in ("Cd_n","Cd_t","Ca_n","Ca_t")},
}
HELP = ("建模指令示例：导入外部缆形，单位 mm，首点为缆口，相对拖点，无初始应变；"
        "设置分段材料：0-3 m 基段；3-10 m 护套，EA 2000 N；"
        "均匀重划网格 0.25 m；末端添加向下 20 N 集中力；设置拖点速度 (0.1,0,0) m/s。"
        "每次只修改当前草稿，保存和计算需另行确认。")
TOPICS = r"缆形|缆几何|中心线|几何库|几何版本|分段材料|均匀材料|第\d+段|网格|重划|加密|缆口渐变|集中力|点力|分布力|弹簧|缆口弯矩|缆口铰接|拖点|平台位姿"


def number(token):
    value = float(token)
    if not math.isfinite(value):
        raise PlanError("数值超出范围")
    return value


def vector(raw, unit):
    m = re.fullmatch(VECTOR + re.escape(unit), raw)
    if not m:
        raise PlanError("请给出三维分量 (X,Y,Z) 和单位 " + unit)
    return [number(x) for x in m.groups()]


def force(raw, unit):
    m = re.fullmatch(rf"(向上|向下|沿[+-]?[XYZ])({NUMBER})" + re.escape(unit), raw)
    if not m:
        return vector(raw, unit)
    direction = m[1].replace("向下","-Z").replace("向上","+Z")
    magnitude = number(m[2])
    if magnitude < 0:
        raise PlanError("已指定方向，请用非负的力值")
    v = [0,0,0]
    v["XYZ".index(direction[-1])] = -magnitude if "-" in direction else magnitude
    return v


def target(raw):
    if raw.startswith("节点"):
        return dict(kind="node", node=int(raw[2:].lstrip("#")))
    if raw.startswith("材料位置"):
        return dict(kind="material", s=number(raw[4:-1]))
    return dict(kind="head" if raw in ("拖点","缆口") else "tip")


def external(parts):
    fields = {"geometry.initial.kind":"xyz"}
    presets = {"全局坐标":("frame","global"),"相对拖点":("frame","tow"),
               "首点为缆口":("head","first"),"末点为缆口":("head","last"),
               "无初始应变":("rest_mode","unstrained")}
    for token in parts:
        if token in presets:
            key, value = presets[token]
        elif re.fullmatch("单位(?:为)?(?:m|mm|米|毫米)", token):
            key, value = "unit", "mm" if token.endswith(("mm","毫米")) else "m"
        elif m := re.fullmatch(r"(原长|材料原长|网格|网格间距)(" + DIST + ")", token):
            key, value = ("ds" if "网格" in m[1] else "rest_length"), number(m[2][:-1])
            if value <= 0:
                raise PlanError("原长和网格间距必须为正")
        else:
            raise PlanError("只接收导入选项，不接收文件路径。请在工作台中选择 CSV 或 TXT。")
        if "geometry."+key in fields:
            raise PlanError("请勿重复指定缆形转换参数")
        fields["geometry."+key] = value
    if "geometry.rest_length" in fields:
        if "geometry.rest_mode" in fields:
            raise PlanError("指定原长和无初始应变不能同时选择")
        fields["geometry.rest_mode"] = "specified"
    return fields


def material_table(raw):
    materials, rows = {}, []
    for part in re.split("[;；\n]",raw.strip()):
        head, *props = re.split("[,，]",part.strip())
        match = re.fullmatch(RANGE + r"[:：]?\s*(.{1,64})", re.sub(r"(?<=\d)\s+(?=[m米至到~～-])|(?<=[至到~～-])\s+", "", head))
        if not match:
            raise PlanError("请逐段提供起止位置和材料名称，用分号分段。例如 0-3 m 基段；3-10 m 护套，EA 2000 N")
        start, end = map(number,match.groups()[:2])
        name = match[3].strip(" 「」“”")
        if not name or re.search(r"[/\\=;；]|并运行|然后|再保存|并保存",name):
            raise PlanError("材料名称无效")
        if start != (rows[-1]["end"] if rows else 0) or start >= end:
            raise PlanError("材料区间须从 0 开始连续递增，不能重叠或留空")
        material = materials.setdefault(name,dict(name=name))
        if props and any(r["material"] == name for r in rows):
            raise PlanError("同名材料请仅在首次出现时指定参数")
        for item in props:
            m = re.fullmatch(r"([A-Za-z_一-鿿]+?)(?:=|为|:|：)?("+NUMBER+r")(.*)",re.sub(r"\s+","",item))
            if not m or m[1] not in PROPERTIES:
                raise PlanError("不支持的分段材料字段：" + item)
            key, unit = PROPERTIES[m[1]]
            if m[3] != unit or key in material:
                raise PlanError(m[1]+"请只填一次，单位："+(unit or "无量纲"))
            material[key] = number(m[2])
        rows.append(dict(end=end,material=name))
    return dict(materials=list(materials.values()),sections=rows)


def mesh(text):
    core, *extras = text.split(",")
    pattern = r"(?:网格重划|重划网格|重划|网格)(?:到|为|至|尺寸|间距)?"
    if m := re.fullmatch(r"(?:均匀)?"+pattern+"("+DIST+")",core):
        ds, policy = number(m[1][:-1]), dict(kind="uniform")
    elif m := re.fullmatch(r"(?:重划网格)?区间加密"+RANGE+r"(?:到|至)?("+DIST+")",core):
        ds, policy = None, dict(kind="local",start=number(m[1]),end=number(m[2]),fine=number(m[3][:-1]))
    elif m := re.fullmatch(r"(?:重划网格)?缆口渐变("+DIST+r")(?:加密到|最小间距|至)("+DIST+")",core):
        ds, policy = None, dict(kind="graded",end=number(m[1][:-1]),fine=number(m[2][:-1]))
    elif m := re.fullmatch(r"(?:重划网格)?曲率加密(?:阈值)?("+NUMBER+r")(?:1/m|m⁻¹|/m)(?:加密到|至)("+DIST+")",core):
        ds, policy = None, dict(kind="curvature",threshold=number(m[1]),fine=number(m[2][:-1]))
    else:
        raise PlanError("例如：均匀重划网格 0.25 m，集中力1绑定末端，弹簧1绑定材料位置2.5 m")
    bindings = {}
    for part in extras:
        if not ds and (m := re.fullmatch(r"(?:最大间距|基础网格)("+DIST+")",part)):
            ds = number(m[1][:-1])
        elif m := re.fullmatch("保留分界("+DIST+")",part):
            policy.setdefault("breaks",[]).append(number(m[1][:-1]))
        elif m := re.fullmatch(LOAD+r"([1-9]\d*)绑定("+TARGET+r"|固定编号)",part):
            key = "loads."+LOADS[m[1]]+"."+str(int(m[2])-1)
            if key in bindings or m[3].startswith("节点") or LOADS[m[1]]=="distributed_forces":
                raise PlanError("重划时请按载荷序号逐项绑定末端、拖点、材料位置或固定编号")
            bindings[key] = dict(kind="node") if m[3]=="固定编号" else target(m[3])
        else:
            raise PlanError("无法识别网格选项："+part)
    if ds is None or ds <= 0:
        raise PlanError("请明确最大间距，例如：最大间距 0.5 m")
    return dict(ds=ds, policy=policy, bindings=bindings)


def scale(text):
    if text in ("移除","无"):
        return None
    if m := re.fullmatch(r"恒定(?:倍率)?("+NUMBER+")",text):
        return dict(kind="constant",scale=number(m[1]))
    if m := re.fullmatch(r"斜坡("+NUMBER+r")s?(?:至|到|-|~)("+NUMBER+r")s,?倍率("+NUMBER+r")(?:到|至)("+NUMBER+")",text):
        return dict(kind="ramp", **dict(zip(("t0","t1","start_scale","end_scale"),map(number,m.groups()))))
    if m := re.fullmatch(r"正弦,?偏置("+NUMBER+r"),幅值("+NUMBER+r"),频率("+NUMBER+r")Hz,相位("+NUMBER+r")rad",text):
        return dict(kind="sinusoidal",**dict(zip(("offset","amplitude","frequency_hz","phase"),map(number,m.groups()))))
    raise PlanError("请明确时间函数，例如：设置集中力1时间函数为斜坡 0-2 s，倍率0到1")


def platform(text):
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise PlanError("平台位姿字段重复")
        return data

    def scalar(x):
        return type(x) in (int,float) and abs(x) < 1e308

    def vec(x):
        return isinstance(x,list) and len(x)==3 and all(map(scalar,x))

    try:
        data = json.loads(text,object_pairs_hook=unique)
    except (ValueError,RecursionError) as error:
        raise PlanError("请提供平台位姿 JSON，包含 offset_body 和 samples") from error
    if not isinstance(data,dict) or set(data)!={"offset_body","samples"} or not vec(data["offset_body"]) or not isinstance(data["samples"],list):
        raise PlanError("平台位姿需要三维安装偏移 offset_body 和 samples 数组")
    for row in data["samples"]:
        if not isinstance(row,dict) or set(row)!={"time","position","rpy_rad"} or not scalar(row["time"]) or not vec(row["position"]) or not vec(row["rpy_rad"]):
            raise PlanError("各行仅接受 time (s)、position (m) 和 rpy_rad (rad)")
    return dict(kind="platform-pose", **data)


def parse(request):
    """Return (tool, arguments) or None. Ordinary questions stay on the knowledge route."""
    s = re.sub(r"\s+","",request).replace("，",",").replace("：",":")
    if re.fullmatch(r"(?:查看|列出|打开)(?:工程)?几何库",s):
        return "geometry.list", {}
    if m := re.fullmatch(r"(?:引用|使用)(?:工程)?几何版本([a-f0-9]{4,64})",s):
        return "geometry.use", dict(version=m[1])
    if re.match(r"导入(?:外部|初始)?(?:缆形|缆几何|中心线)",s):
        if not re.fullmatch(r"导入(?:外部|初始)?(?:缆形|缆几何|中心线)(?:,.*)?",s):
            raise PlanError("请在工作台选择文件，不要提供路径。")
        return "geometry.import", dict(fields=external(s.split(",")[1:]))
    if m := re.fullmatch(r"(?:设置|修改)?分段材料[：:\s]+(.+)",request,re.S):
        return "material.sections", material_table(m[1])
    if s in ("恢复均匀材料","移除分段材料","删除分段材料"):
        return "material.uniform", {}
    if m := re.fullmatch(r"调整第([1-9]\d*)段([A-Za-z_一-鿿]+?)(乘以|设为)("+NUMBER+r")(.*)",s):
        if m[2] not in PROPERTIES:
            raise PlanError("请指定材料属性，例如 EA 或湿重")
        field, unit = PROPERTIES[m[2]]
        scale_by = m[3] == "乘以"
        if m[5] != ("" if scale_by else unit):
            raise PlanError("请检查材料参数单位，倍率不带单位")
        return "material.change", dict(index=int(m[1])-1,field=field,
                                       **{"factor" if scale_by else "value":number(m[4])})
    if m := re.fullmatch(r"调整集中力([1-9]\d*)(乘以|设为)(.+)",s):
        if m[2]=="设为":
            return "load.adjust",dict(index=int(m[1])-1,force=force(m[3],"N"))
        if not re.fullmatch(NUMBER,m[3]):
            raise PlanError("请提供无量纲倍率")
        return "load.adjust",dict(index=int(m[1])-1,factor=number(m[3]))
    if m := re.fullmatch(r"(?:将|把|设置|调整)?网格(?:间距|尺寸|大小)?(?:设为|设置为|调整为|改成|改为|减小到|加密到|为)("+DIST+")",s):
        return "mesh.remesh",mesh("均匀重划网格"+m[1])
    if re.match(r"(?:重划|网格重划|均匀重划|区间加密|缆口渐变|曲率加密)",s):
        return "mesh.remesh", mesh(s)
    if m := re.fullmatch(r"(?:删除|移除)(?:第)?"+LOAD+r"([1-9]\d*)",s):
        return "load.remove",dict(type=LOADS[m[1]],index=int(m[2])-1)
    if m := re.fullmatch(r"(?:设置|修改)"+LOAD+r"([1-9]\d*)时间函数(?:为|:)?(.+)",s):
        return "load.scale",dict(type=LOADS[m[1]],index=int(m[2])-1,function=scale(m[3]))
    # Additions require an explicit target. Edits require a one-based list index.
    if m := re.fullmatch(r"修改"+LOAD+r"([1-9]\d*)(?:为|:)(.+)",s):
        kind, idx, body = LOADS[m[1]], int(m[2])-1, m[3]
    elif m := re.fullmatch(r"(?:在)?"+TARGET+r"(?:施加|添加|增加)(?:一个)?(.+?)(?:的)?(?:集中力|点力)",s):
        return "load.point",dict(target=target(m[1]),force=force(m[2],"N"))
    elif m := re.fullmatch(r"(?:在)?"+TARGET+r"(?:施加|添加|增加)(?:一个)?(?:集中力|点力)[:,]?(.+)",s):
        return "load.point",dict(target=target(m[1]),force=force(m[2],"N"))
    elif m := re.fullmatch(r"(?:增加|添加|施加)"+LOAD+r":?(.+)",s):
        kind, idx, body = LOADS[m[1]], None, m[2]
    else:
        kind = None
    if kind=="nodal_forces":
        if not (m := re.fullmatch(TARGET+r",?(.+)",body)):
            raise PlanError("请指定受力位置和方向，例如：添加集中力 末端 向下20 N")
        return "load.point", dict(index=idx,target=target(m[1]),force=force(m[2],"N"))
    if kind=="distributed_forces":
        if not (m := re.fullmatch(r"(材料固定|距口固定),?"+RANGE+r",?(.+)",body)):
            raise PlanError("请指定材料固定或距口固定、作用区间和力密度 N/m")
        return "load.distributed", dict(index=idx,reference="material" if m[1]=="材料固定" else "fairlead",
                                        s0=number(m[2]),s1=number(m[3]),force_per_length=force(m[4],"N/m"))
    if kind=="spring_dampers":
        m = re.fullmatch(TARGET+r",锚点(.+?m)(?:,锚点速度(.+?m/s))?(?:,(?:自由长度|原长)("+NUMBER+r")m)?,刚度("+NUMBER+r")N/m,阻尼("+NUMBER+r")N(?:·|\*)?s/m",body)
        if not m:
            raise PlanError("例如：添加弹簧 节点5，锚点(1,0,-2.5)m，原长1 m，刚度1 N/m，阻尼0 N·s/m")
        length = {} if not m[4] else {"rest_length":number(m[4])}
        if length.get("rest_length",0)<0:
            raise PlanError("弹簧自由长度不能为负")
        return "load.spring", dict(index=idx,target=target(m[1]),anchor=vector(m[2],"m"),
                                   anchor_velocity=vector(m[3],"m/s") if m[3] else None,
                                   stiffness=number(m[5]),damping=number(m[6]),**length)
    if re.fullmatch(r"(?:导入|绑定)拖点轨迹(?:CSV)?",s,re.I):
        return "boundary.trajectory", {}
    if m := re.fullmatch(r"(?:设置|修改)?固定拖点(?:位置)?(?:为|:)?(.+)?",s):
        return "boundary.motion",dict(motion=dict(kind="fixed"),position=vector(m[1],"m") if m[1] else None)
    if m := re.fullmatch(r"(?:设置|修改)(?:匀速)?拖点速度(?:为|:)?(.+)",s):
        return "boundary.motion",dict(motion=dict(kind="constant-velocity",velocity=vector(m[1],"m/s")))
    if m := re.fullmatch(r"设置拖点(?:简谐|正弦)(?:运动)?,?幅值(.+?m),频率("+NUMBER+r")Hz,相位("+NUMBER+r")rad",s):
        return "boundary.motion",dict(motion=dict(kind="sinusoidal",amplitude=vector(m[1],"m"),
                                                  frequency_hz=number(m[2]),phase=number(m[3])))
    if m := re.fullmatch(r"设置平台位姿[:：\s]*(.+)",request,re.S):
        return "boundary.platform",dict(motion=platform(m[1]))
    if s in ("设置缆口铰接","恢复缆口铰接"):
        return "boundary.connection", {}
    if m := re.fullmatch(r"设置缆口弯矩(?:为|:)?(.+)",s):
        return "boundary.connection",dict(moment=vector(m[1],"N·m"))
    if re.match(r"^(?:设置|修改|添加|删除|增加|导入|移除|绑定)(?:分段材料|平台位姿|集中力|分布力|拖点|弹簧|缆口弯矩)",s):
        raise PlanError("请分别说明对象、数值和单位。"+HELP)
    return None
