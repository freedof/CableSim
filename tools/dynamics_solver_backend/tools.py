"""explicit workbench operations. No page state, HTTP or agent dependency."""
import base64
from dataclasses import dataclass
from inspect import Parameter, signature
import subprocess
from typing import Callable

from .service import WorkbenchService
from .identity import AccessDenied
from .storage import Conflict


def put_asset(service, case_id, data):
    if not isinstance(data, str):
        raise ValueError("附件需要 Base64 字符串")
    return {"id": service.put_asset(case_id, base64.b64decode(data, validate=True))}


def submit_run(service, case_id, revision_id, request_id):
    started, run = service.submit_run(case_id, revision_id, request_id)
    return {"started": started, "run": run}


def get_run_input(service, case_id, run_id):
    record = service.get_run(case_id, run_id)
    if not record["config"]:
        raise ValueError("缺少该次运行的输入快照")
    return {key: record.get(key) for key in ("case_id", "run_id", "revision_id", "input_hash", "config")}


@dataclass(frozen=True)
class Tool:
    handler: Callable
    target: str
    granularity: str
    permission: str = "read"

    def describe(self):
        # The signatures of these explicitly registered functions are the input contract.
        params = list(signature(self.handler).parameters.values())[1:]
        return dict(name=self.handler.__name__, target=self.target, granularity=self.granularity,
                    permission=self.permission, requires_page=False,
                    required=[p.name for p in params if p.default is Parameter.empty],
                    optional=[p.name for p in params if p.default is not Parameter.empty])


# Do not turn a client-provided string into getattr(service, name). In particular,
# the binary/file APIs, service internals and provider settings are not tools.
_REGISTRY = {t.handler.__name__: t for t in (
    Tool(WorkbenchService.get_me, "workspace", "identity"),
    Tool(WorkbenchService.project_access, "project", "access"),
    Tool(WorkbenchService.list_projects, "workspace", "projects"),
    Tool(WorkbenchService.create_project, "workspace", "project", "write"),
    Tool(WorkbenchService.list_cases, "project", "cases"),
    Tool(WorkbenchService.create_case, "project", "case", "write"),
    Tool(WorkbenchService.get_case, "case", "metadata"),
    Tool(WorkbenchService.rename_case, "case", "metadata", "write"),
    Tool(WorkbenchService.list_templates, "input", "templates"),
    Tool(WorkbenchService.describe_input, "input", "fields"),
    Tool(WorkbenchService.preview_input, "input", "candidate"),
    Tool(put_asset, "case", "asset", "write"),
    Tool(WorkbenchService.save_revision, "case", "revision", "write"),
    Tool(WorkbenchService.list_revisions, "case", "revisions"),
    Tool(WorkbenchService.get_revision, "revision", "snapshot"),
    Tool(WorkbenchService.get_operation, "request", "receipt"),
    Tool(submit_run, "revision", "run", "run"),
    Tool(WorkbenchService.list_runs, "case", "runs"),
    Tool(WorkbenchService.find_run, "request", "run"),
    Tool(WorkbenchService.get_run, "run", "record"),
    Tool(WorkbenchService.get_run_status, "run", "status"),
    Tool(WorkbenchService.cancel_run, "run", "status", "cancel"),
    Tool(get_run_input, "run", "snapshot"),
    Tool(WorkbenchService.output_catalog, "run", "columns"),
    Tool(WorkbenchService.read_frames, "run", "frames"),
    Tool(WorkbenchService.read_series, "run", "samples"),
    Tool(WorkbenchService.metrics, "run", "window"),
    Tool(WorkbenchService.preview_comparison, "runs", "extrema"),
)}


# Describes v1 equivalents. These are not executable aliases: page commands
# may require draft state, review, a loaded result or a specific viewport.
_PAGE_COMMANDS = {
    "list_projects": ("list_projects",),
    "list_cases": ("list_cases",),
    "new_case": ("describe_input",),
    "open_case": ("get_case", "get_revision"),
    "get_current_case": ("describe_input",),
    "list_parameters": ("describe_input",),
    "validate_case": ("describe_input",),
    "update_parameters": ("preview_input",),
    "save_case": ("create_project", "create_case", "put_asset", "save_revision"),
    "run_solver": ("submit_run", "get_run_status", "get_run"),
    "get_run_status": ("get_run_status",),
    "cancel_run": ("cancel_run",),
    "list_runs": ("list_runs",),
    "load_result": ("get_run",),
    "get_run_input": ("get_run_input",),
    "get_result": ("read_frames",),
    "get_tension_history": ("read_series", "metrics"),
    **{key: () for key in ("undo", "redo", "show_model", "set_view", "set_playback",
                            "set_playback_time", "set_cloud", "select_result", "export_result")},
}


class ToolError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class WorkbenchTools:
    """The host grants capabilities, never the command or its model-generated arguments."""

    def __init__(self, service, *, permissions=("read",)):
        self.service = service
        self.permissions = frozenset(permissions)
        if self.permissions - {"read", "write", "run", "cancel"}:
            raise ValueError("未知操作权限")

    def catalog(self):
        return dict(version=1, tools=[dict(spec.describe(), enabled=spec.permission in self.permissions)
                                     for spec in _REGISTRY.values()],
                    page_commands=[dict(name=name, operations=list(ops), requires_page=True)
                                   for name, ops in _PAGE_COMMANDS.items()])

    def call(self, name, /, **arguments):
        """Native return values and exceptions for the existing dedicated routes."""
        if not isinstance(name, str) or name not in _REGISTRY:
            if isinstance(name, str) and name in _PAGE_COMMANDS:
                raise ToolError("page_required", "这是页面指令，请使用明确的后台操作或回到工作台")
            raise ToolError("unknown_tool", "未知业务操作")
        spec = _REGISTRY[name]
        if spec.permission not in self.permissions:
            raise ToolError("permission_denied", "当前入口没有此操作权限")
        try:
            signature(spec.handler).bind(self.service, **arguments)
        except TypeError as exc:
            raise ToolError("invalid_arguments", f"操作参数不符：{exc}") from None
        return spec.handler(self.service, **arguments)

    def execute(self, command):
        """Structured receipt for one explicit operation, never a plan or a retry."""
        name = command.get("tool") if isinstance(command, dict) else None
        try:
            if not isinstance(name, str) or command.keys() - {"tool", "arguments"}:
                raise ToolError("invalid_arguments", "指令仅接受 tool 和 arguments")
            args = command.get("arguments", {})
            if not isinstance(args, dict) or not all(isinstance(k, str) for k in args):
                raise ToolError("invalid_arguments", "arguments 需要 JSON 对象")
            data = self.call(name, **args)
            return dict(ok=True, tool=name, data=data)
        except ToolError as exc:
            code, message = exc.code, str(exc)
        except AccessDenied as exc:
            code, message = "permission_denied", str(exc)
        except Conflict as exc:
            code, message = "conflict", str(exc)
        except (FileNotFoundError, KeyError):
            code, message = "not_found", "找不到指定记录或文件"
        except (ValueError, TypeError, AttributeError, OverflowError) as exc:
            code, message = "invalid_arguments", str(exc)
        except (OSError, subprocess.TimeoutExpired):
            code, message = "operation_failed", "本机操作未完成，请核对运行状态和文件"
        return dict(ok=False, tool=name if isinstance(name, str) else None,
                    error=dict(code=code, message=message))
