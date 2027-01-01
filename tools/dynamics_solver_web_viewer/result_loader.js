
function numeric(row, key, optional = false) {
  if (row?.[key]?.trim() && Number.isFinite(+row[key])) return +row[key];
  if (optional && !row?.[key]?.trim()) return null;
  throw Error("输出缺少有效的 " + key + "，时刻 " + (row?.time_s ?? row?.time ?? "未知"));
}
const nodeColumns = ["node", "node_id", "s", "material", "vx", "vy", "vz", "curvature", "bending_force",
  "contact_force", "contact_normal_force", "contact_friction_force", "contact_penetration",
  "contact_sticking", "contact_slipping", "moment_Nm", "axial_force_N",
  "contact_tangent_speed", "contact_tangent_drive_force", "contact_friction_utilization",
  "bending_fx", "bending_fy", "bending_fz", "contact_fx", "contact_fy", "contact_fz",
  "contact_friction_fx", "contact_friction_fy", "contact_friction_fz"];
const edgeColumns = ["edge", "node_i", "node_j", "s_mid", "x_mid", "y_mid", "z_mid",
  "length", "rest_length", "strain", "axial_force_N"];
function readColumns(row, keys) {
  const data = {};
  for (const k of keys) if (k in row) data[k] = numeric(row, k, true);
  return data;
}
function readFrames(geometry, edges, history, rod = false, finalTime = null, requireSummary = false) {
  const key = (r) => (rod ? r.time_s + "|" + (r.release_count ?? 0) : r.step + "|" + r.time);
  const frames = new Map();
  for (const row of parseCsv(geometry)) {
    for (const key of ["node", "release_count", "step"])
      if (key in row) numeric(row, key);
    const k = key(row),
      f = frames.get(k) || {
        time: finalTime ?? numeric(row, rod ? "time_s" : "time"),
        rod,
        nodes: [],
        edges: [],
        fairlead: null,
        max: null,
        mean: null,
        releases: row.release_count,
      };
    const point = readColumns(row, nodeColumns);
    point.x = numeric(row, "x");
    point.y = numeric(row, "y");
    point.z = numeric(row, "z");
    if ([point.vx, point.vy, point.vz].every(Number.isFinite))
      point.speed = Math.hypot(point.vx, point.vy, point.vz);
    if (rod) {
      point.tension = numeric(row, "tension_N", true);
      if (!f.nodes.length) f.fairlead = point.tension;
    }
    f.nodes.push(point);
    frames.set(k, f);
  }
  // Histories number a single open chain from the fairlead. The terminal line.csv
  // has no node column and uses this same order.
  for (const f of frames.values()) {
    if ("node_id" in f.nodes[0]) {
      const ids = f.nodes.map(n => n.node_id);
      if (new Set(ids).size !== ids.length || ids.some(id => !Number.isInteger(id) || id < 0 || id > 2147483647))
        throw Error("节点 ID 重复或无效，时刻 " + f.time);
    }
    if (f.nodes[0].node == null) continue;
    f.nodes.sort((a,b) => a.node - b.node);
    if (f.nodes.some((n,i) => n.node !== i)) throw Error("节点编号重复或不连续，时刻 " + f.time);
  }
  for (const row of parseCsv(edges)) {
    for (const key of ["edge", "node_i", "node_j", "step", "time"])
      if (key in row) numeric(row, key);
    const f = frames.get(key(row));
    if (!f) throw Error("边与节点历史时刻不匹配");
    const t = numeric(row, "tension", true);
    const edge = readColumns(row, edgeColumns);
    edge.tension = t;
    const i = edge.node_i ?? edge.edge ?? f.edges.length;
    const explicit = edge.node_i != null || edge.node_j != null;
    const mismatch = explicit && (edge.node_i !== i || edge.node_j !== i+1 || edge.node_j >= f.nodes.length);
    if (!Number.isInteger(i) || i < 0 || mismatch || f.edges[i] || (edge.edge != null && edge.edge !== i))
      throw Error("单元编号或端点与缆形不匹配，时刻 " + f.time);
    if (i + 1 < f.nodes.length) f.edges[i] = edge;
    if (t != null) f.max = f.max == null ? t : Math.max(f.max, t);
    if (i === 0) f.fairlead = t;
  }
  let lastCount;
  const unmatched = requireSummary ? new Set(frames.keys()) : null;
  for (const row of parseCsv(history)) {
    for (const key of ["max_speed", "min_tension", "max_tension"]) if (key in row) numeric(row, key);
    const f = frames.get(key(row));
    if (unmatched && !unmatched.delete(key(row))) throw Error("旧结果的摘要与轨迹帧不匹配");
    if (!f) continue;
    const n = numeric(row, rod ? "fairlead_tension_N" : "fairlead_tension", true);
    if (n != null) f.fairlead = n;
    f.mean = numeric(row, "first_span_mean_tension_N", true);
    if (rod) {
      f.rodState = readColumns(row, ["spans","px","py","pz","kinetic_J","axial_J","bending_J"]);
    } else {
      f.topology = [row.topology_event_count, row.payout_node_release_count,
        row.payout_node_retrieval_count].join("|");
      f.payoutSpeed = numeric(row,"payout_speed",true);
      f.eventCount = numeric(row,"topology_event_count",true);
      f.released = numeric(row,"payout_node_release_count",true);
      f.retrieved = numeric(row,"payout_node_retrieval_count",true);
      // Diagnostic columns repeat the most recent event until the counter advances.
      if (f.eventCount > 0 && f.eventCount !== lastCount) {
        f.eventData = readColumns(row, [
          "last_topology_event_kind","topology_event_time",
          "release_parent_tension","release_near_tension","release_far_tension",
          "retrieval_near_tension","retrieval_far_tension","retrieval_merged_tension",
          "topology_event_material_momentum_jump","topology_event_water_momentum_jump",
          "topology_event_material_kinetic_energy_jump","topology_event_water_kinetic_energy_jump",
          "topology_event_elastic_energy_jump","event_bending_energy_jump_J"
        ]);
      }
      lastCount = f.eventCount;
    }
  }
  if (unmatched?.size) throw Error("旧结果缺少对应的摘要帧");
  if (!frames.size) throw Error("没有可读取的缆形帧");
  let previous;
  for (const f of frames.values()) {
    if (f.nodes.length > 1 && f.edges.length === f.nodes.length - 1) {
      let total = 0;
      for (const e of f.edges) {
        if (e?.rest_length == null) { total = null; break; }
        total += e.rest_length;
      }
      if (total != null) f.referenceLength = total;
    }
    // A frame-local index must not survive insertion/deletion, even if a seek
    // skips over a complete payout and retrieval cycle.
    const changed = previous && (f.nodes.length !== previous.nodes.length ||
      f.releases !== previous.releases || f.topology !== previous.topology);
    f.epoch = (previous?.epoch ?? 0) + (changed ? 1 : 0);
    previous = f;
  }
  return [...frames.values()];
}
// Old, unversioned folders have a manifest, not a run or an input revision.
async function readArchive(caseId, items) {
  const ids = new Map();
  for (const item of items) {
    if (item.case_id !== caseId || item.kind !== "legacy" || item.run_id ||
        !item.file_id || item.batch_id !== items[0].batch_id || ids.has(item.relative_name))
      throw Error("旧工况与归档清单不匹配");
    const name = item.relative_name;
    if ((item.origin === "direct_output" && name.startsWith("output/")) ||
        (item.origin === "direct_log" && name === "run.log") ||
        (item.origin === "legacy_input" && name === "input/case.json"))
      ids.set(name, item.file_id);
  }
  const files = [...ids.keys()].filter(n => n.startsWith("output/")).map(n => n.slice(7));
  const log = ids.has("run.log") ? await WorkbenchClient.loadArchiveText(ids.get("run.log")) : "";
  const failure = log.match(/^\s*error\s*:.+$/im)?.[0].trim();
  const ready = !failure && ids.has("input/case.json") &&
    ["nodes_history.csv", "edges_history.csv", "summary_history.csv", "summary.json"].every(n => files.includes(n));
  return {case_id:caseId, run_id:null, revision_id:null, status:"archived", files, log,
    archive:{ids, ready, failure}};
}

