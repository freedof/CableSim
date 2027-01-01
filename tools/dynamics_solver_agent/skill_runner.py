"""One-shot local mesh checks. Only the server's own preflight can supply a step."""
from collections import OrderedDict
from copy import deepcopy
from threading import Lock
from time import monotonic

from dynamics_solver_backend import storage
from . import assessment, registry, skill_planner
from .planner import PlanError


class PreviewTickets:
    """Short-lived handles are neither task records nor grants to access an engineering project."""
    lifetime = 900
    capacity = 512

    def __init__(self):
        self._cache = OrderedDict()
        self._lock = Lock()

    def issue(self, owner, digest, data):
        key = storage.uid()
        with self._lock:
            now = monotonic()
            while self._cache and (len(self._cache) >= self.capacity
                                   or next(iter(self._cache.values()))[0] <= now):
                self._cache.popitem(last=False)
            self._cache[key] = (now+self.lifetime, owner, digest, deepcopy(data))
        return key

    def take(self, owner, data):
        key = storage.checked_id(data["preview_id"])
        with self._lock:
            row = self._cache.get(key)
            if (not row or row[0] <= monotonic() or row[1] != owner or row[2] != data["plan_digest"]
                    or row[3]["project"] != data["project"]):
                raise storage.Conflict("预览已失效或已使用，请重新预览")
            return self._cache.pop(key)[2:]


class Previews(PreviewTickets):
    def prepare(self, owner, service, data):
        result = skill_planner.preview(service, data)
        if result["status"] != "preview":
            return result
        key = self.issue(owner, result["plan_digest"], data)
        return dict(result, preview_id=key, expires_in_s=self.lifetime)

    def execute(self, owner, service, data):
        if not isinstance(data, dict) or set(data) != {"project", "preview_id", "plan_digest"}:
            raise PlanError("仅接受工程和已预览的计划引用")
        digest, request = self.take(owner, data)

        def recheck():
            result = skill_planner.preview(service, request)
            if result.get("plan_digest") != digest:
                raise storage.Conflict("技能、授权或运行内容已变化，请重新预览")
            return result["plan"]

        start = monotonic()
        plan = recheck()
        step, = plan["steps"]
        if (step["operation"], step["operation_version"], plan["mode"]) != ("evidence.review_mesh", 1, "read"):
            raise PlanError("该操作或版本未开放只读执行")
        # Browsers serialize integral SI values (e.g. 1.0 s) as 1. Match the manual review wire format.
        query = plan["query"].copy()
        for name in ("time_s", "tolerance"):
            n = query.get(name)
            if isinstance(n, float) and n.is_integer() and abs(n) < 2**53:
                query[name] = int(n)
        source = dict(runs=[r["ref"] for r in plan["runs"]], query=query)
        result = assessment.review(service, plan["project"], source, bind_runs=True)
        recheck()
        facts = result["facts"]
        pinned = result["source"]
        refs = [{k:v for k,v in r.items() if k != "digest"} for r in pinned["runs"]]
        if (refs != source["runs"] or len(facts["runs"]) != len(refs) or facts["query"] != query
                or result["digest"] != registry.fingerprint([pinned, facts])):
            raise storage.Conflict("结果来源与计划不符，请重新核对")
        receipt = dict(skill=plan["skill"], source=plan["source"], version=plan["version"],
                       workflow_version=plan["workflow_version"], skill_digest=plan["digest"],
                       plan_digest=digest, step=step["id"], operation=step["operation"],
                       operation_version=step["operation_version"], project=plan["project"],
                       elapsed_ms=round((monotonic()-start)*1000, 2), analyses=1, **plan["effects"])
        if "delta" in facts["runs"][-1]:
            receipt["finest_abs_delta"] = abs(facts["runs"][-1]["delta"])
        return dict(result, status="completed", receipt=receipt)
