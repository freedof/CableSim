"""private editing snapshots. No case, revision or compute side effects."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import tempfile

from . import draft_resources as resources, storage
from .identity import AccessDenied, IdentityUnavailable
from .mysql_drafts import Catalog, DraftConflict
from .service import title


MAX_BYTES = 2 * 1024 * 1024


class TooLarge(ValueError):
    pass


def _encode(value, *, envelope=False):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode()
    if len(data) > (56 * 1024 * 1024 if envelope else MAX_BYTES):
        raise TooLarge("草稿内容超过 2 MiB")
    return data


def _id(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{32}", value):
        raise ValueError("无效的草稿编号")
    return value


def _number(value, low=1, high=2**53 - 1):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,16}", value):
        value = int(value)
    if type(value) is not int or not low <= value <= high:
        raise ValueError("序号或分页参数超出范围")
    return value


def _expected(body):
    if type(body.get("expected_seq")) is not int:
        raise ValueError("请提供整数 expected_seq")
    return _number(body["expected_seq"])


def _candidate_digest(did, expected, content, body):
    parts = [did, expected, content]
    if "seq" in body:
        parts.extend(["restore",body["seq"],body["digest"]])
    if "merge" in body:
        # Bind even the unselected local values and the exact choices to this preview.
        parts.append(storage.digest(_encode([body["merge"],body["snapshot"],body["name"]],envelope=True)))
    return storage.digest(_encode(parts,envelope=True))


def _only(data, allowed):
    if not isinstance(data, dict) or data.keys() - allowed:
        raise ValueError("含未支持的草稿参数")


def _check_head(head, expected, action):
    if head["seq"] != expected:
        raise DraftConflict("stale_seq", "草稿已更新，请读取最新内容后重新核对", current_seq=head["seq"])
    if head["state"] != ("trashed" if action == "recover" else "active"):
        raise DraftConflict("draft_state", "当前草稿状态不允许该操作", state=head["state"])


def _check_values(value, depth=0):
    if depth > 32:
        raise ValueError("草稿结构层级过多")
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ("__proto__", "constructor", "prototype") or len(key) > 160:
                raise ValueError("草稿字段无效")
            _check_values(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            _check_values(child, depth + 1)
    elif isinstance(value, str):
        if len(value) > 512 or re.search(r"[\x00-\x1f]|^(?:[A-Za-z]:|[/\\])", value):
            raise ValueError("草稿不能包含本机路径或非法文本")
    elif type(value) is int and abs(value) > 2**53 - 1:
        raise ValueError("数值超出跨端安全整数范围")


def _evaluate(content, changes):
    if not isinstance(changes, list) or len(changes) > 128:
        raise ValueError("请提供至多 128 条有序修改")
    if "blank" in content:
        form = content["blank"]
        if not isinstance(form, dict):
            raise ValueError("空白草稿应为字段对象")
        for edit in changes:
            if not isinstance(edit, dict) or edit.keys() != {"path", "value"} or not isinstance(edit["path"], str):
                raise ValueError("修改项需要 path 和 value")
            form[edit["path"]] = edit["value"]
        raw = content.get("centerline")
        text = resources.centerline_text(raw) if raw else None
        check = storage.run_rules(dict(blank=form,text=text), "--draft-form")
        missing = [key for key in check["problems"] if form.get(key) is None]
        invalid = check["problems"].keys() - set(missing)
        validation = "valid" if check["valid"] else "incomplete" if missing and not invalid else "invalid"
        return dict(check, validation=validation, missing=missing, reviews=[], changes=changes)

    if "config" in content:
        storage.safe_config(content["config"])
    if "template" in content and not isinstance(content["template"], str):
        raise ValueError("请指定模板名称")
    payload = {k:content[k] for k in ("config", "template") if k in content}
    check = storage.run_rules(dict(payload, changes=changes, files=content.get("files",{})), "--draft-model")
    cfg = check["config"]
    storage.safe_config(cfg)
    content.pop("template", None)
    content["config"] = cfg
    return dict(validation="valid" if check["valid"] else "invalid", missing=[],
                **{k:check[k] for k in ("valid", "issues", "reviews", "changes")})


class PersonalDrafts:
    def __init__(self, service, project_id):
        self.service = service
        self.pid = storage.checked_id(project_id)
        self.db = Catalog(service.identity, self.pid)
        service.identity.require(self.pid)
        service._project(self.pid)

    def _path(self, did, oid):
        path = self.service.workspace / ".workbench" / "drafts" / self.db.scope[0] / _id(did) / (_id(oid) + ".json")
        if path.resolve() != path:
            raise IdentityUnavailable("草稿存储路径异常")
        return path

    def _stage(self, did, data):
        # No database lock while flushing a new immutable object. Never replace the old head file.
        oid = storage.uid()
        path = self._path(did, oid)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        try:
            with tmp:
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
            if os.name == "posix":
                fd = os.open(path.parent, os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        return dict(object_id=oid, sha256=storage.digest(data), byte_count=len(data))

    def _read(self, did, obj):
        try:
            with self._path(did, obj["object_id"]).open("rb") as stream:
                data = stream.read(MAX_BYTES + 1)
            if len(data) == obj["byte_count"] <= MAX_BYTES and storage.digest(data) == obj["sha256"]:
                return json.loads(data)
        except (OSError, ValueError):
            pass
        raise IdentityUnavailable("草稿快照丢失或损坏，未使用默认内容替代")

    @contextmanager
    def reject_overflow(self,did,obj):
        # Only an explicit pre-commit rejection is safe. Never unlink on an uncertain commit.
        try:
            yield
        except TooLarge:
            if obj:
                self._path(did,obj["object_id"]).unlink(missing_ok=True)
            raise

    def list(self, query):
        _only(query, {"state", "case_id", "limit", "offset"})
        state = query.get("state", "active")
        if state not in ("active", "trashed"):
            raise ValueError("请指定有效的草稿状态")
        cid = storage.checked_id(query["case_id"]) if "case_id" in query else None
        return self.db.page(state, cid, _number(query.get("limit", 30), 1, 100),
                            _number(query.get("offset", 0), 0, 1000000))

    def operation(self, request_id):
        with self.db.session() as (cur, _):
            return self.db.receipt(cur, storage.checked_id(request_id))

    def events(self, did, query):
        """A change invalidates one private view; intervening edits need no replay."""
        _only(query, {"after"})
        after = _number(query.get("after",0), low=0)
        with self.db.session() as (cur,_):
            seq = self.db.head(cur,_id(did))["seq"]
        items = [dict(v=1, stream_id=did, event="draft.changed", seq=seq)] if seq > after else []
        return dict(items=items, cursor=seq, has_more=False, reset_required=after>seq)

    def _load(self, did, seq=None, *, expected=None, action=None):
        with self.db.session(edit=bool(action)) as (cur, _):
            head = self.db.head(cur, _id(did))
            if expected is not None:
                _check_head(head, expected, action)
            obj = self.db.snapshot(cur, head, seq or head["seq"])
        return head, resources.restore(self,did,seq or head["seq"],self._read(did,obj))

    def get(self, did, query):
        _only(query, {"seq"})
        seq = _number(query["seq"]) if "seq" in query else None
        head, content = self._load(did, seq)
        resources.verify(self,content)
        result = dict(head, content=content, snapshot_seq=seq or head["seq"])
        if head["case_id"]:
            case = self.service.get_case(head["case_id"])
            if case["project_id"] != self.pid:
                raise AccessDenied("草稿基版不属于当前工程")
            result["base_changed"] = case.get("revision_id") != head["base_revision"]
        from .draft_workspace import pending
        result["publication"] = pending(self, did)
        return result

    def validate(self, did, body):
        _only(body, {"expected_seq"})
        head, content = self._load(did)
        if head["seq"] != _expected(body):
            raise DraftConflict("stale_seq", "草稿已更新，请重新校验", current_seq=head["seq"])
        resources.verify(self,content)
        return dict(draft_id=did, seq=head["seq"], **_evaluate(content, []))

    def _create(self, body):
        _only(body, {"request_id", "name", "blank", "template", "config", "revision"})
        sources = body.keys() & {"blank", "template", "config", "revision"}
        if len(sources) != 1:
            raise ValueError("请选择唯一的草稿来源")
        key = sources.pop()
        name = title(body.get("name", "未命名工况"))
        head = dict(draft_id=storage.uid(), name=name, case_id=None, base_revision=None,
                    seq=0, kind="blank" if key == "blank" else "model", state="active")
        source = dict(kind=key)
        content = dict(name=name, source=source, state="active")
        if key == "revision":
            ref = body[key]
            _only(ref, {"case_id", "revision_id"})
            cid = storage.checked_id(ref.get("case_id"))
            rid = storage.checked_id(ref.get("revision_id"))
            case = self.service.get_case(cid)
            if case["project_id"] != self.pid:
                raise AccessDenied("不可跨工程创建草稿")
            rev = self.service.get_revision(cid, rid)
            if rev["files"]:
                content["files"] = rev["files"]
            if rev["editor"]:
                content["editor"] = rev["editor"]
            head.update(case_id=cid, base_revision=case.get("revision_id"))
            source.update(ref)
            content["config"] = rev["config"]
        else:
            content[key] = body[key]
            if key == "template":
                source["template"] = body[key]
        return head, content

    def _merge(self, head, previous, local, selection):
        from .draft_workspace import pending
        _only(selection, {"base_seq","base_digest","head_digest","choices"})
        seq = _number(selection.get("base_seq"))
        did = head["draft_id"]
        if seq>=head["seq"] or head["digest"]!=selection.get("head_digest"):
            raise DraftConflict("stale_seq","服务器草稿已变化，请更新对比。")
        if not isinstance(selection.get("choices"),dict) or len(selection["choices"])>512:
            raise ValueError("请提供至多 512 组合并选择")
        if pending(self,did):
            raise DraftConflict("publish_pending","保存版本尚待核对")
        if head["case_id"] and self.service.get_case(head["case_id"])["revision_id"]!=head["base_revision"]:
            raise DraftConflict("base_changed","正式工况基版已变化，请先核对或另存")
        with self.db.session() as (cur,_):
            obj = self.db.snapshot(cur,head,seq)
        if obj["sha256"]!=selection.get("base_digest"):
            raise DraftConflict("base_changed","共同版本摘要不一致，请重新核对")
        base = resources.restore(self,did,seq,self._read(did,obj))
        return storage.run_rules(dict(base=base,local=local,server=previous,
                                      choices=selection["choices"]),"--draft-merge")

    def _page_snapshot(self, action, did, body, expected):
        """Replace an applied editor snapshot, including exact deletions and undo."""
        _only(body, {"request_id", "name", "snapshot", "expected_seq", "candidate_digest", "forked_from","merge"})
        if "merge" in body and (action!="edit" or "name" not in body):
            raise ValueError("只能合并到当前个人草稿")
        view = body["snapshot"]
        _only(view, {"blank","sources","config","case_id","base_revision","source","editor","files","centerline","attachment_refs"})
        if ("blank" in view) == ("config" in view):
            raise ValueError("请提供空白表单或工况输入")
        name = title(body.get("name"))
        cid, base = view.get("case_id"), view.get("base_revision")
        if action == "create":
            if cid is not None or base is not None:
                meta = self.service.get_case(storage.checked_id(cid))
                if meta["project_id"] != self.pid:
                    raise AccessDenied("不可跨工程关联工况")
                if meta.get("revision_id") != storage.checked_id(base):
                    raise DraftConflict("base_changed", "目标版本已变化，请重新核对")
                self._simple_revision(cid, base)
            head = dict(draft_id=storage.uid(), case_id=cid, base_revision=base, seq=0, state="active")
        else:
            head, previous = self._load(did, expected=expected, action=action)
            if (cid, base) != (head["case_id"], head["base_revision"]):
                raise DraftConflict("base_changed", "不可更换草稿的工况或基版")
        source = view.get("source")
        if source is not None:
            _only(source, {"kind","case_id","revision_id"})
            if source.get("kind") in ("copy","restore"):
                sid = storage.checked_id(source.get("case_id"))
                if (source["kind"] == "restore" and sid != cid) or (source["kind"] == "copy" and cid):
                    raise ValueError("草稿来源与目标不符")
                self._simple_revision(sid, storage.checked_id(source.get("revision_id")))
            elif source.keys() != {"kind"} or source["kind"] not in ("blank","template","import") or cid:
                raise ValueError("无效的草稿来源")
        content = dict(name=name, source=source, state="active")
        if "forked_from" in body:
            origin = body["forked_from"]
            _only(origin, {"draft_id","seq","digest"})
            if action!="create" or cid or type(origin.get("seq")) is not int:
                raise ValueError("只能将本机内容另存为新的个人草稿")
            with self.db.session() as (cur,_):
                parent = self.db.head(cur,_id(origin.get("draft_id")))
                obj = self.db.snapshot(cur,parent,_number(origin["seq"]))
                if obj["sha256"]!=origin.get("digest"):
                    raise DraftConflict("base_changed","副本来源与草稿快照不一致")
            content["forked_from"] = origin
        elif action=="edit" and "forked_from" in previous:
            content["forked_from"] = previous["forked_from"]
        if "blank" in view:
            form, sources = view["blank"], view.get("sources", {})
            if cid or not isinstance(form,dict) or not isinstance(sources,dict) or sources.keys() - form.keys() or any(
                    s not in ("default", "user","file","resource") for s in sources.values()):
                raise ValueError("空白表单来源无效")
            content.update(blank=form, sources=sources)
            head["kind"] = "blank"
        else:
            if "sources" in view:
                raise ValueError("工况输入不能携带表单来源")
            content["config"] = view["config"]
            head["kind"] = "model"
        for key in ("files","editor","centerline","attachment_refs"):
            if key in view:
                if not isinstance(view[key],dict) or key=="centerline" and not view[key]:
                    raise ValueError("无效资源绑定")
                if view[key]:
                    content[key] = view[key]
        if action == "edit" and "attachment_refs" not in view:
            # A page may only know the bytes, not the version selected by an API client.
            retained = {k:v for k,v in previous.get("attachment_refs",{}).items()
                        if k in content.get("files",{}) and content["files"][k]==previous["files"][k]}
            if retained:
                content["attachment_refs"] = retained
        if "merge" in body:
            content = self._merge(head,previous,content,body["merge"])
        head["name"] = content["name"]
        return head, content

    def _simple_revision(self, cid, rid):
        if self.service.get_case(cid)["project_id"] != self.pid:
            raise AccessDenied("不可跨工程关联源版本")
        rev = self.service.get_revision(cid, rid)
        if rev["editor"].keys()-{"centerline","material","plan","remesh"}:
            raise ValueError("无法保留该版本的扩展编辑信息")
        return rev

    def _prepare(self, action, did, body, expected):
        if action in ("create","edit") and "snapshot" in body:
            head, content = self._page_snapshot(action, did, body, expected)
        elif action == "create":
            head, content = self._create(body)
        elif action == "restore":
            from .draft_history import source
            head, content = source(self,did,body,expected)
        else:
            allowed = {"expected_seq", "request_id"}
            if action == "edit":
                allowed.update(("name", "changes", "candidate_digest"))
                if "name" not in body and not body.get("changes"):
                    raise ValueError("请指定草稿名称或修改内容")
            _only(body, allowed)
            head, content = self._load(did, expected=expected, action=action)
            if "name" in body:
                head["name"] = content["name"] = title(body["name"])
            head["state"] = content["state"] = "trashed" if action == "trash" else "active"
        report = _evaluate(content, body.get("changes", []))
        if "merge" in body and report["validation"]=="invalid":
            issues = [i["message"] for i in report.get("issues",[]) if i.get("level")=="fail"]
            issues += [f"{k}：{v}" for k,v in report.get("problems",{}).items() if k not in report["missing"]]
            raise ValueError("合并校验未通过："+"；".join(issues[:3] or ["请核对输入"]))
        if action in ("create","edit","restore"):
            resources.verify(self,content)
            resources.pack(content)
        if action == "create" and head["kind"] == "model" and not report["valid"]:
            raise ValueError("模型输入尚未通过校验，请先修正或使用空白表单")
        head["validation"] = report["validation"]
        return head, content, report

    def preview(self, did, body):
        _only(body, {"expected_seq", "name", "changes", "snapshot","merge"})
        resources.check_request(body)
        expected = _expected(body)
        _, content, report = self._prepare("edit", did, body, expected)
        return dict(draft_id=did, seq=expected, content=content, **report,
                    candidate_digest=_candidate_digest(did,expected,content,body))

    def restore_preview(self,did,body):
        _only(body,{"expected_seq","seq","digest"})
        expected = _expected(body)
        head,content,report = self._prepare("restore",did,body,expected)
        _,current = self._load(did,expected=expected,action="restore")
        return dict(draft_id=did,seq=head["seq"],current=current,content=content,**report,
                    candidate_digest=_candidate_digest(did,expected,content,body))

    def write(self, action, body, did=None, *, grant=None, buffer_ref=None):
        from . import draft_history
        if action not in ("create", "edit", "trash", "recover","restore") or (did is None) != (action == "create"):
            raise ValueError("无效草稿操作")
        rid = storage.checked_id(body.get("request_id"))
        expected = None if action == "create" else _expected(body)
        resources.check_request(body)
        # Only the host approval path supplies a grant. HTTP callers cannot mark an edit approved.
        if grant is not None and (action != "edit" or not body.get("candidate_digest")):
            raise ValueError("助手只可应用已核对的草稿修改")
        if grant is not None and "merge" in body:
            raise ValueError("跨端合并须在个人草稿中核对")
        origin = "assistant.edit" if grant is not None else action
        if buffer_ref is not None and grant is None:
            raise ValueError("请先确认卡片")
        fingerprint = storage.digest(_encode([self.pid, did, origin, body] + ([buffer_ref] if buffer_ref else []),envelope=True))
        with self.db.session(edit=True) as (cur, _):
            receipt = self.db.receipt(cur, rid, fingerprint)
            if receipt:
                return receipt
        try:
            head, content, report = self._prepare(action, did, body, expected)
        except storage.Conflict:
            # A concurrent retry can finish between the receipt lookup and reading the head.
            with self.db.session(edit=True) as (cur, _):
                receipt = self.db.receipt(cur, rid, fingerprint)
                if receipt:
                    return receipt
            raise
        if action=="restore" and report["validation"]=="invalid":
            raise ValueError("历史输入未通过当前规则校验，未恢复")
        if action=="restore" or action == "edit" and ("snapshot" in body or report["reviews"] or "candidate_digest" in body):
            if body.get("candidate_digest") != _candidate_digest(did,expected,content,body):
                raise DraftConflict("review_required", "请先预览并核对本次修改的全部影响")
        stored,blobs = resources.pack(content)
        data = _encode(stored)
        changed = action=="restore" or head.get("digest") != storage.digest(data)
        obj = self._stage(head["draft_id"], data) if changed else None
        # Recheck both authority and request identity after potentially slow model checks / file I/O.
        with self.reject_overflow(head["draft_id"],obj), self.db.session(edit=True, commit=True, grant=grant) as (cur, user):
            receipt = self.db.receipt(cur, rid, fingerprint, lock=True)
            if receipt:
                return receipt
            protect = None
            if did:
                current = self.db.head(cur, did, lock=True)
                _check_head(current, expected, action)
                if changed and action not in ("trash","recover"):
                    previous = self._read(did,self.db.snapshot(cur,current,expected,lock=True))
                    protect = draft_history.before_change(previous,stored,origin,"merge" in body)
                if action=="restore":
                    self.db.snapshot(cur,current,_number(body["seq"]),lock=True)
            if "forked_from" in body:
                source = body["forked_from"]
                parent = self.db.head(cur,source["draft_id"],lock=True)
                self.db.snapshot(cur,parent,source["seq"],lock=True)
            if changed:
                self._read(head["draft_id"],obj)
                draft_history.check_growth(cur,self.db.scope,len(data))
            if buffer_ref is not None:
                from .draft_buffers import consume
                if not changed:
                    raise DraftConflict("no_change", "草稿未改变，未应用卡片")
                consume(self, cur, did, expected, buffer_ref)
            row = self.db.save(cur, user, rid, fingerprint, origin, head, obj, report["missing"],
                               protect=protect,restored_from=body.get("seq"))
            if changed:
                resources.register(self,cur,row["draft_id"],row["seq"],stored,blobs)
            return row
