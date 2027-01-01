"""Unambiguous scalar targets in an active edit request. Never execute a plan here."""
import math
import re
import unicodedata

FLOW = "environment.water.current.velocity"
KIND = "environment.water.current.kind"
DS = "geometry.ds"
GRID = r"网格(?:间距|尺寸|大小)|单元长度|空间步长|geometry\.ds"
WATER = r"流速|来流|水流|水(?:从|由)|current\.velocity"
HORIZONTAL = re.compile(r"(?:从|由)\s*([左右])\s*(?:往|向|至|到)\s*([左右])")
RELATIVE = {"减半":.5, "加倍":2, "翻倍":2, "加长一半":1.5, "延长一半":1.5, "缩短一半":.5}
DIGITS = "零一二三四五六七八九"
CN_NUMERALS = DIGITS + "〇两十百千万亿点半"
_CN_DIGITS = str.maketrans(DIGITS + "〇两", "012345678902")
_CN_INTEGER = re.compile(r"(?:(?P<q>[1-9])千)?(?:(?P<b>[1-9])百)?(?:(?P<t>[1-9])十)?(?P<u>[1-9])?")
NUMBER = r"(?:[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?|半|[一二两三四五六七八九]?十[一二三四五六七八九]?|[零一二两三四五六七八九])"
DIST = r"(?:mm|cm|m|毫米|厘米|米)"
TIME = r"(?:ms|s|毫秒|秒)"
DIVISOR = {"mm":1000, "毫米":1000, "cm":100, "厘米":100, "ms":1000, "毫秒":1000}
ASSIGN = r"\s*(?:也|的)?\s*(?:，\s*)?(?:改成|改为|改到|调到|调为|调整为|设置为|设为|为|至|到|[:=])?\s*"
SPEED = re.compile(r"(?<![a-z0-9.])(" + NUMBER + r")\s*(" + DIST + r")\s*/\s*(?:s|秒)(?![a-z])"
                   r"|每秒\s*(" + NUMBER + r")\s*(" + DIST + r")(?![a-z])")
AXIS = re.compile(r"([+-])\s*([xyz])(?:\s*轴)?|([xyz])\s*(?:轴)?\s*(正|负)(?:方向|向)?|([xyz])\s*(?:轴|向|分量|方向)")
SCALARS = {
    DS: (GRID, DIST),
    "geometry.line_length": (r"缆长|线长|总长|geometry\.line_length|(?:这根|这条)缆(?:索)?(?=改)|缆(?:索)?(?=加长|延长|缩短)", DIST),
    "time.dt": (r"时间步长?|time\.dt|\bdt", TIME),
    "time.t_end": (r"总时长|总时间|算到|算至|仿真时间|模拟时长|(?:总共|一共)模拟|time\.t_end", TIME),
}


def chinese_decimal(token):
    """Return decimal text for an explicit Chinese number, never guess an elided unit."""
    if token == "半":
        return "0.5"
    whole, dot, fraction = token.translate(_CN_DIGITS).partition("点")
    if not whole or (dot and not fraction.isdecimal()):
        return None
    if whole.startswith("十"):
        whole = "1" + whole
    if whole != "0":
        match = _CN_INTEGER.fullmatch(whole.replace("0", ""))
        if not match or not any(match.groups()):
            return None
        # A skipped place must be explicit: 一百零五 is 105; 一百五 is ambiguous.
        parts = match.groups()
        canonical = "".join((("0" if i and not parts[i-1] and any(parts[:i]) else "") + d + unit)
                            for i,(d,unit) in enumerate(zip(parts,("千","百","十",""))) if d)
        if canonical != whole:
            return None
        whole = "".join(d or "0" for d in parts).lstrip("0")
    return whole + ("." + fraction if dot else "")


def _value(number, unit):
    raw = chinese_decimal(number) if number[0] in CN_NUMERALS else number
    return float(raw) / DIVISOR.get(unit, 1)


def speeds(text):
    return [_value(a or c, b or d) for a, b, c, d in SPEED.findall(text)]


def simple_spacing(text):
    """Explicit remeshing, nonuniform grids and bindings still require the mesh tool."""
    text = unicodedata.normalize("NFKC", text).lower()
    return (re.search(GRID, text) and re.search(WATER + r"|减半|加倍|时间步|缆长", text)
            and not re.search(r"重划|加密|等分|划分|区间|渐变|曲率|局部|分段|绑定|载荷|集中力|点力|末端力|分布力|弹簧|保留分界", text))


def _flow(text, before, scope, speed):
    previous = before.get(FLOW) or [0, 0, 0]
    if not speed:
        return [0, 0, 0]
    axes = AXIS.findall(text)
    sides = HORIZONTAL.findall(text)
    if sides:
        if (len(sides) != 1 or axes or speed < 0 or sides[0][0] == sides[0][1]
                or before.get("geometry.initial.kind") != "horizontal-x"
                or re.search(r"屏幕|视图|镜头|相机|反向|局部坐标", text)):
            return None
        return [speed if sides[0][1] == "右" else -speed, 0, 0]
    if len(axes) == 1:
        sign, axis, named, direction, component = axes[0]
        index = "xyz".index(axis or named or component)
        vector = list(previous) if component or "分量" in text or scope == "flow_x" else [0, 0, 0]
        if (sign or direction) and speed < 0:
            return None
        vector[index] = -speed if sign == "-" or direction == "负" else speed
        return vector
    if axes or re.search("流向改|改变方向|反向|向[东南西北上下左右]|矢量", text):
        return None
    if scope == "flow_x":
        return [speed, *previous[1:]]
    length = math.hypot(*previous)
    if length and before.get(KIND) != "still" and speed > 0:
        return [v / length * speed for v in previous]
    return None


def targets(text, before, scope):
    """Use only the current draft and explicit field/value pairs, not history or examples."""
    found = {}
    initial = "geometry.initial.kind"
    if initial in before and re.search(r"(?:初始|一开始)[^，。]{0,12}(?:\+x|x\s*正向?|x\s*正方向)\s*水平", text):
        found[initial] = "horizontal-x"
    for key, (name, unit) in SCALARS.items():
        pattern = (r"(?:" + name + r")(?:\s*\(geometry\.ds\))?" + ASSIGN +
                   r"(?:(" + NUMBER + r")\s*(" + unit + r")(?![a-z/])|(" + "|".join(RELATIVE) + r"))")
        pairs = re.findall(pattern, text)
        if len(pairs) != 1 or key not in before:
            continue
        number, units, relative = pairs[0]
        value = (before[key] * RELATIVE[relative]
                 if relative else _value(number, units))
        if 0 < value < 1e308:
            found[key] = value
    values = speeds(text)
    if FLOW in before and re.search(WATER, text) and len(values) == 1 and abs(values[0]) < 1e308:
        vector = _flow(text, before, scope, values[0])
        if vector is not None:
            found[FLOW] = vector
            if values[0] and scope == "normal" and before.get(KIND) == "still":
                found[KIND] = "constant"
    return found
