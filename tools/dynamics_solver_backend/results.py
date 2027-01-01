"""Read only the published files of one completed run, in solver order."""
import csv
from itertools import groupby, zip_longest
import math

from .storage import local, read


# Only expose physical fields whose association and unit are known.
POINTS = {
    "x": "m", "y": "m", "z": "m", "vx": "m/s", "vy": "m/s", "vz": "m/s",
    "s": "m", "material": "m", "curvature": "m⁻¹", "moment_Nm": "N·m",
    "axial_force_N": "N", "tension": "N", "contact_penetration": "m",
    "contact_sticking": "1", "contact_slipping": "1", "contact_tangent_speed": "m/s",
    "contact_friction_utilization": "1",
    **{k: "N" for k in ("bending_force", "contact_force", "contact_normal_force",
                        "contact_friction_force", "contact_tangent_drive_force")},
    **{p + a: "N" for p in ("bending_f", "contact_f", "contact_friction_f") for a in "xyz"},
}
EDGES = {"tension": "N", "axial_force_N": "N", "length": "m", "rest_length": "m",
         "strain": "1", "s_mid": "m", "x_mid": "m", "y_mid": "m", "z_mid": "m"}


def number(value, name, *, required=False):
    if value is None or isinstance(value, str) and not value.strip():
        if required:
            raise ValueError(f"结果缺少 {name}")
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"结果中的 {name} 无效") from None
    if not math.isfinite(result) or isinstance(value, bool):
        raise ValueError(f"结果中的 {name} 不是有限数")
    return result


def integer(value, name):
    n = number(value, name, required=True)
    if n < 0 or not n.is_integer():
        raise ValueError(f"结果中的 {name} 不是非负整数")
    return int(n)


def rows(path, *, position=None, offsets=None):
    try:
        with path.open("rb") as stream:
            # Track the byte where a CSV record starts, not a text-mode tell cookie.
            reader = csv.DictReader((line.decode("utf-8-sig") for line in stream), strict=True)
            if position is not None:
                if not reader.fieldnames:
                    raise ValueError("结果缺少表头")
                stream.seek(position)
            elif offsets is not None:
                if not reader.fieldnames:
                    raise ValueError("结果缺少表头")
                position = stream.tell()
            for row in reader:
                if None in row or None in row.values():
                    raise ValueError(f"{path.name} 第 {reader.line_num} 行列数不符")
                if offsets is not None:
                    offsets(row, position)
                    position = stream.tell()
                yield row
    except csv.Error as exc:
        raise ValueError(f"{path.name} CSV 损坏") from exc


def stations(frame):
    """Reference distance from the current inlet, as in profileStations()."""
    key = "material" if frame["rod"] else "s"
    s = [p.get(key) for p in frame["points"]]
    if None in s:
        if frame["rod"] or len(frame["edges"]) != len(s) - 1:
            return None
        s = [0.]
        for edge in frame["edges"]:
            length = edge.get("rest_length")
            if not length or length <= 0:
                return None
            s.append(s[-1] + length)
    if len(s) < 2 or s[-1] <= s[0] or any(b < a or (a == b and not frame["rod"])
                                         for a, b in zip(s, s[1:])):
        return None
    return [v - s[0] for v in s]


def event(prev, current):
    """A repeated diagnostics column is not a new event."""
    if prev is None:
        return None
    if current["rod"]:
        count = current["release_count"] - prev["release_count"]
        if count == 1 and current["time_s"] == prev["time_s"]:
            return dict(kind="release", source="paired_frames", time_s=current["time_s"],
                        before=prev["fairlead_tension"], after=current["fairlead_tension"])
    else:
        a, b = prev["summary"], current["summary"]
        k = "topology_event_count"
        if not a.get(k) or not b.get(k):
            return None
        count = integer(b[k], k) - integer(a[k], k)
        if count == 1:
            kind = number(b.get("last_topology_event_kind"), "last_topology_event_kind")
            time = number(b.get("topology_event_time"), "topology_event_time")
            if kind in (1, 2) and time is not None and prev["time_s"] <= time <= current["time_s"]:
                pre, post = (("release_parent_tension", "release_near_tension") if kind == 1
                             else ("retrieval_near_tension", "retrieval_merged_tension"))
                return dict(kind="release" if kind == 1 else "retrieval", source="event_record",
                            time_s=time, before=number(b.get(pre), pre), after=number(b.get(post), post))
    if count > 0:
        return dict(kind="group" if count > 1 else "change", count=count, source="adjacent_frames",
                    time_s=current["time_s"], before=None, after=None)
    return None


