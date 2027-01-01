"""Read-only viewer projections of a published run. No sidecars in user workspaces."""
from array import array
from collections import OrderedDict
from itertools import islice
from math import hypot
from threading import Lock

from .analysis import check_keys, page
from .results import event, number, stations
from .storage import Conflict


_EVENT_KEYS = ("last_topology_event_kind", "topology_event_time", "release_parent_tension",
               "release_near_tension", "release_far_tension", "retrieval_near_tension",
               "retrieval_far_tension", "retrieval_merged_tension", "topology_event_material_momentum_jump",
               "topology_event_water_momentum_jump", "topology_event_material_kinetic_energy_jump",
               "topology_event_water_kinetic_energy_jump", "topology_event_elastic_energy_jump",
               "event_bending_energy_jump_J")
_ROD_KEYS = ("spans", "px", "py", "pz", "kinetic_J", "axial_J", "bending_J")
# Compact scalar columns, including the original order of duplicate event times.
_COLUMNS = ("time", "fairlead", "max", "mean", "count", "epoch", "referenceLength", "payoutSpeed", "tipZ",
            "releases", "released", "retrieved", "eventCount", "rodState", "eventData")
_HISTORY = ("fairlead", "tipz", "tipx", "tipy", "minZ", "speed", "length")


def _values(row, keys):
    return {k: number(row[k], k) for k in keys if k in row}


def _rod_changes(before, after):
    changes = {k: v-before[k] for k, v in after.items()
               if k != "spans" and v is not None and before.get(k) is not None}
    if all(k in changes for k in ("px", "py", "pz")):
        changes["momentum"] = hypot(*(changes.pop(k) for k in ("px", "py", "pz")))
    return changes


def _extend(limits, rows, frame):
    for row in rows:
        for key, value in row.items():
            if value is None or key == "node_id":
                continue
            if key not in limits:
                limits[key] = [value, value, 1, frame, frame]
            else:
                bounds = limits[key]
                if value < bounds[0]:
                    bounds[0], bounds[3] = value, frame
                if value > bounds[1]:
                    bounds[1], bounds[4] = value, frame
                bounds[2] += 1


