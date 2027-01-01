// The server selects a typed operation. Only the originating tab owns the draft and history.
const agentEditor = (() => {
  function review(config, summary, plan, issues = inputChecks(config, state.files), files = state.files) {
    const errors = issues.filter(x => x.level === "fail");
    if (errors.length) throw Error(errors.map(x => x.message).join("；"));
    const changes=inputChanges(state.draft, config, state.files, files);
    if (!changes.length) throw Error("草稿已经是该设置，无需修改。");
    const warnings = issues.map(x => x.message);
    const text = [summary, ...warnings, "仅修改当前草稿，不保存、不启动计算。"].join("\n");
    return {text, c:config, fieldPaths:changes.map(item=>item.path), apply: () => commit(config, files, plan)};
  }

  function schedule(args) {
    const c = structuredClone(state.draft);
    if (route(c) !== "line" || !moving(c) || control(c))
      throw Error("需要已启用给定速度的收放缆工况，不能替换恒张力指令或固定缆长。");
    // A custom table cannot be reconstructed from just its peak speed and duration.
    const basis = state.plan || defaultPlan;
    const original = planSpeed(basis);
    const same = original.speed === speedOf(c) && original.time === val(c, "time.t_end") &&
      !changes(original.fn, get(c, V) || {}).length;
    if (!same && !Object.keys(defaultPlan).every(k => Object.hasOwn(args, k)))
      throw Error("当前速度表与向导参数不匹配。请先在收放缆向导核对，或提供完整时序后再替换。");
    const plan = {...(same ? basis : {}), ...args};
    const a = planSpeed(plan);
    if (!Number.isFinite(a.time) || !a.speed) throw Error("请核对收放速率、行程和时长。");
    applySpeedPlan(c, a);
    const end = commandCurve(c).at(-1);
    for (const key of ["out","back"])
      if (!Number.isFinite(end?.[key]) || Math.abs(end[key] - plan[key]) > 1e-8 * Math.max(1, plan[key]))
        throw Error("速度表积分与指定行程不一致，请核对时间与速率。");
    const lines = Object.entries(planLabels).map(([k, label]) =>
      label + "：" + (same && plan[k] !== basis[k] ? basis[k] + " → " : "") + plan[k]);
    return review(c, [same ? "调整收放时序" : "将替换自定义速度表", ...lines,
      "变速曲线：" + (plan.curve === "smooth" ? "平滑 S 形" : "线性") + "，共 " + a.fn.points.length + " 个时刻",
      "总时长：" + val(state.draft, "time.t_end") + " → " + a.time + " s。外载荷和平台时间不平移。"
    ].join("\n"), plan);
  }

  function diffText(rows) {
    const display = (path,x) => {
      if (x == null) return "未设置";
      if (typeof x === "boolean") return x ? "开启" : "关闭";
      if (Array.isArray(x) && path.startsWith("output.material_bands"))
        return JSON.stringify(x.slice(0,32))+" m"+(x.length>32?"（仅前 32 段）":"");
      if (typeof x === "object") return "组合参数";
      if (path === "model.element") return (names[String(x).replace(/-bilinear$/, "")] || x) +
        (String(x).endsWith("-bilinear") ? "（双线性）" : "");
      return enums[fieldKey(path)]?.[x] || String(x).slice(0, 80);
    };
    return rows.slice(0, 12).map(({path,before,after}) => {
      const band=/^output\.material_bands\[(\d+)\](?:\[([01])\])?$/.exec(path);
      if (band) {
        const bound=band[2]===undefined?"":band[2]==="0"?"下界":"上界";
        return "材料观测区间 "+(Number(band[1])+1)+bound+"："+display(path,before)+" → "+display(path,after)+(bound?" m":"");
      }
      const [label, unit] = info(path);
      const suffix = typeof (after ?? before) === "number" && unit && !["数值","整数"].includes(unit) ? " " + unit : "";
      return label + "：" + display(path,before) + " → " + display(path,after) + suffix;
    }).concat(rows.length > 12 ? ["共 " + rows.length + " 处变更，仅列前 12 处。"] : []).join("\n");
  }

  // A newly added section can appear as one object in the raw diff.
  // Show the actual requested leaf values, including any defaulted siblings.
  function fieldDiff(result) {
    const rows = [];
    function visit({path,before,after}) {
      const group = after ?? before;
      if (group && typeof group === "object" && !Array.isArray(group)) {
        for (const key of Object.keys(group))
          visit({path:path+"."+key,before:before?.[key],after:after?.[key]});
      } else rows.push({path,before,after});
    }
    result.changes.forEach(visit);
    const lines = [];
    for (let i=0;i<rows.length;i+=12) lines.push(diffText(rows.slice(i,i+12)));
    return lines.join("\n");
  }

  function timing(c) {
    const fn = get(c,V);
    if (!fn?.points?.length || fn.kind !== "piecewise-linear") return "其他速度设置";
    const end = commandCurve(c).at(-1);
    return fn.points.length + " 个时刻，放 " + fmt(end.out,6) + " m、收 " + fmt(end.back,6) + " m";
  }

  function historyEdit(action) {
    const back = action === "undo";
    const target = (back ? state.history : state.redo).at(-1);
    const title = back ? "撤销" : "重做";
    if (!target) throw Error("当前没有可" + title + "的草稿编辑。");
    const rows = state.modeling || target.modeling ?
      changes(state.modeling?.values, target.modeling?.values) :
      inputChanges(state.draft, target.draft, state.files, target.files);
    const visible = rows.filter(r => !r.path.startsWith(V + "."));
    if (visible.length !== rows.length)
      visible.unshift({path:"速度表",before:timing(state.draft),after:timing(target.draft)});
    const text = title + "一步，恢复该步的草稿、附件与建模设置，不改已保存版本和结果。\n" +
      (diffText(visible) || "恢复建模编辑状态。");
    return {text, apply: () => act(back ? "undo" : "redo")};
  }

  function switchScreen(target) {
    const result = target === "results";
    if (result === state.result) throw Error("当前已在该视图。");
    const run = state.record;
    if (!state.draft || !run?.run_id || run.run_id !== state.loadedResultMeta?.runId ||
        !state.resultFrames?.length || run.case_id !== state.caseId)
      throw Error("请先打开当前工况及对应的计算结果，不会自动选择其他运行。");
    const text = [result ? "切回已加载的计算结果" : "切回当前建模草稿",
      "草稿版本：" + (state.revision_id || "未保存"),
      "运行：" + run.run_id + "，计算版本：" + (run.revision_id || "历史存档"),
      state.loadedResultMeta.stale ? "注意：该结果不代表当前草稿。" : "结果与当前版本一致。",
      "不丢弃编辑，不加载其他运行，不重新计算。"].join("\n");
    return {text, apply: () => act(result ? "results" : "build")};
  }

  function model(args) {
    const c = state.draft, rows = [];
    const add = (path, value) => rows.push({path, value});
    const rod = args.element === "quadratic-rod";
    const crossing = args.element && rod !== (route(c) !== "line");
    if (crossing) {
      if (route(c) === "dry" || moving(c) || isPolyline(c))
        throw Error("跨路线切换会替换当前几何或收放设置，请另建对照工况。");
      add("route", rod ? "wet" : "line");
    }
    if (args.element && !rod) add("model.element", args.element);
    if (args.integrator) add("model.integrator", args.integrator);
    if (args.mass) add("model.mass_discretization", args.mass === "default" ? "" : args.mass);
    if ("nonlinear" in args) add("model.imex_axial_nonlinear_enabled", args.nonlinear);
    if ("added_mass" in args) add("line.added_mass_enabled", args.added_mass);
    if (args.compression) {
      const dual = args.compression === "bilinear";
      if (dual !== bilinear(c)) add("bilinear", dual ? "yes" : "no");
      if (!dual && !(rod || (!args.element && route(c) !== "line"))) add("model.compression", args.compression);
      else if (args.compression === "linear") throw Error("二次杆不支持该受压选项。");
    }
    if ("compression_ratio" in args) add("model.compression_ratio", args.compression_ratio);
    return fields(rows, "切换单元与物理模型", crossing);
  }

  function seabed(args, grid) {
    const rows = [], c = state.draft;
    const kind = args.kind || sea(c);
    if (kind !== sea(c)) {
      if (kind === "plane" && !("z" in args)) throw Error("请指定平床的高程或水深。");
      rows.push({path:"sea",value:kind});
    }
    if (args.kind === "grid" && !grid)
      return {pickGrid:true, text:"请本人选择海床网格。校验范围后再确认，文件内容不会发送给模型。"};
    let files = state.files;
    const title = ["海床：" + ({none:"无海床",plane:"平坦海床",grid:"网格地形"})[kind]];
    if (grid) {
      const path = bottom + ".grid_path";
      const name = sea(c)==="grid" ? fileName(c,path) : "seabed.txt";
      if (!name || name.includes("..") || /[:\\]|^\//.test(name) || name===fileName(c,M+".csv"))
        throw Error("地形附件名称无效或与运动轨迹冲突。");
      const asset = parseAsset(path, grid.data);
      title.push((files[name] ? "替换" : "绑定") + "附件：" + grid.name + " → " + name + "，" + asset.desc);
      files = {...files,[name]:grid.data};
    }
    if (kind==="none") title.push("将移除海床绑定及法向接触、切向摩擦参数。");
    const paths = {z:bottom+".z", stiffness:"contact.normal.stiffness", damping:"contact.normal.damping",
      friction:F+".enabled", static_coefficient:F+".static_coefficient", dynamic_coefficient:F+".dynamic_coefficient",
      legacy_coefficient:F+".legacy_coefficient", tangential_damping:F+".tangential_damping",
      regularization_velocity:F+".regularization_velocity"};
    for (const [k,path] of Object.entries(paths)) if (k in args) rows.push({path,value:args[k]});
    const result = previewInput(c,rows,files);
    if (kind!=="none" && get(result.config,F+".enabled")) {
      const [s,d] = friction(result.config);
      title.push("有效静摩擦系数 " + s[0] + "（" + s[1] + "），动摩擦系数 " + d[0] + "（" + d[1] + "）。");
    }
    return review(result.config, title.concat(fieldDiff(result)).join("\n"), undefined, result.issues, files);
  }

  function payout(args) {
    const c = state.draft, rows = [], lines = [];
    if (route(c)!=="line") throw Error("当前路线不能通过该工具切换收放模式。");
    const previous = !moving(c) ? "fixed" : control(c) ? "tension" : "speed";
    const mode = args.mode || previous;
    const names = {fixed:"定长",speed:"给定速度",tension:"目标张力"};
    lines.push("收放方式：" + names[previous] + " → " + names[mode]);
    if (mode !== previous) {
      if (mode==="fixed" || previous==="fixed")
        rows.push({path:"topology.kind",value:mode==="fixed"?"fixed-length":"payout-retrieval"});
      if (mode==="tension" || previous==="tension" && mode==="speed")
        rows.push({path:"regulation",value:mode==="tension"?"t":"v"});
      if (mode==="fixed") lines.push("移除收放指令、控制器及节点策略。");
      else if (previous!=="fixed") lines.push("原速度指令或目标张力控制器将被替换。");
      if (mode==="speed" && !("speed" in args)) throw Error("请明确给定速度（m/s），放缆为正，收缆为负。");
    }
    if (mode==="speed" && "speed" in args && get(c,V))
      throw Error("已有速度时间函数，请用收放时序工具，避免把恒速当作倍率表的基准。");
    const keys = {speed:"speed", transport:"material_transport_enabled", bidirectional:"bidirectional_transport_enabled",
      split:"release_split_policy", merge:"retrieval_merge_policy", water_events:"water_collinear_events_enabled",
      substeps:"event_substepping_enabled"};
    for (const [k,name] of Object.entries(keys)) if (k in args) rows.push({path:P+"."+name,value:args[k]});
    for (const k of ["target","kp","ki","period","filter_time","deadband","max_speed","max_acceleration","min_length","max_length"])
      if (k in args) rows.push({path:C+"."+k,value:args[k]});
    if (mode==="tension" && previous!==mode) {
      const missing = ["target","max_speed","max_acceleration","min_length","max_length"].filter(k=>!(k in args))
        .map(k=>info(C+"."+k)[0]);
      if (!args.kp && !args.ki) missing.push("非零比例或积分增益");
      if (missing.length) throw Error("请补充目标张力控制参数：" + missing.join("、"));
      lines.push("张力控制使用双向材料输运。");
    }
    return fields(rows,lines.join("\n"));
  }

  function solver(args) {
    const c=state.draft, r=route(c);
    const output=["history_interval","release_history_window_s","retrieval_history_window_s","trace_nominal_step"];
    const rows=[], notes=["求解与输出 · "+routes[r]];
    const interval=inputParameters(c).has(H) ? H : "time.history_interval";
    if ("max_steps" in args && r==="dry")
      throw Error("无水载二次杆按结束时间和主步长确定步数，不接受总步数上限。");
    if (r!=="dry" && ["max_iterations","max_retry_halvings","raw_tolerance_ms2","relax_reversals",
        "reversal_weight","trace_nominal_step","material_bands"].some(k=>k in args))
      throw Error("当前路线不开放每步迭代、残差、重试、反向松弛或材料与迭代追踪设置。仅无水载二次杆可配置；未切换单元。");
    if ("reversal_weight" in args && !(args.relax_reversals ?? c.time?.relax_reversals))
      throw Error("反向松弛未开启，请先确认是否启用。");
    if ("release_history_window_s" in args || "retrieval_history_window_s" in args) {
      if (r!=="line") throw Error("只有直线单元支持拆合后的加密输出窗口。");
      notes.push("事件窗口只加密事件后的输出。"+(moving(c)?"":"定长工况不会产生拆合事件。"));
    }
    // Apply the switch before its conditional weight, independent of model key order.
    if ("relax_reversals" in args) rows.push({path:"time.relax_reversals",value:args.relax_reversals});
    for (const [key,value] of Object.entries(args)) {
      if (key==="relax_reversals" || key==="material_bands") continue;
      const path=key==="history_interval" ? interval : (output.includes(key)?"output.":"time.")+key;
      rows.push({path,value});
    }
    const result=previewInput(c,rows,state.files);
    if ("material_bands" in args) {
      // The generic scalar field API deliberately excludes tables. Use the manual table setter.
      prepareField(result.config,"output.material_bands",structuredClone(args.material_bands));
      result.issues=inputChecks(result.config,state.files);
      result.changes=inputChanges(c,result.config,state.files,state.files);
      notes.push("替换完整材料观测区间表："+JSON.stringify(args.material_bands)+" m");
    }
    if ("history_interval" in args) notes.push(args.history_interval===0 ?
      "关闭常规等步输出；正值事件窗口仍会触发输出。" : "输出间隔按主步数设置，不是秒。");
    if ("max_steps" in args) notes.push("总步数上限不是每步的迭代上限。");
    return review(result.config, [...notes, ...result.reviews.map(r=>r.title),fieldDiff(result)].join("\n"),
      undefined,result.issues);
  }

  function fields(rows, title, crossing) {
    const result = previewInput(state.draft, rows, state.files);
    if (crossing) {
      const extra = result.changes.filter(x => !x.path.startsWith("model.") &&
        !rows.some(r => r.path === x.path));
      if (extra.length) throw Error("切换路线还会改变其他输入，未应用。请另建对照工况。\n" + diffText(extra));
      if (!bilinear(state.draft) && val(state.draft, "model.compression") === "linear" &&
          !rows.some(r => r.path === "bilinear")) throw Error("切换会丢失原线性受压模型，未应用。");
    }
    return review(result.config, [title, ...result.reviews.map(r => r.title), fieldDiff(result)].join("\n"),
      undefined, result.issues);
  }

  function prepare(tool, args, grid) {
    if (state.busy || document.querySelector("dialog[open]")) throw Error("请先完成当前页面的操作。");
    if (tool === "editor.screen") return switchScreen(args.target);
    if (tool === "editor.history" && !state.result) return historyEdit(args.action);
    if (!state.draft || state.result || state.modeling) throw Error("请先打开完整的建模草稿。");
    if (tool === "editor.schedule") return schedule(args);
    if (tool === "editor.model") return model(args);
    if (tool === "editor.seabed") return seabed(args, grid);
    if (tool === "editor.payout") return payout(args);
    if (tool === "editor.solver") return solver(args);
    if (tool === "editor.defaults") {
      const value = get(defaults, args.field);
      if (!Number.isFinite(value)) throw Error("此项没有可恢复的数值默认值。");
      return fields([{path: args.field, value}], "恢复单个参数的软件默认值");
    }
    throw Error("当前页面不支持此操作。");
  }

  async function execute(edit, check) {
    const {preview, payload} = edit;
    check();
    const checked = await api("agent/editor/preview", {...payload, selection: preview.recheck});
    check();
    if (checked.tool !== preview.tool || checked.recheck ||
        JSON.stringify(checked.arguments) !== JSON.stringify(preview.arguments))
      throw Error("操作校验未通过，请重新预览。");
    const current = prepare(checked.tool, checked.arguments, edit.grid);
    if (current.text !== edit.text) throw Error("预览已变化，请重新确认。");
    await current.apply();
  }
  return {prepare, execute, diffText};
})();
