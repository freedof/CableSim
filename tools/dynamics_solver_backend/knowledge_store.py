"""Host-managed public knowledge. A release file is never a user's project asset."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re

from . import storage
from .mysql_identity import transaction, workspace_id


DDL = """CREATE TABLE IF NOT EXISTS wb_agent_knowledge (
    workspace_id CHAR(32) PRIMARY KEY, publication JSON NOT NULL,
    FOREIGN KEY(workspace_id) REFERENCES wb_workspaces(workspace_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin"""


def _initial():
    return dict(schema=1, active=None, versions={}, retired=[], revoked=[], audit=[])


def _validate(state):
    if (not isinstance(state, dict) or state.keys() != _initial().keys() or state["schema"] != 1
            or not isinstance(state["versions"], dict)
            or not all(isinstance(state[k], list) for k in ("retired", "revoked", "audit"))
            or (state["active"] is not None and state["active"] not in state["versions"])):
        raise ValueError("知识发布记录缺失或格式错误")
    return state


def provision(wid):
    with transaction() as cur:
        cur.execute(DDL)
        cur.execute("INSERT INTO wb_agent_knowledge (workspace_id,publication) VALUES (%s,%s) "
                    "ON DUPLICATE KEY UPDATE workspace_id=workspace_id", (wid, json.dumps(_initial())))


class KnowledgeStore:
    def __init__(self):
        base = Path(os.environ.get("WORKBENCH_KNOWLEDGE_ROOT", ""))
        viewer = Path(__file__).resolve().parents[1] / "dynamics_solver_web_viewer"
        workspace = Path(os.environ.get("WORKBENCH_WORKSPACE") or viewer / "workspace").resolve()
        if not base.is_absolute() or any(p == base.resolve() or p in base.resolve().parents
                                        for p in (viewer, workspace)):
            raise ValueError("请指定独立的 WORKBENCH_KNOWLEDGE_ROOT 绝对路径")
        marker = workspace / ".workbench/mysql.json"
        mode = os.environ.get("WORKBENCH_DB", "").strip().lower()
        if mode == "mysql":
            self.wid = workspace_id(marker)
        elif mode in ("", "sqlite") and not marker.exists():
            self.wid = None
        else:
            raise ValueError("知识发布与工作区的数据库不匹配")
        self.root = storage.local(base.resolve(), self.wid or "local")
        self.state_file = storage.local(self.root, "publication.json")

    def initialize(self):
        if self.wid:
            raise ValueError("MySQL 模式请用 mysql_admin init-knowledge")
        with storage.writer(self.root):
            if self.state_file.exists() or (self.root / "versions").exists():
                raise storage.Conflict("发布目录已存在，不重置审核和撤销记录")
            storage.write(self.state_file, _initial())

    def file(self, generation):
        if not re.fullmatch("[a-f0-9]{64}", generation):
            raise ValueError("无效的知识版本")
        return storage.local(self.root, "versions", generation + ".json")

    @contextmanager
    def state(self, *, write=False):
        if self.wid:
            with transaction() as cur:
                cur.execute("SELECT publication FROM wb_agent_knowledge WHERE workspace_id=%s" +
                            (" FOR UPDATE" if write else ""), (self.wid,))
                row = cur.fetchone()
                if not row:
                    raise ValueError("此工作区尚未配置知识发布")
                state = _validate(json.loads(row["publication"]))
                yield state
                if write:
                    cur.execute("UPDATE wb_agent_knowledge SET publication=%s WHERE workspace_id=%s",
                                (json.dumps(_validate(state), ensure_ascii=False), self.wid))
        elif write:
            with storage.writer(self.root):
                state = _validate(storage.read(self.state_file))
                yield state
                storage.write(self.state_file, _validate(state))
        else:
            yield _validate(storage.read(self.state_file))
