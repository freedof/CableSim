const vm = require("node:vm"),
  fs = require("node:fs"),
  path = require("node:path");
const ctx = vm.createContext({structuredClone, atob, TextDecoder});
for (const name of ["case_schema", "case_adapter", "case_validator", "case_fields", "case_checks", "case_preview", "batch_plan"])
  vm.runInContext(fs.readFileSync(path.join(__dirname, name + ".js"), "utf8"), ctx);
const input = JSON.parse(fs.readFileSync(0, "utf8"));
try {
  if (process.argv[2] === "--draft") {
    process.stdout.write(JSON.stringify(ctx.composeDraft(input)));
  } else if (process.argv[2] === "--draft-merge") {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "case_merge.js"),"utf8"),ctx);
    const plan=ctx.draftMergePlan(input.base,input.local,input.server);
    process.stdout.write(JSON.stringify(plan.apply(input.choices)));
  } else if (process.argv[2] === "--draft-card") {
    process.stdout.write(JSON.stringify(ctx.blankCardStep(input.blank, input.card, input.submit)));
  } else if (process.argv[2] === "--draft-form") {
    // Persist a partial form, never its inferred defaults or a half-assembled case.
    const choices = vm.runInContext("blankChoices", ctx);
    const paths = new Set();
    for (const kind of ["horizontal-x", "endpoints","xyz"]) {
      const sample = ctx.inspectBlank({"geometry.initial.kind":kind,"geometry.length_mode":"specified",
        "geometry.rest_mode":"specified",
        "line.added_mass_enabled":true,"environment.water.current.kind":"constant"});
      for (const path of Object.values(sample.groups).flat()) paths.add(path);
    }
    for (const [key, value] of Object.entries(input.blank)) {
      if (!paths.has(key) || key==="geometry.file") throw Error("不支持的草稿字段");
      if (value === null) continue;
      if (key === "line.EA" && typeof value === "object") ctx.checkAxialCurve(value);
      else if (Object.hasOwn(choices,key)) {
        if (typeof value !== (key === "line.added_mass_enabled" ? "boolean" : "string") ||
            !Object.hasOwn(choices[key],value)) throw Error("草稿选项无效");
      } else if (!Number.isFinite(value)) throw Error("草稿参数需要有限数值");
    }
    const line=vm.runInContext("Centerline",ctx);
    const source=input.text==null ? null : line.parse(input.text);
    const {problems,issues,preview,config,endpoint} = ctx.inspectBlank(input.blank,source,line);
    if (source && input.step) throw Error("请在工作台核对外部缆形");
    if (input.step) {
      const model = {values:input.blank, sources:input.sources || {}};
      const {edit,values,next} = ctx.proposedBlankFields(model, input.step, endpoint);
      for (const [key,msg] of Object.entries(ctx.inspectBlank(next).problems))
        if (key in values || !["未填写","请选择"].includes(msg) && key!=="geometry.file")
          throw Error(ctx.blankLabel(key)+"："+msg);
      process.stdout.write(JSON.stringify({blank:next, sources:edit.modeling.sources}));
    } else {
      process.stdout.write(JSON.stringify({valid:!!config,problems,issues,preview,config:input.build?config:undefined}));
    }
  } else if (process.argv[2] === "--material-curve") {
    const curve=ctx.parseAxialCsv(input.text);
    if (Object.hasOwn(input,"sha256")) ctx.verifyAxialCsv(input,curve);
    process.stdout.write(JSON.stringify(curve));
  } else if (process.argv[2] === "--material-definition") {
    ctx.checkMaterialDefinition(input);
    process.stdout.write("true");
  } else if (process.argv[2] === "--material-snapshot") {
    ctx.verifyMaterialSnapshot(input.config,input.material);
    process.stdout.write("true");
  } else if (process.argv[2] === "--material") {
    process.stdout.write(JSON.stringify({line:ctx.solidMaterial(input)}));
  } else if (process.argv[2] === "--centerline") {
    const line = vm.runInContext("Centerline",ctx);
    const source = line.parse(input.text);
    const geometry = line.reproduce(source, input.transform);
    if (input.config) {
      const c = input.config, initial = c.geometry?.initial;
      if (initial?.kind !== "polyline" || initial.rest_mode !== geometry.initial.rest_mode ||
          c.geometry.line_length !== geometry.line_length || c.geometry.ds !== geometry.ds ||
          JSON.stringify(c.boundary?.tow_point?.position ?? [0,0,0]) !== JSON.stringify(input.transform.tow) ||
          JSON.stringify(initial.rest_lengths) !== JSON.stringify(geometry.initial.rest_lengths) ||
          JSON.stringify(initial.positions) !== JSON.stringify(geometry.initial.positions))
        throw Error("工况网格与原始几何或转换参数不一致，请重新导入");
    }
    process.stdout.write(JSON.stringify({points:source.points.length, edges:geometry.initial.positions.length-1}));
  } else if (process.argv[2] === "--mesh-info") {
    ctx.verifyMeshInfo(input.config,input.remesh);
    process.stdout.write("true");
  } else if (process.argv[2] === "--dictionary") {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "parameter_dictionary.js"), "utf8"), ctx);
    process.stdout.write(JSON.stringify(ctx.parameterDictionary()));
  } else if (process.argv[2] === "--templates") {
    const names = vm.runInContext("templateNames", ctx);
    process.stdout.write(JSON.stringify(Object.entries(names).map(([template, name]) => ({template, name}))));
  } else if (process.argv[2] === "--preview" || process.argv[2] === "--draft-model") {
    let config = input.config;
    if (input.template !== undefined) {
      if (!Object.hasOwn(vm.runInContext("templateNames", ctx), input.template)) throw Error("未知工况模板");
      config = ctx.createCase(input.template);
    }
    const result = ctx.previewInput(config, input.changes, input.files);
    if (process.argv[2] === "--draft-model") {
      const unsupported = [];
      const issues = ctx.validateSolverCase(result.config, unsupported);
      if (unsupported.length) {
        const invalid = issues.find(i => i.level === "fail" && unsupported.includes(i.path));
        if (invalid) throw Error(invalid.path + "：" + invalid.message);
        throw Error("模型中包含未登记字段，不能保存为个人草稿");
      }
    }
    result.rules_version = "F21-2.1";
    result.fields = [...ctx.inputParameters(result.config).values()];
    process.stdout.write(JSON.stringify(result));
  } else if (process.argv[2] === "--check") {
    process.stdout.write(JSON.stringify(ctx.inputChecks(input.config, input.files)));
  } else if (process.argv[2] === "--scan") {
    if (input.meshStudy && (ctx.route(input.config)!=="line" || ctx.moving(input.config)
        || ctx.isPolyline(input.config) || input.config.line?.sections || input.remesh?.policy?.breaks?.length))
      throw Error("后台网格对照仅支持定长、均匀划分的直线单元，无分段材料或外部折线");
    const rows=ctx.sweepPlan(input.config,input.axes,input.remesh);
    const bad=rows.find(r=>r.error);
    if (bad) throw Error(bad.name+"："+bad.error);
    if (input.meshStudy) for (const row of rows) {
      const g=ctx.geometryOf(row.config);
      if (g.graded || ctx.isPolyline(row.config) || !Number.isFinite(g.h))
        throw Error("自动重划引入了非均匀网格，请改用人工扫描并核对绑定");
      row.grid={ds_m:row.values[0], actual_m:g.h, segments:g.count, note:row.note};
    }
    process.stdout.write(JSON.stringify(rows));
  } else {
    const errors=ctx.validateSolverCase(input).filter(x=>x.level==="fail");
    if (errors.length) throw Error(errors.map(x=>x.path+"："+x.message).join("\n"));
  }
} catch (e) {
  process.stdout.write(e.message);
  process.exitCode = 1;
}
