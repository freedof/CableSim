// Only public templates go through preview. Branch probes locate conditional widgets;
// they are not runnable examples and never supply defaults.
function parameterDictionary() {
  const locations = new Map(), templates = {};
  function inspect(c) {
    const parameters = inputParameters(c);
    for (const [panel, groups] of Object.entries(inputGroups(c))) {
      for (const {title, items} of groups) for (const item of items) {
        if (!item.path) continue;
        const key = item.path.replace(/\.\d+(?=\.|$)/g, "[]");
        const field = parameters.get(item.path);
        locations.set(key, {
          location: [panels[panel][0], title, item.label || info(key)[0]],
          type: field?.type, editable: !!field,
        });
      }
    }
  }
  for (const name of Object.keys(templateNames)) {
    const result = previewInput(createCase(name), [], {});
    if (!result.valid) throw Error("模板未通过契约预览");
    inspect(result.config);
    templates[name] = route(result.config);
  }
  function probe(template, values) {
    const c = createCase(template);
    for (const [key, value] of Object.entries(values)) put(c, key, value);
    inspect(c);
  }
  for (const kind of ["constant-velocity", "sinusoidal", "csv"]) {
    probe("fixed", {[M]: {kind}});
  }
  probe("fixed", {"environment.seabed": {enabled: true, grid_path: "grid.txt"},
    [F]: {enabled: true}, "tow_connection.kind": "applied-bending-moment",
    "model.consistent_mass_enabled": true, "output.history_interval": undefined, "time.history_interval": 1});
  probe("line", {[C]: {enabled: true}, [A]: {enabled: true}, [W]: {enabled: true},
    "model.element": "der-axial-bending", [P + ".water_bent_release_enabled"]: true});
  probe("dry", {"time.relax_reversals": true});
  probe("fixed", {"initialization.mode":"static"});
  probe("fixed", {"environment.seabed":{enabled:true,z:-5},
    "contact.normal":{basis:"per-reference-length",stiffness_per_length:12000}});
  // These dialogs edit a group atomically; they are not scalar input fields.
  for (const [panel, title, keys] of [
    ["geometry", "外部折线", ["geometry.initial.rest_mode", "geometry.initial.rest_lengths"]],
    ["material", "沿缆分段", ["line.materials", "line.sections"]],
  ]) {
    for (const key of keys) locations.set(key, {
      location:[panels[panel][0], title, info(key)[0]],
      type:key.endsWith(".rest_mode") ? "enum" : "table", editable:false,
    });
  }
  const clocks = Object.keys(fields).filter(k => k.endsWith("time_function"));
  for (const kind of [...Object.keys(kinds), "constant_scale"]) {
    const fn = kind === "constant_scale" ? {kind: "constant", constant_scale: 1} : {kind};
    const loads = Object.fromEntries(Object.keys(loadNames).map(k => [k, [{time_function: fn}]]));
    probe("line", {[V]: fn, loads: kind === "piecewise-linear" ? {} : loads});
  }
  const controls = {
    "boundary.kind": M + ".kind", "boundary.tow_point.velocity": M + ".velocity",
    "environment.seabed.enabled": "sea", [C + ".enabled"]: "regulation",
  };
  const rows = [];
  for (const [key, [label, unit, applies, rule]] of Object.entries(fields)) {
    const paths = key.startsWith("T.") ? clocks.filter(k => key !== "T.points" || k === V)
      .map(k => k + key.slice(1)) : [key];
    for (const path of paths) {
      const clock = clocks.find(k => path === k || path.startsWith(k + "."));
      const scope = clock ? [...applies].filter(s => fields[clock][2].includes(s)).join("") : applies;
      const group = path.split(".samples[]")[0];
      const ui = locations.get(controls[path] || path) || locations.get(clock + ".kind")
        || locations.get(group + ".samples");
      if (!ui) throw Error("缺少字段定位：" + path);
      const type = clocks.includes(path) ? "function" : unit === "文件选择" ? "attachment"
        : path === "output.directory" ? "string" : unit.includes("表") || key === "T.points" ? "table"
        : path in controls ? (unit === "开关" ? "boolean" : unit === "选项" ? "enum" : "vector3")
        : ui.type || (unit.startsWith("三维") ? "vector3" : "number");
      const editor = path === "output.directory" ? "export" : path in controls ? "indirect"
        : !ui.editable || type === "function" ? "special" : "field";
      const choices = key === "T.kind" ? Object.keys(kinds).filter(k => clock === V || k !== "piecewise-linear")
        : key === "model.element" ? Object.keys(names)
        : key === "topology.kind" ? ["fixed-length", "payout-retrieval"] : Object.keys(enums[key] || {});
      rows.push({path, key, label, type, unit, rule, editor, location: ui.location,
        routes: Object.keys(routes).filter((_, i) => scope.includes("直湿干"[i])), choices});
    }
  }
  return {rows, templates, routes, declared: Object.keys(fields).length};
}