async function readArchiveFrames(run) {
  if (!run.archive.ready) throw Error("缺少完整的历史轨迹");
  const read = name => WorkbenchClient.loadArchiveText(run.archive.ids.get(name)).then(JSON.parse);
  const [config, summary] = await Promise.all([read("input/case.json"), read("output/summary.json")]);
  run.config = config;
  const frames = await loadCsvFrames(run);
  if (frames.some((f,i) => f.nodes.length < 2 || f.nodes.length !== f.edges.length + 1 ||
      f.nodes.some((_,j) => j > 0 && !f.edges[j-1]) || (i && f.time < frames[i-1].time)) ||
      !Number.isFinite(summary.final_time) ||
      Math.abs(frames.at(-1).time - summary.final_time) > 1e-5 * Math.max(1, summary.final_time))
    throw Error("旧结果的节点、单元或末帧时间不一致，无法回放");
  return frames;
}

// Legacy file-only runs and the independent CSV parity test.
async function loadCsvFrames(run) {
  const read = (name) =>
    !run.files.includes(name) ? "" : run.archive
      ? WorkbenchClient.loadArchiveText(run.archive.ids.get("output/" + name))
      : WorkbenchClient.loadOutputText(run.case_id, run.run_id, name);
  const rod = run.files.includes("shape.csv"),
    last = !rod && !run.files.includes("nodes_history.csv");
  if (last && !run.files.includes("line.csv")) throw Error("无可识别的轨迹文件");
  const [geometry, edges, history] = await Promise.all(
    rod
      ? [read("shape.csv"), "", read("rod_history.csv")]
      : last
        ? [read("line.csv"), read("edges.csv"), ""]
        : [read("nodes_history.csv"), read("edges_history.csv"), read("summary_history.csv")],
  );
  const time = last ? JSON.parse(await read("summary.json")).final_time : null;
  const frames = readFrames(geometry, edges, history, rod, time, !!run.archive);
  attachPlatformFrames(frames, run.config);
  if (run.config && sea(run.config) === "plane") {
    const limit = Math.max(0.05, val(run.config, "line.diameter"));
    const floor = run.config.environment.seabed.z;
    if (Number.isFinite(floor) && frames.at(-1).nodes.some((n) => floor - n.z > limit)) {
      const warning = "末帧穿透平床超过 " + limit + " m";
      if (!run.archive) throw Error(warning + "，暂停播放，请检查运行文件");
      run.archive.warning = warning;
    }
  }
  return frames;
}
