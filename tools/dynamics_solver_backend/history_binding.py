"""Offline ownership import for a verified history replica. No HTTP/Agent entry point."""
from contextlib import closing
import argparse
import json
from pathlib import Path
import sqlite3
import time

from . import accounts, history, skill_store, storage
from .mysql_identity import MySQLIdentity
from .storage import Conflict


def require(condition, message):
    if not condition:
        raise Conflict(message)


def skill_versions(archive, meta):
    """Read only the detached SQLite file covered by the approved source digest."""
    if not meta["source"]["sqlite"]:
        return []
    path = archive / "identity.sqlite3"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        require(not db.execute("PRAGMA foreign_key_check").fetchone(), "旧身份库存在失效引用")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wb_personal_skills'").fetchone():
            return []
        review = meta["source"]["review"]
        wid, = [r["workspace_id"] for r in review["workspace"]]
        users = {r["user_id"] for r in review["users"] if r["status"] == "active"}
        versions, heads = [], {}
        for row in db.execute("SELECT * FROM wb_personal_skills ORDER BY user_id,skill_id,version"):
            uid, sid = row["user_id"], row["skill_id"]
            require(row["workspace_id"] == wid and uid in users, "旧技能归属不明")
            require(skill_store.personal(sid) and row["archived"] in (0, 1), "旧技能标记无效")
            record = skill_store._row(row, (wid, uid))
            n, closed = heads.get((uid, sid), (0, False))
            require(not closed and record["version"] == n + 1, "旧技能版本链不连续")
            heads[uid, sid] = (n + 1, record["archived"])
            versions.append(dict(record, source_user=uid, source_workspace=wid))
        return versions


def inspect(archive, extra=()):
    """Build an exact scope. Additional archives contribute skills, never projects or receipts."""
    archive = Path(archive).resolve(strict=True)
    meta = history.verify_backup(archive)
    files = meta["source"]["inventory"]["files"]
    projects, heads, legacy = {}, {}, []
    for key in files:
        parts = key.split("/")
        if len(parts) == 2 and parts[0] == "projects" and key.endswith(".json"):
            row = storage.read(archive / "files" / key)
            pid = row["project_id"]
            require(pid != "legacy", "工程编号与历史入口冲突")
            projects[pid] = row["name"]
        if parts[1:] == ["case.meta.json"]:
            row = storage.read(archive / "files" / key)
            if row.get("revision_id"):
                heads[parts[0]] = [row["project_id"], row["revision_id"]]
        if parts[1:] == ["input", "case.json"] and parts[0]+"/case.meta.json" not in files:
            legacy.append(storage.checked_id(parts[0]))
    review = meta["source"]["review"]
    if review:
        original = {r["user_id"] for r in review["users"] if r["status"] == "active"}
        require(not review["legacy_cases"] and all(
            m["role"] == "owner" and m["project_id"] in projects and m["user_id"] in original
            for m in review["project_members"]), "原成员或已认领工况需要单独映射")
    counts = meta["source"]["inventory"]["counts"]
    require(not counts["batches"] and not counts["pending_receipts"], "批次或未完成操作需单独核对")
    versions = skill_versions(archive, meta)
    sources = {}
    for location in extra:
        path = Path(location).resolve(strict=True)
        item = history.verify_backup(path)
        require(item["batch_id"] not in sources and item["batch_id"] != meta["batch_id"], "技能来源重复")
        sources[item["batch_id"]] = item["source_hash"]
        versions.extend(skill_versions(path, item))
    skills = {}
    for row in versions:
        entry = skills.setdefault(row["id"], dict(workspace=row["source_workspace"],
                                                    user=row["source_user"], digests=[]))
        require((entry["workspace"], entry["user"], len(entry["digests"])+1) ==
                (row["source_workspace"], row["source_user"], row["version"]), "个人技能编号冲突")
        entry["digests"].append(row["digest"])
    scope = dict(batch=meta["batch_id"], source=meta["source_hash"], projects=projects, heads=heads,
                 legacy=sorted(legacy), skill_sources=sources, skills=skills)
    return meta, scope, versions


def _check_definition(actor, row):
    # The original operation must still be a registered, read-only skill. Never run imported code.
    from dynamics_solver_agent import personal_skills
    definition = row["definition"]
    draft = {k: definition[k] for k in ("title", "description", "operation", "defaults")}
    if "origin" in definition:
        draft["copy_from"] = definition["origin"]
    expected = personal_skills._prepare(actor, draft)["definition"]
    require(expected == definition, "历史技能定义与已登记的只读操作不符")


def _rows(cur, table, columns, wid):
    cur.execute("SELECT " + ",".join(columns) + " FROM " + table + " WHERE workspace_id=%s", (wid,))
    return sorted(tuple(r[c] for c in columns) for r in cur.fetchall())