class Playback:
    def __init__(self, run):
        self.offsets = {name: array("Q") for name in run.paths}
        self.rows, self.history, self.times = [], [], []
        limits = {"nodes": {}, "edges": {}}
        total = epoch = 0
        previous = None
        prev_rod = None
        self.heads = []
        for f in run.frames(offsets=self.offsets):
            t, nodes, edges, row = f["time_s"], f["points"], f["edges"], f["summary"]
            if self.times and t < self.times[-1]:
                raise ValueError("结果时间倒序")
            for key in ("min_tension", "max_tension", "max_speed"):
                if key in row:
                    number(row[key], key, required=True)
            count, released, retrieved = (number(row.get(k), k) for k in
                ("topology_event_count", "payout_node_release_count", "payout_node_retrieval_count"))
            key = (len(nodes), f["release_count"], released, retrieved, count)
            if previous and previous != key:
                epoch += 1
            changed = count and (not previous or count != previous[-1])
            rod_state = None
            if run.rod:
                current = _values(row, _ROD_KEYS)
                rod_state = dict(spans=current.get("spans"))
                if prev_rod is not None and t == self.times[-1] and key[1] == previous[1]+1:
                    rod_state["changes"] = _rod_changes(prev_rod, current)
                prev_rod = current
            previous = key
            _extend(limits["nodes"], nodes, len(self.rows))
            _extend(limits["edges"], edges, len(self.rows))
            total += len(nodes)
            tip = nodes[-1]
            s = stations(f)
            length = s[-1] if s else None
            self.times.append(t)
            self.heads.append(tuple(nodes[0][k] for k in "xyz"))
            self.rows.append((t, f["fairlead_tension"],
                              max((e["tension"] for e in edges if e.get("tension") is not None), default=None),
                              number(row.get("first_span_mean_tension_N"), "first_span_mean_tension_N"),
                              len(nodes), epoch, length, number(row.get("payout_speed"), "payout_speed"),
                              tip["z"], f["release_count"] if "release_count" in run.columns[run.geometry] else None,
                              released, retrieved, count, rod_state,
                              _values(row, _EVENT_KEYS) if changed else None))
            self.history.append((f["fairlead_tension"], tip["z"], tip["x"], tip["y"],
                                 min(n["z"] for n in nodes), tip.get("speed"), length))
        if not self.rows:
            raise ValueError("没有可读取的缆形帧")
        self.histories = [k for j, k in enumerate(_HISTORY) if any(r[j] is not None for r in self.history)]
        self.ranges = {group: {k: dict(low=lo, high=hi, missing=total-(len(self.rows) if group=="edges" else 0)-n)
                               for k, (lo, hi, n, _, _) in values.items()} for group, values in limits.items()}
        # Keep first occurrence in stored order, including equal-time event frames.
        self.extrema = {group: {k: dict(low=a, high=b) for k, (_, _, _, a, b) in values.items()}
                        for group, values in limits.items()}

    def read(self, run, first, count):
        if not 0 <= first < len(self.rows):
            raise ValueError("帧号超出范围")
        return islice(run.frames(seek=self.offsets, first=first), count)

    def event_at(self, run, kind, ordinal):
        """Locate an actual numbered event, not the nth recorded peak or counter change."""
        if not run.has_events or (run.rod and kind != "release"):
            return None
        column = _COLUMNS.index("releases" if run.rod else "released" if kind == "release" else "retrieved")
        for i, row in enumerate(self.rows):
            if i and row[column] == ordinal and self.rows[i-1][column] == ordinal-1:
                before, after = self.read(run, i-1, 2)
                change = event(before, after)
                if change and change["kind"] == kind and None not in (change["before"], change["after"]):
                    return dict(kind=kind, ordinal=ordinal, time_s=change["time_s"], source=change["source"],
                                before_N=change["before"], after_N=change["after"])
        return None

    def trace(self, run, query):
        check_keys(query, {"mode", "frame", "object", "index", "quantity", "offset", "limit"})
        offset, limit = page(query, 4096)
        anchor, i, obj, name = (query[k] for k in ("frame", "index", "object", "quantity"))
        if type(anchor) is not int or not 0 <= anchor < len(self.rows) or obj not in ("edge", run.point_type):
            raise ValueError("无效的选中帧或对象")
        edge = obj == "edge"
        if type(i) is not int or not 0 <= i < self.rows[anchor][4]-int(edge):
            raise ValueError("对象超出当前网格")
        if name not in (run.edge_fields if edge else run.point_fields):
            raise ValueError("未输出此物理量")
        first = last = anchor
        epoch = self.rows[anchor][5]
        while first > 0 and self.rows[first-1][5] == epoch:
            first -= 1
        while last+1 < len(self.rows) and self.rows[last+1][5] == epoch:
            last += 1
        start = first + offset
        if start > last:
            raise ValueError("查询超出当前拓扑区间")
        values = []
        for f in self.read(run, start, min(limit, last-start+1)):
            rows = f["edges" if edge else "points"]
            values.append(rows[i].get(name) if i < len(rows) else None)
        return dict(first=first, last=last, values=values,
                    next_offset=offset+limit if start+limit <= last else None)

    def query(self, run, query):
        mode = query.get("mode")
        if mode == "trace":
            return self.trace(run, query)
        if mode == "timeline":
            check_keys(query, {"mode", "offset", "limit", "platform"})
            offset, limit = page(query, 4096)
            end = offset+limit
            return dict(rod=run.rod, count=len(self.rows), columns=_COLUMNS, ranges=self.ranges, extrema=self.extrema,
                        histories=self.histories, rows=self.rows[offset:end],
                        heads=self.heads[offset:end] if query.get("platform") else None,
                        next_offset=end if end < len(self.rows) else None)
        if mode == "window":
            check_keys(query, {"mode", "offset", "limit"})
            offset, limit = page(query, 32)
            return dict(items=[dict(index=f["index"], time=f["time_s"], nodes=f["points"],
                                    edges=f["edges"], stations=stations(f))
                               for f in self.read(run, offset, limit)])
        raise ValueError("未知回放操作")


_cache = OrderedDict()
_lock = Lock()
_builders = [Lock() for _ in range(16)]


def _signature(run):
    paths = list(run.paths.values())
    summary = paths[0].parent/"summary.json"
    if summary.exists():
        paths.append(summary)
    def identify(path):
        st = path.stat()
        return path, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns
    return tuple(run.ref.items()), tuple(map(identify, paths))


def indexed(run):
    # The service reauthorizes every read before consulting this process-local cache.
    key = _signature(run)
    with _builders[hash(key) % len(_builders)]:
        with _lock:
            if key in _cache:
                _cache.move_to_end(key)
                return _cache[key]
        index = Playback(run)
        if key != _signature(run):
            raise Conflict("读取期间运行文件已变化，请重新打开")
        with _lock:
            _cache[key] = index
            while len(_cache) > 1 and (len(_cache) > 12 or sum(len(i.rows) for i in _cache.values()) > 250000):
                _cache.popitem(last=False)
        return index
