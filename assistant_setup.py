"""Interactive local assistant setup using only authenticated workbench routes."""
import getpass
import http.client
import json
import re
import sys
from urllib.parse import urlsplit
import warnings

PERSONAL = "agent/my-model"
DEFAULT = "agent/admin-model"
PROVIDERS = (
    ("火山方舟 · 模型套餐", "https://ark.cn-beijing.volces.com/api/plan/v3/chat/completions"),
    ("火山方舟 · 标准接口", "https://ark.cn-beijing.volces.com/api/v3/chat/completions"),
    ("DeepSeek", "https://api.deepseek.com/chat/completions"),
    ("OpenAI", "https://api.openai.com/v1/chat/completions"),
    ("阿里云百炼 · 北京", "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"),
)
PROBE_ERRORS = ("API Key 无效或已过期", "当前密钥没有模型访问权限", "模型额度不足或请求过于频繁",
                "无法连接模型，请检查网络、证书和接口地址", "已连接，但未收到有效的工具调用，请核对模型能力",
                "该接口不在服务器允许的 HTTPS 地址列表中", "请填写公网 HTTPS Chat Completions 完整地址",
                "请先在服务器安装智能助手运行环境和依赖", "有进行中的助手操作，请稍后再保存")


def secret(prompt):
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except getpass.GetPassWarning:
            raise RuntimeError("当前终端不能隐藏输入，请在独立终端中运行。") from None


class Workbench:
    def __init__(self, port):
        self.port = port
        self.headers = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}

    def __call__(self, path, data=None):
        con = http.client.HTTPConnection("127.0.0.1", self.port, timeout=35)
        try:
            con.request("GET" if data is None else "POST", "/api/v2/" + path,
                        None if data is None else json.dumps(data), self.headers)
            response = con.getresponse()
            if path == "auth/login" and response.status == 200:
                self.headers["Cookie"] = response.getheader("Set-Cookie", "").split(";")[0]
            payload = json.loads(response.read(65537))
            if not isinstance(payload, dict):
                raise ValueError()
            if response.status != 200:
                reason = payload.get("error")
                if reason in PROBE_ERRORS:
                    raise RuntimeError(reason)
                raise RuntimeError({401: "登录失败或会话已过期。", 403: "没有权限执行该操作。",
                                    409: "设置已变化或测试已过期，请重新核对。",
                                    429: "请求过于频繁，请稍后再试。"}.get(
                    response.status, f"工作台拒绝请求（HTTP {response.status}），请核对账号或配置。"))
            return payload
        except (ValueError, OSError, http.client.HTTPException):
            raise RuntimeError("工作台响应异常，请核对状态；写入结果未知时不要重复提交。") from None
        finally:
            con.close()

    def login(self):
        login = input("工作台账号：").strip()
        if not login:
            raise RuntimeError("请输入工作台账号。")
        self("auth/login", dict(login=login, password=secret("工作台密码（隐藏输入）：")))
        session = self("auth/session")
        self.headers["X-Workbench-Session"] = session["tag"]
        # MySQL returns a TINYINT flag; the server still authorizes each action.
        return session["user"]["is_manager"] == 1

    def close(self):
        if "X-Workbench-Session" in self.headers:
            try:
                self("auth/logout", {})
            except RuntimeError:
                print("未能确认本次终端会话已退出，请检查服务。")
        self.headers.clear()


def confirm(prompt):
    return input(prompt + " [y/N]：").strip().lower() == "y"


def endpoint():
    for n, (name, _) in enumerate(PROVIDERS, 1):
        print(f"  {n}  {name}")
    print("  6  其他兼容 Chat Completions 的 HTTPS 接口")
    n = input("服务编号：").strip()
    if n == "6":
        url = input("完整 HTTPS 地址（不含密钥）：").strip()
    elif n in ("1", "2", "3", "4", "5"):
        url = PROVIDERS[int(n)-1][1]
    else:
        raise RuntimeError("无效的服务编号。")
    address = urlsplit(url)
    if (address.scheme != "https" or not address.hostname or address.username is not None
            or address.query or address.fragment or not address.path.endswith("/chat/completions")
            or not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]+)?/[a-zA-Z0-9._~/-]+", url)):
        raise RuntimeError("请输入不含账号、查询参数或密钥的 HTTPS Chat Completions 地址。")
    print("请求地址：", url)
    return url


