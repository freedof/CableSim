"""MySQL publication index. Only committed manifests are queryable; no file bytes in SQL."""
import json
import time

from .identity import AccessDenied
from .storage import Conflict, digest, uid


HISTORY_TABLES = {
    "wb_history_imports": """
        workspace_id CHAR(32) PRIMARY KEY, batch_id CHAR(32) NOT NULL,
        source_hash CHAR(64) NOT NULL, file_count BIGINT NOT NULL, imported_at DOUBLE NOT NULL,
        FOREIGN KEY(workspace_id) REFERENCES wb_workspaces(workspace_id)""",
    "wb_history_files": """
        workspace_id CHAR(32) NOT NULL, file_id CHAR(32) NOT NULL,
        storage_key VARCHAR(600) NOT NULL, size_bytes BIGINT UNSIGNED NOT NULL, sha256 CHAR(64) NOT NULL,
        project_id VARCHAR(80), case_id VARCHAR(80), revision_id VARCHAR(80), run_id VARCHAR(80),
        kind VARCHAR(24) NOT NULL, relative_name VARCHAR(255), origin VARCHAR(32) NOT NULL,
        run_status VARCHAR(24), solver_build VARCHAR(128), input_hash CHAR(64),
        PRIMARY KEY(workspace_id,file_id), UNIQUE(workspace_id,storage_key),
        INDEX(workspace_id,case_id,kind,run_id), INDEX(workspace_id,revision_id),
        FOREIGN KEY(workspace_id) REFERENCES wb_history_imports(workspace_id)""",
}

TABLES = {
    "wb_case_heads": """
        workspace_id CHAR(32) NOT NULL, case_id VARCHAR(80) NOT NULL,
        project_id VARCHAR(80) NOT NULL, revision_id CHAR(32) NOT NULL,
        PRIMARY KEY(workspace_id,case_id),
        FOREIGN KEY(workspace_id,project_id) REFERENCES wb_projects(workspace_id,project_id)""",
    "wb_manifests": """
        workspace_id CHAR(32) NOT NULL, manifest_id CHAR(32) NOT NULL,
        project_id VARCHAR(80) NOT NULL, case_id VARCHAR(80) NOT NULL,
        kind ENUM('revision','run','report') NOT NULL, revision_id VARCHAR(80) NOT NULL,
        run_id VARCHAR(80), base_revision VARCHAR(80), publisher CHAR(32) NOT NULL,
        inventory_hash CHAR(64) NOT NULL, published_at DOUBLE NOT NULL,
        PRIMARY KEY(workspace_id,manifest_id), INDEX(workspace_id,case_id,kind,run_id),
        FOREIGN KEY(workspace_id,project_id) REFERENCES wb_projects(workspace_id,project_id),
        FOREIGN KEY(workspace_id,publisher) REFERENCES wb_users(workspace_id,user_id)""",
    "wb_files": """
        workspace_id CHAR(32) NOT NULL, file_id CHAR(32) NOT NULL,
        manifest_id CHAR(32) NOT NULL, relative_name VARCHAR(255) NOT NULL,
        storage_key VARCHAR(600) NOT NULL, size_bytes BIGINT UNSIGNED NOT NULL, sha256 CHAR(64) NOT NULL,
        PRIMARY KEY(workspace_id,file_id), UNIQUE(workspace_id,manifest_id,relative_name),
        FOREIGN KEY(workspace_id,manifest_id) REFERENCES wb_manifests(workspace_id,manifest_id)""",
}


