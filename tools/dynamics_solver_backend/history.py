"""F22-1c offline rehearsal: an immutable legacy backup and a new MySQL workspace."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time

from . import storage
from .identity import AccessDenied
from .mysql_admin import initialize
from .mysql_identity import MySQLIdentity
from .preflight import _sha256, inspect_workspace
from .storage import Conflict, checked_id, digest, local, read, uid, write


def _separate(source, target):
    if source == target or source in target.parents or target in source.parents:
        raise ValueError("源目录、备份和恢复目录必须相互独立")


def _scan(root):
    info = inspect_workspace(root)
    if info["issues"]:
        raise ValueError("预检未通过：" + "；".join(info["issues"][:10]))
    if not info["files"]:
        raise ValueError("不接受空工作区")
    return info


def _copy(source, target, inventory):
    target.mkdir()
    for name, checksum in inventory["files"].items():
        src, dst = local(source, name), local(target, name)
        if src != source / name or not src.is_file():
            raise ValueError("不接受链接或异常路径")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        if _sha256(dst) != checksum:
            raise Conflict("复制期间文件改变：" + name)
    if _scan(target) != inventory:
        raise Conflict("副本与原清单不符")


def _sqlite_review(path):
    # Read a detached copy only. Never infer a server identity from a name or a local ID.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as con:
        con.row_factory = sqlite3.Row
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("SQLite 备份不完整")
        return {table: [dict(r) for r in con.execute("SELECT * FROM " + table + " ORDER BY rowid")]
                for table in ("workspace", "users", "project_members", "legacy_cases")}


def _identity_hash(root):
    folder = local(root, ".workbench")
    if folder.exists() and (folder != root / ".workbench" or any(
            f.name not in ("workbench.sqlite3", ".writer.lock") for f in folder.iterdir())):
        raise ValueError("仅支持已停写的旧工作区；已登记 MySQL 或未合并的 SQLite 日志须另行核对")
    db = folder / "workbench.sqlite3"
    if db.is_symlink():
        raise ValueError("不能备份链接的管理库")
    return _sha256(db) if db.is_file() else None


def _fingerprint(info):
    return digest(json.dumps(info, sort_keys=True, allow_nan=False).encode())


def verify_backup(archive):
    archive = Path(archive).resolve(strict=True)
    meta = read(archive / "inventory.json")
    if meta.get("format") != 1 or _fingerprint(meta["source"]) != meta["source_hash"]:
        raise ValueError("备份清单格式或摘要错误")
    if (archive / "files").resolve() != archive / "files" or _scan(archive / "files") != meta["source"]["inventory"]:
        raise Conflict("备份文件已改变")
    if meta["source"]["sqlite"]:
        db = local(archive, "identity.sqlite3")
        if _sha256(db) != meta["source"]["sqlite"] or _sqlite_review(db) != meta["source"]["review"]:
            raise Conflict("身份对照与备份不一致")
    return meta


def backup(source, archive):
    source, archive = Path(source).resolve(strict=True), Path(archive).resolve()
    _separate(source, archive)
    if archive.exists():
        raise FileExistsError("请指定新的备份目录，不能覆盖已有文件")
    info, sql = _scan(source), _identity_hash(source)
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=archive.parent, prefix="wb-backup-") as temp:
        stage = Path(temp) / "backup"
        stage.mkdir()
        (stage / ".writer.lock").touch()
        _copy(source, stage / "files", info)
        review = None
        if sql:
            db = stage / "identity.sqlite3"
            shutil.copy2(source / ".workbench/workbench.sqlite3", db)
            review = _sqlite_review(db)
        if _scan(source) != info or _identity_hash(source) != sql:
            raise Conflict("源工作区在备份期间已改变")
        payload = dict(inventory=info, sqlite=sql, review=review)
        write(stage / "inventory.json", dict(format=1, batch_id=uid(), source=payload,
                                            source_hash=_fingerprint(payload), backed_up_at=time.time()))
        result = verify_backup(stage)
        stage.rename(archive)
    return result


def _index(root, info):
    # Index each original byte stream once. No made-up revision or run for direct output.
    files = info["files"]
    cases, runs = {}, {}
    for key in files:
        parts = key.split("/")
        if len(parts) == 2 and parts[1] == "case.meta.json":
            cases[parts[0]] = checked_id(read(root / key)["project_id"])
        if len(parts) == 4 and parts[1] == "runs" and parts[3] == "run.json":
            runs[parts[0], parts[2]] = read(root / key)
    for key, sha in files.items():
        parts = key.split("/")
        cid = parts[0]
        project = cases.get(cid)
        kind, original, relative = "metadata", "inventory", None
        rev = run = status = build = input_hash = None
        if project and parts[1:] == ["case.meta.json"]:
            kind, rev = "case_head", read(root / key).get("revision_id")
        elif project and len(parts) >= 4 and parts[1] == "revisions":
            rev = checked_id(parts[2])
            kind, original, relative = "revision", "versioned", "/".join(parts[3:])
            if f"{cid}/revisions/{rev}/manifest.json" not in files:
                raise ValueError("缺失版本清单：" + key)
        elif len(parts) >= 4 and parts[1] == "runs":
            run = checked_id(parts[2])
            relative = "/".join(parts[3:])
        elif not project and parts[1:] == ["run.log"] and f"{cid}/input/case.json" in files:
            kind, original, relative = "legacy", "direct_log", "run.log"
        elif not project and parts[1:] == ["latest_run.json"]:
            kind, original, relative = "legacy", "run_pointer", "latest_run.json"
        elif not project and len(parts) >= 3 and parts[1] in ("input", "output"):
            if len(parts) == 3 and parts[1] == "input" and parts[2].endswith(".json") and (
                    cid, parts[2][:-5]) in runs:
                run, relative = parts[2][:-5], "input/case.json"
            else:
                relative = "/".join(parts[1:])
                kind, original = "legacy", "direct_output" if parts[1] == "output" else "legacy_input"
        if run:
            item = runs.get((cid, run))
            if not item:
                raise ValueError("缺失运行记录：" + key)
            rev, kind = item.get("revision_id"), "run"
            status = item.get("status") or ("completed" if item.get("ok") else "failed")
            build = item.get("solver_build")
            snapshot = f"{cid}/runs/{run}/input/case.json" if project else f"{cid}/input/{run}.json"
            input_hash = files.get(snapshot)
            original = "versioned" if project else "run_snapshot" if input_hash else "missing_snapshot"
            if relative not in ("run.json", "run.log") and not relative.startswith("input/") and (
                    status != "completed" or relative not in {"output/" + f for f in item.get("files", [])}):
                kind, relative = "metadata", None  # Failed/partial outputs aren't published.
        yield (uid(), key, (root / key).stat().st_size, sha, project,
               checked_id(cid) if relative or project else None, rev, run, kind, relative, original, status, build, input_hash)


def _register(root, meta):
    rows = list(_index(root, meta["source"]["inventory"]))
    initialize(root)
    marker = root / ".workbench/mysql.json"
    identity = MySQLIdentity.maintenance(marker)
    wid = identity.workspace_id
    with identity.session(write=True) as (cur, user):
        if not user["is_manager"]:
            raise AccessDenied("仅允许迁移管理员登记历史")
        cur.execute("INSERT INTO wb_history_imports VALUES (%s,%s,%s,%s,%s)",
                    (wid, meta["batch_id"], meta["source_hash"], len(rows), time.time()))
        cur.executemany("""INSERT INTO wb_history_files
            (workspace_id,file_id,storage_key,size_bytes,sha256,project_id,case_id,revision_id,run_id,kind,
             relative_name,origin,run_status,solver_build,input_hash)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        [(wid, *row) for row in rows])
    write(marker, dict(read(marker), history_batch=meta["batch_id"]))