class RunResults:
    def __init__(self, folder, record):
        self.ref = {k: record.get(k) for k in ("case_id", "run_id", "revision_id", "input_hash")}
        files = record["files"]
        self.rod = "shape.csv" in files
        self.final = not self.rod and "nodes_history.csv" not in files
        if self.rod:
            geometry, edges, history = "shape.csv", None, "rod_history.csv"
        elif self.final:
            geometry, edges, history = "line.csv", "edges.csv", None
        else:
            geometry, edges, history = "nodes_history.csv", "edges_history.csv", "summary_history.csv"
        self.kind = "rod" if self.rod else "final" if self.final else "line"
        self.point_type = "sample" if self.rod else "node"
        self.geometry = geometry
        self.edges = edges if edges in files else None
        self.history = history if history in files else None
        self.columns = {}
        self.paths = {}
        if geometry not in files:
            raise ValueError("没有可识别的缆形文件")
        for name in (geometry, self.edges, self.history):
            if name:
                path = self.paths[name] = local(folder, name)
                with path.open("r", encoding="utf-8-sig", newline="") as stream:
                    header = next(csv.reader(stream), [])
                    if not header or len(set(header)) != len(header):
                        raise ValueError(f"{name} 缺少表头或列名重复")
                    self.columns[name] = header
        self.summary = read(local(folder, "summary.json")) if "summary.json" in files else {}
        self.force_key = "fairlead_tension_N" if self.rod else "fairlead_tension"
        self.has_force = self.force_key in self.columns.get(self.history, [])
        self.has_events = ("release_count" in self.columns[geometry] if self.rod else
                           "topology_event_count" in self.columns.get(self.history, []))
        self.point_fields = self._fields(geometry, POINTS)
        self.edge_fields = self._fields(self.edges, EDGES)
        if not {"x", "y", "z"} <= self.point_fields.keys():
            raise ValueError("缆形缺少空间坐标")
        if {"vx", "vy", "vz"} <= self.point_fields.keys():
            self.point_fields["speed"] = "m/s"

    def _fields(self, name, units):
        return {k: v for k, v in units.items()
                if ("tension_N" if self.rod and k == "tension" else k) in self.columns.get(name, [])}

    def _key(self, row):
        if self.final:
            return number(self.summary.get("final_time"), "final_time", required=True), None
        key = "time_s" if self.rod else "time"
        index = integer(row.get("release_count", 0), "release_count") if self.rod else integer(row.get("step"), "step")
        return number(row.get(key), key, required=True), index

    def _groups(self, name, offsets=None, position=None):
        previous = None

        def capture(row, pos):
            nonlocal previous
            key = self._key(row)
            if key != previous or name == self.history:
                offsets[name].append(pos)
                previous = key

        stream = rows(self.paths[name], position=position, offsets=capture if offsets is not None else None)
        if name == self.history:
            for row in stream:
                yield self._key(row), [row]
            return
        for key, group in groupby(stream, self._key):
            yield key, list(group)

    def _frame(self, index, key, summary):
        t, sequence = key
        return dict(index=index, time_s=t, step=None if self.rod else sequence, rod=self.rod,
                    release_count=sequence if self.rod else None, summary=summary,
                    fairlead_tension=number(summary.get(self.force_key), self.force_key))

    def timeline(self):
        if not self.history:
            yield from self.frames()
            return
        for i, row in enumerate(rows(self.paths[self.history])):
            yield self._frame(i, self._key(row), row)

    def clock(self):
        first = last = None
        contiguous = not self.rod and self.history is not None
        count = 0
        for f in self.timeline():
            if last is not None and f["time_s"] < last:
                raise ValueError("结果时间倒序")
            if first is None:
                first = f["time_s"]
            last = f["time_s"]
            contiguous = contiguous and f["step"] == count
            count += 1
        if not count:
            raise ValueError("结果没有有效帧")
        return dict(frame_count=count, range_s=[first, last],
                    all_steps=bool(contiguous and count - 1 == self.summary.get("step_count")))

    def _values(self, row, fields):
        values = {}
        for field in fields:
            key = "tension_N" if self.rod and field == "tension" else field
            if field != "speed":
                values[field] = number(row.get(key), key, required=key in ("x", "y", "z"))
        if "speed" in fields:
            v = [values[k] for k in ("vx", "vy", "vz")]
            values["speed"] = math.hypot(*v) if None not in v else None
        return values

    def frames(self, start_s=None, *, offsets=None, seek=None, first=0):
        # Keep one spatial frame at a time. Never join by time alone: a knot
        # insertion can produce two different geometries at the same time.
        streams = [self._groups(name, offsets, seek[name][first] if seek is not None else None)
                   for name in self.paths]
        for index, parts in enumerate(zip_longest(*streams), first):
            if any(p is None or p[0] != parts[0][0] for p in parts):
                raise ValueError(f"第 {index} 帧缆形、单元与历史记录不匹配")
            key, points = parts[0]
            if start_s is not None and key[0] < start_s:
                continue
            frame = self._frame(index, key, parts[-1][1][0] if self.history else {})
            if "node" in self.columns[self.geometry]:
                points.sort(key=lambda r: integer(r["node"], "node"))
                if any(integer(r["node"], "node") != i for i, r in enumerate(points)):
                    raise ValueError("节点编号重复或不连续")
            frame["points"] = [self._values(r, self.point_fields) for r in points]
            if not self.rod and "node_id" in self.columns[self.geometry]:
                ids = [integer(r.get("node_id"), "node_id") for r in points]
                if len(set(ids)) != len(ids) or any(i > 2147483647 for i in ids):
                    raise ValueError("节点 ID 重复或越界")
                for point, identity in zip(frame["points"], ids):
                    point["node_id"] = identity
            edges = parts[1][1] if self.edges else []
            if self.edges:
                edges.sort(key=lambda r: integer(r.get("edge"), "edge"))
                if len(edges) != len(points) - 1:
                    raise ValueError("单元数量与缆形不匹配")
                for i, r in enumerate(edges):
                    if (integer(r.get("edge"), "edge") != i or integer(r.get("node_i", i), "node_i") != i
                            or integer(r.get("node_j", i+1), "node_j") != i+1):
                        raise ValueError("单元编号或端点与缆形不匹配")
            frame["edges"] = [self._values(r, self.edge_fields) for r in edges]
            if frame["fairlead_tension"] is None:
                first = frame["points"] if self.rod else frame["edges"]
                frame["fairlead_tension"] = first[0].get("tension") if first else None
            yield frame