class FileCatalog:
    def __init__(self, identity):
        self.identity = identity
        self.wid = identity.workspace_id

    def publish(self, binding, entries):
        # For revisions and runs the server-issued object ID doubles as the publication key.
        key, project = binding["manifest_id"], binding["project_id"]
        fingerprint = digest(json.dumps([binding, entries], sort_keys=True).encode())
        with self.identity.session(write=True) as (cur, user):
            access = self.identity._access(cur, user, project)
            if "write" not in access["permissions"]:
                raise AccessDenied("工程只读，不能发布文件")
            cur.execute("SELECT inventory_hash FROM wb_manifests WHERE workspace_id=%s AND manifest_id=%s",
                        (self.wid, key))
            prior = cur.fetchone()
            if prior:
                if prior["inventory_hash"] != fingerprint:
                    raise Conflict("该编号已发布另一份文件清单")
                return
            case = binding["case_id"]
            if binding["kind"] == "revision":
                cur.execute("""SELECT project_id,revision_id FROM wb_case_heads
                               WHERE workspace_id=%s AND case_id=%s FOR UPDATE""", (self.wid, case))
                head = cur.fetchone()
                if head:
                    if head["project_id"] != project or head["revision_id"] != binding["base_revision"]:
                        raise Conflict("工况版本已变化，不能覆盖")
                    cur.execute("UPDATE wb_case_heads SET revision_id=%s WHERE workspace_id=%s AND case_id=%s",
                                (key, self.wid, case))
                else:
                    cur.execute("INSERT INTO wb_case_heads VALUES (%s,%s,%s,%s)", (self.wid, case, project, key))
            cur.execute("""INSERT INTO wb_manifests
                           (workspace_id,manifest_id,project_id,case_id,kind,revision_id,run_id,
                            base_revision,publisher,inventory_hash,published_at)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (self.wid, key, project, case, binding["kind"], binding["revision_id"],
                         binding.get("run_id"), binding.get("base_revision"), user["user_id"],
                         fingerprint, time.time()))
            cur.executemany("""INSERT INTO wb_files
                               (workspace_id,file_id,manifest_id,relative_name,storage_key,size_bytes,sha256)
                               VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                            [(self.wid, uid(), key, name, entry["storage_key"], entry["size_bytes"], entry["sha256"])
                             for name, entry in entries.items()])

    def lookup(self, *, manifest_id=None, file_id=None):
        with self.identity.session() as (cur, user):
            selector = "f.file_id" if file_id is not None else "m.manifest_id"
            cur.execute("""SELECT m.manifest_id,m.project_id,m.case_id,m.kind,m.revision_id,
                                  m.run_id,m.published_at,f.file_id,f.relative_name,f.storage_key,
                                  f.size_bytes,f.sha256
                           FROM wb_manifests m JOIN wb_files f USING(workspace_id,manifest_id)
                           WHERE m.workspace_id=%s AND """ + selector + "=%s ORDER BY f.relative_name",
                        (self.wid, file_id if file_id is not None else manifest_id))
            entries = list(cur.fetchall())
            if not entries:
                if self.identity.history_batch and file_id is not None:
                    return self._history(cur, user, "h.file_id=%s", (file_id,))
                raise FileNotFoundError("文件清单未发布")
            self.identity._access(cur, user, entries[0]["project_id"])
            return entries

    def _history(self, cur, user, selector, values):
        # The archive has no inferred owner, publisher or execution time. Its file IDs
        # remain separate from the manifests created by a new submission.
        cur.execute("""SELECT h.file_id,h.project_id,h.case_id,h.kind,h.revision_id,h.run_id,
                              h.relative_name,h.storage_key,h.size_bytes,h.sha256,h.origin,
                              h.run_status,h.input_hash,h.solver_build,b.batch_id
                       FROM wb_history_files h JOIN wb_history_imports b USING(workspace_id)
                       WHERE h.workspace_id=%s AND b.batch_id=%s AND h.relative_name IS NOT NULL
                         AND """ + selector + " ORDER BY h.relative_name",
                    (self.wid, self.identity.history_batch, *values))
        rows = list(cur.fetchall())
        if not rows:
            raise FileNotFoundError("没有对应历史清单")
        for project in {row["project_id"] for row in rows}:
            self.identity._access(cur, user, project or "legacy")
        return rows

    def history(self, case, kind, key=None):
        if not self.identity.history_batch:
            raise FileNotFoundError("当前工作区没有历史批次")
        selector = "h.case_id=%s AND h.kind=%s"
        params = [case, kind]
        if kind in ("run", "revision"):
            selector += " AND h.run_id=%s" if kind == "run" else " AND h.revision_id=%s"
            params.append(key)
        with self.identity.session() as (cur, user):
            return self._history(cur, user, selector, params)

    def reports(self, project, case, run):
        with self.identity.session() as (cur, user):
            self.identity._access(cur, user, project)
            cur.execute("""SELECT manifest_id FROM wb_manifests WHERE workspace_id=%s AND
                           project_id=%s AND case_id=%s AND kind='report' AND run_id=%s
                           ORDER BY published_at, manifest_id""", (self.wid, project, case, run))
            return [row["manifest_id"] for row in cur]
