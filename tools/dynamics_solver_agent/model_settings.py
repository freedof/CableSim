"""Account overrides and workspace defaults for the authenticated assistant host."""
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import re
import threading
import time

from dynamics_solver_backend import AccessDenied, accounts, storage
from .model_endpoint import connection, valid_host
from .planner import Planner, PlanError


def validate(model):
    endpoint = model.endpoint
    if not endpoint or endpoint.scheme != "https" or not valid_host(endpoint.hostname):
        raise PlanError("请填写公网 HTTPS Chat Completions 完整地址")
    allowed = os.environ.get("WORKBENCH_MODEL_ENDPOINTS", "").split()
    if allowed and endpoint.geturl() not in allowed:
        raise PlanError("该接口不在服务器允许的 HTTPS 地址列表中")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", model.model):
        raise PlanError("请输入有效的模型 ID")
    if not model.key or not model.key.isascii() or not all(33 <= ord(c) <= 126 for c in model.key):
        raise PlanError("请填写有效的 API Key")
    model.connection_factory = connection


def probe(model):
    """Ask for one harmless tool call, without providing any workspace context."""
    request = dict(model=model.model, stream=False, messages=[
        dict(role="user", content="Call connection_check once with no arguments.")],
        tools=[dict(type="function", function=dict(name="connection_check",
                    description="Check the connection only.", parameters=dict(type="object", properties={})))])
    if (model.endpoint.hostname == "ark.cn-beijing.volces.com"
            and model.endpoint.path == "/api/plan/v3/chat/completions"):
        request["thinking"] = {"type":"disabled"}
    try:
        with model.response(request, live=None, timeout=20) as reply:
            if reply.status != 200:
                raise PlanError({401:"API Key 无效或已过期", 403:"当前密钥没有模型访问权限",
                                 429:"模型额度不足或请求过于频繁"}.get(
                    reply.status, "连接测试失败，请核对接口和模型（HTTP %d）" % reply.status))
            data = reply.read(65537)
            if len(data) > 65536:
                raise PlanError("模型测试响应过长")
            call, = json.loads(data)["choices"][0]["message"]["tool_calls"]
            if (call["type"] != "function" or call["function"]["name"] != "connection_check"
                    or json.loads(call["function"]["arguments"]) != {}):
                raise ValueError()
    except PlanError:
        raise
    except (OSError, http.client.HTTPException):
        raise PlanError("无法连接模型，请检查网络、证书和接口地址") from None
    except (KeyError, IndexError, ValueError, TypeError, RecursionError):
        raise PlanError("已连接，但未收到有效的工具调用，请核对模型能力") from None


class Profile:
    """One encrypted record. Its scope is selected by the server, never by a client ID."""
    def __init__(self, settings, owner, initial=None):
        self.owner = owner
        self.planner = initial
        self.checked = None
        self.probing = threading.Lock()
        self.source = "environment" if initial and initial.endpoint else "empty"
        self.version = "initial"
        name = ("assistant-models/" + storage.checked_id(owner) + ".json"
                if owner else "assistant-model.json")
        self.file = storage.local(settings.root, ".workbench", name)
        if settings.disabled or not self.file.exists():
            return
        try:
            content = self.file.read_bytes()
            self.version = storage.digest(content)
            from cryptography.fernet import InvalidToken
            try:
                raw = json.loads(settings.cipher(False).decrypt(json.loads(content)["value"].encode()))
            except InvalidToken:
                raise ValueError() from None
            if raw["workspace"] != settings.wid or raw["owner"] != owner:
                raise ValueError()
            model = Planner(raw["url"], raw["model"], raw["key"])
            validate(model)
            self.planner, self.source = model, "saved"
        except (OSError, ValueError, KeyError, TypeError, AttributeError, ImportError, PlanError):
            # A damaged profile must not silently charge a different account.
            self.planner, self.source = None, "unavailable"

    def revision(self):
        return storage.digest(self.file.read_bytes()) if self.file.exists() else "initial"

    def public(self, disabled):
        populated = self.source == "saved"
        return dict(version=self.version, source=self.source, disabled=disabled,
                    personal=bool(self.owner), model=self.planner.model if populated else "",
                    url=self.planner.endpoint.geturl() if populated else "",
                    has_key=bool(populated and self.planner.key))

    def candidate(self, data):
        base = self.planner if self.source == "saved" else Planner("", "", "")
        model = base.candidate({k:v for k,v in data.items() if k != "version"})
        validate(model)
        return model


