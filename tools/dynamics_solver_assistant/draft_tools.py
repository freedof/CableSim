"""Host-only binding between approved page commands and personal draft revisions."""
from dynamics_solver_backend import AccessDenied, draft_buffers, storage
from . import blank_tools
from .modeling import check


def _parameters(row, args):
    cfg = row["content"]["config"]
    changes = list(args["changes"])
    paths = {change["path"] for change in changes}
    if paths.intersection(("geometry.line_length","geometry.ds")):
        loads = cfg.get("loads", {})
        check(not (cfg["line"].get("sections") or loads.get("nodal_forces") or loads.get("spring_dampers")),
              "已有材料或载荷绑定，请先复核重划方案。")
    flow = "environment.water.current."
    if flow+"velocity" in paths and cfg.get("environment",{}).get("water",{}).get("current",{}).get("kind") != "constant":
        changes.insert(0, dict(path=flow+"kind", value="constant"))
    return dict(changes=changes)


def prepare(bridge, plan):
    """Only registered commands move to the server. Never trust a candidate from the browser."""
    ref = (bridge.page or {}).get("personal")
    command = plan["preview"]["page_command"]
    if not ref or ref.get("page_only") or command["id"] not in ("parameters", "blank.fill", "blank.build"):
        return plan
    drafts = bridge.batch_service.personal_drafts(bridge.page["project_id"])
    did, seq = ref["draft_id"], ref["seq"]
    try:
        row = drafts.get(did, {})
        check(row["seq"] == seq and row["digest"] == ref["digest"] and not row.get("base_changed"),
              "草稿或基版已更新，请重新打开。")
        content = row["content"]
        check(not any(content.get(k) for k in ("editor","centerline","files")),
              "含资源的草稿须在工作台核对附件后应用。")
        if command["id"] == "parameters":
            body = _parameters(row, command["args"])
        else:
            inputs = dict(blank=content["blank"], sources=content.get("sources",{}))
            if command["id"] == "blank.fill":
                if getattr(bridge,"card_ref",None) is not None:
                    card = draft_buffers.check_ref(drafts,did,seq,bridge.card_ref)
                    submitted = storage.run_rules(dict(inputs,card=card,submit=True), "--draft-card")
                    names = {path:key for key,(path,_) in blank_tools.FIELDS.items()}
                    fields = {names[k]:v for k,v in submitted.pop("fields").items()}
                    if fields:
                        submitted["fields"] = fields
                    check(blank_tools.edits(submitted,bridge.page.get("unsaved_parameters")) == command["args"],
                          "暂存内容与申请不一致，请重新核对。")
                    plan["card_ref"] = bridge.card_ref
                snapshot = storage.run_rules(dict(inputs, step=command["args"]), "--draft-form")
                check(snapshot["blank"] != inputs["blank"], "表单内容未变化。")
            else:
                report = storage.run_rules(dict(inputs, build=True), "--draft-form")
                check(report.get("config") and report["valid"], "请先补齐空白表单。")
                snapshot = dict(config=report["config"])
            body = dict(name=row["name"], snapshot=dict(snapshot,source=content["source"]))
        body["expected_seq"] = seq
        preview = drafts.preview(did, body)
        check(preview["valid"] or command["id"] == "blank.fill", "请先修正工况参数，未修改草稿。")
        check(command["id"] != "parameters" or preview["changes"], "参数与当前草稿一致。")
    except (AccessDenied, storage.Conflict, ValueError, KeyError, TypeError, FileNotFoundError):
        check(False, "无法核对草稿参数或权限，请重新打开草稿检查。")
    # Only plan.preview goes to MCP. The full diff and candidate belong to the authenticated review UI.
    plan["draft_edit"] = dict(body, candidate_digest=preview["candidate_digest"])
    candidate = preview["content"]
    plan["draft_review"] = dict(ref, name=row["name"], changes=preview["changes"],
                                reviews=preview["reviews"], issues=preview["issues"],
                                candidate={k:candidate[k] for k in ("config","blank","sources") if k in candidate})
    return plan


def commit(bridge, plan, request):
    drafts = bridge.batch_service.personal_drafts(bridge.page["project_id"])
    review = plan["draft_review"]
    key = storage.digest(("draft:"+request).encode())
    row = drafts.write("edit", dict(plan["draft_edit"], request_id=key), review["draft_id"],
                       grant=plan["grant"],buffer_ref=plan.get("card_ref"))
    return dict(draft_write=dict(draft_id=row["draft_id"], previous_seq=review["seq"],
                                 seq=row["seq"], digest=row["digest"], request_id=key))