def _bind(cur, user, plan, versions):
    scope, wid = plan["scope"], plan["workspace"]
    uid = plan["user_id"]
    cur.execute("""SELECT a.user_id FROM wb_accounts a JOIN wb_users u USING(workspace_id,user_id)
                   WHERE a.workspace_id=%s AND a.login=%s AND u.status='active' FOR UPDATE""",
                (wid, plan["login"]))
    require(cur.fetchone() == dict(user_id=uid) and uid != user["user_id"], "需要指定已启用的普通登录账号")
    cur.execute("""SELECT reason FROM wb_security_log WHERE workspace_id=%s AND action='history.bind'
                   AND target=%s FOR UPDATE""", (wid, scope["batch"]))
    receipt = list(cur.fetchall())
    fingerprint = history._fingerprint(plan)
    require(not receipt or receipt == [dict(reason=fingerprint)], "该批次已按另一份授权清单绑定")
    projects = dict(scope["projects"])
    if scope["legacy"]:
        projects["legacy"] = "历史工况（只读）"
    memberships = [(pid, uid, "viewer" if pid == "legacy" else "owner") for pid in projects]
    heads = [(cid, *row) for cid, row in scope["heads"].items()]
    skills, proof = [], []
    for row in versions:
        sid, n, definition, archived = row["id"], row["version"], row["definition"], row["archived"]
        checksum = skill_store._digest((wid, uid), sid, n, definition, archived)
        skills.append((uid, sid, n, checksum, json.dumps(definition, ensure_ascii=False, allow_nan=False),
                       int(archived), row["created_at"]))
        proof.append(dict(id=sid, version=n, archived=archived, prior=row["digest"], current=checksum))
    expected = [
        ("wb_projects", ("project_id", "name"), list(projects.items())),
        ("wb_project_members", ("project_id", "user_id", "role"), memberships),
        ("wb_case_heads", ("case_id", "project_id", "revision_id"), heads),
        ("wb_personal_skills", ("user_id","skill_id","version","digest","definition","archived","created_at"), skills)
    ]
    if not receipt:
        for table, fields, _ in expected:
            require(not _rows(cur, table, fields, wid), "目标已有独立记录，不能覆盖")
        now = time.time()
        for pid, name in projects.items():
            cur.execute("INSERT INTO wb_projects(workspace_id,project_id,name,registered_at) VALUES (%s,%s,%s,%s)",
                        (wid, pid, name, now))
        for pid, target, role in memberships:
            cur.execute("""INSERT INTO wb_project_members(workspace_id,project_id,user_id,role,revision,granted_at)
                           VALUES (%s,%s,%s,%s,1,%s)""", (wid, pid, target, role, now))
        for info in heads:
            cur.execute("INSERT INTO wb_case_heads(workspace_id,case_id,project_id,revision_id) VALUES (%s,%s,%s,%s)",
                        (wid, *info))
        for item in skills:
            cur.execute("""INSERT INTO wb_personal_skills
                           (workspace_id,user_id,skill_id,version,digest,definition,archived,created_at)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", (wid, *item))
        accounts.audit(cur, user, "history.bind", scope["batch"], reason=fingerprint)
    for table, fields, rows in expected:
        require(_rows(cur, table, fields, wid) == sorted(rows), "复核未通过：" + table)
    return dict(binding=fingerprint, replay=bool(receipt), skills=proof)


def bind(archive, target, plan, *, extra=()):
    """One explicitly approved recipient for a complete batch. No implicit assignments."""
    root = Path(target).resolve(strict=True)
    meta, scope, versions = inspect(archive, extra)
    require(set(plan) == {"scope","workspace","user_id","login","confirmed_by"} and
            plan["scope"] == scope and isinstance(plan["confirmed_by"], str) and plan["confirmed_by"].strip(),
            "必须明确确认完整来源和对应的账号，不能按名称自动推断")
    require(accounts.ready_workspace(root) == plan["workspace"], "不是清单指定的目标工作区")
    with storage.writer(root):
        restored = history._verify_restore(root, meta)
        require(restored["workspace_id"] == plan["workspace"], "不是原批次目标")
        actor = MySQLIdentity.maintenance(root / ".workbench/mysql.json")
        for row in versions:
            _check_definition(actor, row)
        with actor.session(write=True) as (cur, user):
            require(user["is_manager"] and user["workspace_id"] == plan["workspace"], "维护身份不匹配")
            cur.execute("SELECT 1 FROM wb_tasks WHERE workspace_id=%s LIMIT 1", (plan["workspace"],))
            require(not cur.fetchone(), "目标已有计算任务，停止绑定")
            result = _bind(cur, user, plan, versions)
    return dict(result, **restored)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--skills-only", action="append", default=[], type=Path)
    parser.add_argument("--approval", type=Path, help="Absent: print scope only. Supplied: apply confirmed batch.")
    args = parser.parse_args()
    if args.approval:
        output = bind(args.archive, args.target, storage.read(args.approval), extra=args.skills_only)
    else:
        output = dict(scope=inspect(args.archive, args.skills_only)[1],
                      workspace=accounts.ready_workspace(args.target))
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