class Settings:
    def __init__(self, root, wid, initial):
        self.root, self.wid = root, wid
        self.lock = threading.RLock()
        self.active = {}
        self.profiles = {}
        self.disabled = (os.environ.get("WORKBENCH_DISABLE_AGENT") == "1" or
                         os.environ.get("WORKBENCH_DISABLE_SKILLS") == "1" or
                         os.environ.get("WORKBENCH_OPENCODE") == "0" or
                         os.environ.get("WORKBENCH_USER_AGENT") == "0")
        self.default = Profile(self, None, initial)

    def cipher(self, create):
        from cryptography.fernet import Fernet
        home = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_STATE_HOME")
        default = (Path(home) if home else Path.home()/".local/state") / "CableDynamics/model-keys"
        directory = Path(os.environ.get("WORKBENCH_MODEL_KEY_DIR") or default)
        if not directory.is_absolute() or directory.resolve().is_relative_to(self.root.resolve()):
            raise OSError("Invalid key directory")
        path = directory / (storage.checked_id(self.wid) + ".key")
        if create and not path.exists():
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
                f.write(Fernet.generate_key())
        if path.is_symlink() or (os.name != "nt" and path.stat().st_mode & 0o077):
            raise OSError("Unsafe key file")
        return Fernet(path.read_bytes())

    def profile(self, actor):
        if actor.actor_id not in self.profiles:
            self.profiles[actor.actor_id] = Profile(self, actor.actor_id)
        return self.profiles[actor.actor_id]

    def effective(self, actor):
        personal = self.profile(actor)
        profile = self.default if personal.source == "empty" else personal
        if not self.disabled and (personal.revision() != personal.version or
                                  (profile is self.default and profile.revision() != profile.version)):
            raise storage.Conflict("模型设置已被其他服务修改，请重新加载服务")
        return profile

    @staticmethod
    def host(server, profile):
        if profile.source == "saved" and not server.opencode:
            try:
                from dynamics_solver_assistant.web_host import Conversations
            except ImportError:
                raise PlanError("请先在服务器安装智能助手运行环境和依赖") from None
            server.opencode = Conversations(server.model_settings.root, server.solver_exe,
                                            None, managed_settings=True)
        if profile.source == "saved" or (profile.source == "environment" and
                                         getattr(server.opencode, "planner", None)):
            return server.opencode
        return None

    @contextmanager
    def using(self, server, actor, expected):
        with self.lock:
            profile = self.effective(actor)
            if expected and profile.version != expected:
                raise storage.Conflict("模型配置已变更，请刷新页面后重新提问")
            host = self.host(server, profile)
            key = (actor.actor_id, profile.owner)
            self.active[key] = self.active.get(key, 0) + 1
        try:
            yield host, profile
        finally:
            with self.lock:
                self.active[key] -= 1
                if not self.active[key]:
                    del self.active[key]

    def handle(self, server, actor, personal, action, data):
        user = actor.me()
        if not personal and not user["is_manager"]:
            raise AccessDenied("仅工作区管理员可以管理默认模型")
        with self.lock:
            profile = self.profile(actor) if personal else self.default
            if action == "read":
                return profile.public(self.disabled)
            if self.disabled:
                raise AccessDenied("服务器已停用助手")
            if not isinstance(data, dict) or data.get("version") != profile.version:
                raise storage.Conflict("模型配置已变更，请重新打开设置")
            if action == "reset":
                if not personal or set(data) != {"version"} or profile.source == "empty":
                    raise PlanError("只能移除自己的个人配置")
                return self._save(server, actor, profile, None)
            model = profile.candidate(data)
            proof = (actor.session_key, profile.version, model.endpoint.geturl(), model.model,
                     storage.digest(model.key.encode()))
            if action == "save":
                if not profile.checked or profile.checked[0] != proof or time.monotonic() > profile.checked[1]:
                    raise storage.Conflict("请先对当前配置重新测试连接")
                return self._save(server, actor, profile, model)
            if action != "test" or not profile.probing.acquire(False):
                raise storage.Conflict("正在测试连接，请稍后重试")
            profile.checked = None
        try:
            probe(model)
            with self.lock, actor.session(write=True) as (cur, user):
                if not personal and not user["is_manager"]:
                    raise AccessDenied("仅管理员可修改默认模型")
                if proof[1] != profile.version:
                    raise storage.Conflict("模型配置已变更，请重新打开设置")
                accounts.audit(cur, user, "assistant.test", "personal" if personal else "workspace")
                profile.checked = (proof, time.monotonic()+300)
            return {"ok":True}
        finally:
            profile.probing.release()

    def _save(self, server, actor, profile, model):
        owner = profile.owner
        affected = any(uid == owner if owner else scope is None for uid, scope in self.active)
        if affected:
            raise storage.Conflict("有进行中的助手操作，请稍后再保存")
        if server.opencode:
            server.opencode.check_change(owner)
        if model:
            try:
                from dynamics_solver_assistant.web_host import Conversations
                from dynamics_solver_assistant.local import EXE
                if not EXE.is_absolute() or not EXE.is_file() or not os.access(EXE, os.X_OK):
                    raise ImportError()
            except ImportError:
                raise PlanError("请先在服务器安装智能助手运行环境和依赖") from None
        try:
            with storage.writer(self.root):
                if profile.revision() != profile.version:
                    raise storage.Conflict("模型设置已被其他服务修改，请重新加载服务")
                if model:
                    record = dict(workspace=self.wid, owner=owner, url=model.endpoint.geturl(),
                                  model=model.model, key=model.key)
                    encrypted = self.cipher(True).encrypt(json.dumps(record).encode()).decode()
                with actor.session(write=True) as (cur, user):
                    if not owner and not user["is_manager"]:
                        raise AccessDenied("仅管理员可修改默认模型")
                    accounts.audit(cur, user, "assistant.configure" if model else "assistant.reset",
                                   "personal" if owner else "workspace")
                if model:
                    storage.write(profile.file, {"value":encrypted})
                else:
                    profile.file.unlink()
                profile.version = profile.revision()
        except (ImportError, OSError):
            raise PlanError("配置保存失败，请检查服务端的加密依赖和存储权限") from None
        profile.planner, profile.source, profile.checked = model, "saved" if model else "empty", None
        if server.opencode:
            server.opencode.retire(owner)
        if model:
            if not server.opencode:
                server.opencode = Conversations(self.root, server.solver_exe, None, managed_settings=True)
            if not owner:
                server.opencode.planner = model
                server.assistant_default = "opencode"
        return profile.public(False)