def _verify_restore(root, meta):
    inventory = meta["source"]["inventory"]
    marker = local(root, ".workbench", "mysql.json")
    identity = MySQLIdentity.maintenance(marker)
    if identity.history_batch != meta["batch_id"] or _scan(root) != inventory:
        raise Conflict("目标不是本批次的原样副本，拒绝覆盖")
    with identity.session() as (cur, user):
        cur.execute("""SELECT batch_id,source_hash,file_count FROM wb_history_imports
                       WHERE workspace_id=%s""", (identity.workspace_id,))
        expected = dict(batch_id=meta["batch_id"], source_hash=meta["source_hash"],
                        file_count=len(inventory["files"]))
        if cur.fetchone() != expected:
            raise Conflict("数据库恢复批次不匹配")
        cur.execute("SELECT storage_key,sha256 FROM wb_history_files WHERE workspace_id=%s",
                    (identity.workspace_id,))
        if {row["storage_key"]: row["sha256"] for row in cur} != inventory["files"]:
            raise Conflict("数据库清单与备份不符")
    return dict(expected, workspace_id=identity.workspace_id, counts=inventory["counts"])


def restore(archive, target):
    """Only publish a fully checked replica. A replay never overlays a changed workspace."""
    if os.environ.get("WORKBENCH_DB") != "mysql" or os.environ.get("WORKBENCH_USER_ID"):
        raise ValueError("请使用独立 MySQL 库及初始管理身份")
    archive, target = Path(archive).resolve(strict=True), Path(target).resolve()
    _separate(archive, target)
    meta = verify_backup(archive)
    target.parent.mkdir(parents=True, exist_ok=True)
    with storage.file_lock(archive):
        if target.exists():
            return _verify_restore(target, meta)
        with tempfile.TemporaryDirectory(dir=target.parent, prefix="wb-restore-") as temp:
            stage = Path(temp) / "restored"
            _copy(archive / "files", stage, meta["source"]["inventory"])
            _register(stage, meta)
            result = _verify_restore(stage, meta)
            stage.rename(target)
            return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("backup", "verify", "restore"):
        sub = actions.add_parser(action)
        if action == "backup":
            sub.add_argument("source", type=Path)
        sub.add_argument("archive", type=Path)
        if action == "restore":
            sub.add_argument("target", type=Path)
    args = parser.parse_args()
    if args.action == "restore":
        output = restore(args.archive, args.target)
    else:
        meta = backup(args.source, args.archive) if args.action == "backup" else verify_backup(args.archive)
        info = meta["source"]["inventory"]
        output = dict(batch_id=meta["batch_id"], source_hash=meta["source_hash"], counts=info["counts"],
                      file_count=len(info["files"]), sqlite_review_required=bool(meta["source"]["sqlite"]))
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