def model_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", value):
        raise RuntimeError("请核对模型 ID。")
    return value


def configure(call, scope):
    personal = scope == PERSONAL
    label = "个人模型" if personal else "工作区默认模型"
    current = call(scope)
    if current["disabled"] or current["personal"] is not personal:
        raise RuntimeError("配置范围不符或服务未启用。")
    saved = current["source"] == "saved" and current["has_key"]
    print(label + "：", model_name(current["model"]) if saved else
          {"empty": "未设置", "environment": "由服务环境提供"}.get(current["source"], "不可读取"))
    print("1  新建或更换模型    0  只查看并退出")
    if saved:
        print("2  测试已保存的配置")
    if personal and current["source"] != "empty":
        print("3  移除个人配置，恢复工作区默认设置")
    action = input("操作编号：").strip()
    if action in ("0", ""):
        return
    if action == "3" and personal and current["source"] != "empty":
        if confirm("确认移除自己的模型？没有默认模型时助手将不可用。"):
            call(scope + "/reset", dict(version=current["version"]))
            if call(scope)["source"] != "empty":
                raise RuntimeError("未能核实移除结果，请刷新设置。")
            print("已移除个人配置。")
        return
    if action == "1":
        url = endpoint()
        model = model_name(input("模型 ID：").strip())
        reuse = saved and url == current["url"] and confirm("沿用同一地址下已保存的密钥？")
    elif action == "2" and saved:
        url, model, reuse = current["url"], current["model"], True
    else:
        raise RuntimeError("当前范围没有此操作。")
    if not confirm("测试将调用模型一次，可能消耗额度，不发送工程数据。继续？"):
        return
    key = "" if reuse else secret("API Key（隐藏输入）：").strip()
    if not reuse and not key:
        raise RuntimeError("密钥不能为空。")
    data = dict(url=url, model=model, key=key, reuse_key=reuse, version=current["version"])
    print("正在验证连接和工具调用...", flush=True)
    if call(scope + "/test", data).get("ok") is not True:
        raise RuntimeError("模型测试未通过。")
    print("连接成功，工具调用验证通过。")
    if action == "2":
        return
    if not personal:
        print("使用默认模型的工作区成员将共用此配置和额度。")
    if not confirm(f"确认保存为{label}并启用 {model}？"):
        print("未保存，原模型配置不变。")
        return
    written = call(scope + "/save", data)
    profile = call(scope)
    if (written["version"] != profile["version"] or profile["source"] != "saved"
            or not profile["has_key"] or profile["model"] != model or profile["url"] != url):
        raise RuntimeError("配置回读不一致，请刷新工作台核对，不要重复提交。")
    print(f"{label}已保存并核对：{model}。请刷新工作台，已有个人配置优先。")


def manage(install):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise RuntimeError("请在私密交互终端中运行。")
    api = Workbench(install.port)
    try:
        print("智能助手配置 | 请使用工作台账号登录")
        manager = api.login()
        enabled = install.config["CABLESIM_ASSISTANT"] == "1"
        print("助手服务：" + ("已启用" if enabled else "已关闭"))
        if manager:
            print("1  个人模型    2  工作区默认模型    3  " + ("关闭" if enabled else "启用") + "服务    0  退出")
            action = input("管理编号：").strip()
            if action == "0":
                return
            if action not in ("1", "2", "3"):
                raise RuntimeError("无效的管理编号。")
            if not enabled or action == "3":
                target = "关闭" if enabled else "启用"
                if not confirm(f"{target}全工作区助手？将短暂重启后端，中断临时对话，保留模型设置。"):
                    return
                if api(DEFAULT)["disabled"] is not (not enabled):
                    raise RuntimeError("助手开关与安装记录不一致。")
                install.switch_assistant(not enabled)
                if api(DEFAULT)["disabled"] is not enabled:
                    raise RuntimeError("未能核实开关，请重新检查服务状态。")
                print("助手服务已" + target + "。")
                if action == "3":
                    return
            configure(api, PERSONAL if action == "1" else DEFAULT)
        elif enabled:
            configure(api, PERSONAL)
        else:
            raise RuntimeError("请先由工作区管理员启用助手服务。")
    finally:
        api.close()
