const $ = (id) => document.getElementById(id);
const el = new Proxy({}, { get: (_, k) => $(k) });
const number = (k) => Number($(k).value);
const esc = (s) =>
  String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll('"', "&quot;");
const icon = (k) => '<i data-lucide="' + k + '"></i>';
function icons() {
  for (const i of document.querySelectorAll("i[data-lucide]")) {
    i.dataset.lucide = i.dataset.lucide.replace(/([a-z0-9])([A-Z])/g, "$1-$2").toLowerCase();
    const b = i.closest("button[title]");
    if (b && !b.textContent.trim()) b.setAttribute("aria-label", b.title);
  }
  WorkbenchLib.createIcons({ icons: WorkbenchLib });
}
function btn(a, label, img = "", cls = "") {
  return (
    '<button class="' +
    cls +
    '" data-do="' +
    esc(a) +
    '">' +
    (img ? icon(img) : "") +
    esc(label) +
    "</button>"
  );
}
function options(items, sel) {
  return Object.entries(items)
    .map(
      ([k, v]) =>
        '<option value="' +
        esc(k) +
        '" ' +
        (k === String(sel) ? "selected" : "") +
        ">" +
        esc(v) +
        "</option>",
    )
    .join("");
}
function block(title, content) {
  return "<fieldset><h4>" + title + "</h4>" + content + "</fieldset>";
}
function note(s) {
  return '<div class="note">' + s + "</div>";
}
function summary(rows) {
  return (
    '<div class="summary">' +
    Object.entries(rows)
      .map(([a, b]) => "<div><span>" + esc(a) + "</span><strong>" + esc(b) + "</strong></div>")
      .join("") +
    "</div>"
  );
}
function timeStepPanel(c, a=timeStepAdvice(c)) {
  if (!a) return "";
  const fmt = x => Number(x.toPrecision(5)), count = x => x.toLocaleString("zh-CN");
  const wave = a.candidates.find(x=>x.label==="轴向波");
  const cap = c?.time?.max_steps;
  const size = a.steps>2147483647 ? "超出步数范围，先核对单位与计算时长。" :
    cap>0 && cap<a.steps ? "试算需要增加或清空最大步数。" : "";
  const volume = a.frames>=100000 ? "按当前输出间隔，试算约 "+count(a.frames)+" 帧，可先缩短试算时长。" : "";
  const limits = a.candidates.map(x=>"<li>"+esc(x.label+(x.name?" · "+x.name:""))+"："+fmt(x.seconds)+
    " s"+(x.h?"（网格 "+fmt(x.h)+" m）":"")+"</li>").join("");
  return '<section class="stepAdvice" data-step-advice>'+
    '<div class="stepTitle">时间步建议 · 依据'+a.reason+'</div>'+
    (a.coarse ? '<div class="stepRisk">当前步长是建议值的 '+count(fmt(a.ratio))+' 倍，可能失真或发散。</div>' : "")+
    summary({"建议时间步":a.recommended+" s","减半复核":a.half+" s",
      ...(a.steps ? {"试算最少步数":count(a.steps)} : {}),
      ...(a.currentSteps ? {"当前预计步数":count(a.currentSteps)} : {})})+
    (size || volume ? '<div class="stepRisk">'+size+volume+'</div>' : "")+
    '<details><summary>估算依据与适用范围</summary><ul>'+limits+'</ul>'+
    (wave.curve?"曲线最大斜率":"轴向刚度")+" "+fmt(wave.stiffness)+" N，结构线密度 "+fmt(wave.mass)+
    " kg/m。轴向波速约 "+fmt(wave.waveSpeed)+" m/s，取单元传播时间的 "+fmt(wave.factor)+" 倍。"+
    "取较短时间尺度，向下分档。用于观察瞬态峰值，不是稳定上限或精度保证。未计附加质量、接触冲击和实际相对流速。"+
    "比较两档峰值与峰时，输出间隔过大会漏掉短时峰值。"+
    '</details></section>';
}
function tableText(a) {
  return Array.isArray(a)
    ? a
        .map((b) =>
          Array.isArray(b)
            ? b.join(", ")
            : typeof b === "object"
              ? [b.time, ...(b.position || []), ...(b.rpy_rad || [])].join(", ")
              : b,
        )
        .join("\n")
    : "";
}
function tableRows(text, k) {
  if (text.trim().startsWith("[")) return JSON.parse(text);
  const rows = text.trim()
    ? text
        .trim()
        .split(/\n/)
        .map((l, i) => {
          if (/,\s*,|^\s*,|,\s*$/.test(l)) throw Error("第 " + (i + 1) + " 行有空值");
          const a = l
            .trim()
            .split(/[,\s]+/)
            .map(Number);
          if (a.some((x) => !Number.isFinite(x))) throw Error("第 " + (i + 1) + " 行应为数字");
          return a;
        })
    : [];
  if (k.endsWith(".samples"))
    return rows.map((a) => ({ time: a[0], position: a.slice(1, 4), rpy_rad: a.slice(4) }));
  return k === "geometry.material_knots" ? rows.flat() : rows;
}
function panelFor(k) {
  if (k.includes("time_function") && !k.startsWith("loads.")) return "payout";
  if (/^geometry/.test(k)) return "geometry";
  if (/^line\.(C|added)|^environment.water/.test(k)) return "water";
  if (/^line/.test(k)) return "material";
  if (/^boundary|^tow_connection/.test(k)) return "boundary";
  if (/^contact|^environment/.test(k)) return "seabed";
  if (/^topology/.test(k)) return "payout";
  if (/^loads/.test(k)) return "loads";
  return /^model/.test(k) ? "model" : "time";
}
function speedSchedule(c, attrs, rows) {
  const raw = "<textarea " + attrs + ' spellcheck="false">' + esc(tableText(rows)) + "</textarea>";
  if (
    !Array.isArray(rows) ||
    !rows.every((a) => Array.isArray(a) && a.length === 2 && a.every(Number.isFinite))
  )
    return raw;
  const body = rows
    .map(([time, scale]) => {
      const speed = speedOf(c) * scale;
      const css = speed > 0 ? "pay" : speed < 0 ? "retrieve" : "";
      return (
        "<tr><td>" +
        time +
        "</td><td>" +
        scale +
        '</td><td class="' +
        css +
        '">' +
        fmt(speed, 7) +
        "</td></tr>"
      );
    })
    .join("");
  return (
    '<div class="schedule"><div class="speeds"><table><thead><tr><th>时间 (s)</th><th>倍率</th><th>速度 (m/s)</th></tr></thead><tbody>' +
    body +
    "</tbody></table></div>" +
    "<details><summary>" +
    icon("Pencil") +
    "批量编辑时间和倍率</summary>" +
    raw +
    "</details></div>"
  );
}
function field(c, k, opts = {}) {
  const [label, type, , description] = info(k),
    value = opts.explicit ? get(c,k) : val(c, k, opts.fallback),
    key = fieldKey(k);
  const attrs =
    (opts.guide ? ' data-guide="' : ' data-path="') +
    k +
    '" ' +
    (!opts.guide && opts.id ? 'id="' + opts.id + '" ' : "") +
    'aria-label="' +
    esc(opts.label || label) +
    '" ';
  const select = opts.options || enums[key];
  let control;
  if (select) {
    const choices = { ...select },
      s = opts.selected ?? value ?? "";
    if (!Object.hasOwn(choices, s)) choices[s] = s || (opts.explicit ? "请选择" : "按默认值");
    control =
      "<select " + attrs + ' class="' + (opts.wide ? "wide" : "") + '">' + options(choices, s) + "</select>";
  } else if (type === "开关" || type === "兼容") {
    control = '<input type="checkbox" ' + attrs + (value ? "checked" : "") + ">";
  } else if (type.startsWith("三维 ")) {
    control =
      '<div class="vec">' +
      vec0
        .map(
          (_, i) =>
            '<div class="unit"><small>' +
            "XYZ"[i] +
            '</small><input type="number" step="any" ' +
            attrs +
            ' data-index="' +
            i +
            '" ' +
            (!opts.guide && k === water + ".velocity" ? 'id="current' + "XYZ"[i] + '"' : "") +
            ' value="' +
            esc(value?.[i]) +
            '" placeholder="0"><span>' +
            type.slice(3) +
            "</span></div>",
        )
        .join("") +
      "</div>";
  } else if (k === V + ".points") {
    control = speedSchedule(c, attrs, value);
  } else if (type.includes("表") || opts.table) {
    control = "<textarea " + attrs + ' spellcheck="false">' + esc(tableText(value)) + "</textarea>";
  } else if (type === "文件选择") {
    control = btn("file:" + k, "绑定文件", "Upload", "border") + note(esc(value || "未绑定"));
  } else if (k === "output.directory") control = note(esc(value || "服务分配"));
  else
    control =
      '<div class="unit"><input type="number" step="any" ' +
      attrs +
      ' value="' +
      esc(value) +
      '" placeholder="'+(opts.explicit?"必填":"省略")+'"><span>' +
      (/^(数值|整数)$/.test(type) ? "" : type) +
      "</span></div>";
  return (
    '<div class="line" title="' +
    esc(k + " · " + description) +
    '"><label>' +
    esc(opts.label || label) +
    "</label>" +
    control +
    "</div>"
  );
}
function towPositionLabel(c) {
  if (route(c)!=="line" || ["csv","platform-pose"].includes(motion(c))) return "";
  return motion(c)==="sinusoidal" ? "拖点基准位置（全局）" : "拖点初始位置（全局）";
}
function endCoordinates(start,end,showStart) {
  const xyz = p => "(" + p.map(lineNumber).join(", ") + ") m";
  return summary({...(showStart?{"拖点初始位置":xyz(start)}:{}),"末端初始位置":xyz(end)});
}
function tipAdjustment(c,guide=false) {
  const path=G+".tip_offset", active=get(c,path,vec0)?.some(v=>v!==0);
  return '<details class="tipAdjustment"'+(active && guide?" open":"")+'><summary>高级 · 末端偏移'+
    (active?"（已设置）":"")+'</summary>'+
    field(c,path,{guide,fallback:vec0})+
    note("拖点不动，沿缆逐渐增加偏移，可能产生初始应变。")+'</details>';
}
function supportsEndpointEdit(c) {
  return route(c)==="line" && !isPolyline(c) && ["fixed","constant-velocity"].includes(motion(c));
}
function editEndpoints() {
  const c=state.draft, stamp=draftEpoch;
  if (!c || !supportsEndpointEdit(c) || state.result || state.busy) return;
  const mesh=initialPositions(c,state.files), start=mesh.at(0), end=mesh.at(mesh.count);
  const length=geometryOf(c).length;
  const auto=Math.abs(Math.hypot(...end.map((x,i)=>x-start[i]))-length)<=1e-12*length;
  const coords=(title,id,values)=>'<h4>'+title+'（全局）</h4><div class="vec">'+
    values.map((v,i)=>'<label class="unit"><small>'+"XYZ"[i]+'</small><input type="number" step="any" '+
      'aria-label="'+title+" "+"XYZ"[i]+'" data-endpoint="'+id+'" value="'+v+'"><span>m</span></label>').join("")+'</div>';
  dialog("指定两端坐标",coords("拖点初始位置","start",start)+coords("末端初始位置","end",end)+
    '<div class="line"><label for="endLengthMode">缆长设置</label><select id="endLengthMode">'+
    options(blankChoices[lengthMode],auto?"auto":"specified")+'</select></div>'+
    '<div class="line" id="endLengthRow"><label for="endLength">标称缆长</label><div class="unit">'+
    '<input id="endLength" type="number" step="any" value="'+length+'"><span>m</span></div></div>'+
    '<div id="endpointAudit" aria-live="polite"></div><div class="actions">'+btn("close","取消")+
    '<button class="primary" id="endApply">应用到草稿</button></div>');
  function read() {
    const vector=id=>Array.from($("body").querySelectorAll('[data-endpoint="'+id+'"]'),x=>x.valueAsNumber);
    const from=vector("start"),to=vector("end"),mode=$("endLengthMode").value;
    $("endLengthRow").hidden=mode==="auto";
    const line=endpointLine(from,to,mode,$("endLength").valueAsNumber,val(c,"geometry.ds"));
    const resize=line.preview && Math.abs(line.length-length)>length*1e-12;
    const conflict=resize && (c.line.sections || meshPointLoads(c).length || moving(c) || enabled(c,A));
    $("endpointAudit").innerHTML=endpointMetrics(line)+
      (conflict?note("改变标称缆长会影响网格或绑定。请保留原长，或先单独核对网格、载荷与收放设置。"):"");
    $("endApply").disabled=!line.preview || !!conflict;
    return {from,line,resize};
  }
  $("body").oninput=read;
  $("endApply").onclick=()=>{
    const {from,line,resize}=read();
    if ($("endApply").disabled || stamp!==draftEpoch || state.busy || state.result) return;
    const next=structuredClone(c);
    put(next,"boundary.tow_point.position",from);
    next.geometry.initial=line.initial;
    if (resize) next.geometry.line_length=line.length;
    closeDialog();
    commit(next);
  };
  read();
}
function editorGroups(c) {
  const geo = geometryOf(c), g = geo.graded, line = route(c) === "line", dry = route(c) === "dry";
  const metrics = isPolyline(c) ? {
    初始缆形:"外部折线 · 固定网格", 初始节点:(geo.count+1) + " 个", 单元数量:geo.count + " 条",
    原长分配:enums["geometry.initial.rest_mode"][c.geometry.initial.rest_mode],
    材料总长:fmt(geo.length, 7) + " m", 网格折线长:fmt(geo.meshLength, 7) + " m",
    最短单元:fmt(geo.min, 7) + " m", 最长单元:fmt(geo.max, 7) + " m",
  } : g
    ? { 初始节点: geo.count ? geo.count + 1 + " 个" : "待检查", 首边长度: fmt(geo.first, 6) + " m", 远端间距: fmt(geo.h, 6) + " m" }
    : line
      ? { 初始节点: geo.count + 1 + " 个", 单元数量: geo.count + " 条", 实际间距: fmt(geo.h, 6) + " m" }
      : { 材料跨数: geo.count, "分界 / 控制点": geo.count + 1 + " / " + (geo.count + 2) };

  const annotations = {
    polylineTow: () => summary({全局坐标:c.geometry.initial.positions[0].join(", ")+" m"}),
    greville: () => note("Greville 采样：分界数 K，位置和速度各 K+1 行。"),
    mesh: () => (isPolyline(c) ? summary(metrics) : '<div class="meshStats">' + summary(metrics) + "</div>") +
      (canRemesh(c) ? btn("remesh","重划网格与载荷绑定","Grid3x3","border") : "") +
      (!isPolyline(c) && state.geometryLibrary && canRemesh(c) ? btn("geometryLibrary","工程几何库","Library","border") : "") +
      (isPolyline(c) ? geometryPanel() : line ? btn("panel:payout", g ? "渐变网格设置" : "收放与局部加密", "Settings2", "go") : ""),
    sections: () => materialPanel(c),
    overview: () => Array.isArray(c.line?.sections) ? summary({单元:names[base(c)],材料区间:c.line.sections.length+" 段"}) : summary({
      单元: names[base(c)], 轴向材料: isAxialCurve(c.line?.EA)?axialLabel(c.line.EA):fmt(val(c, "line.EA")) + " N",
      ...(!dry ? {单位湿重: fmt(val(c, "line.wet_weight_per_length")) + " N/m"} : {}),
    }),
    stiffness: () => note("EA 决定拉伸刚度，EI 仅在弯曲 DER 和二次杆中参与弯曲。"),
    legacyMass: () => btn("omit:model.consistent_mass_enabled", "移除旧字段"),
    wet: () => note("静水、固定长度，仅支持末端节点力。"),
    pose: () => note("时间 s, X, Y, Z, 横摇, 纵摇, 艏摇 (rad)"),
    asset: k => note(assetText(c, k)),
    friction: () => {
      const fr = friction(c);
      return summary({有效静摩擦: fr[0].join(" · "), 有效动摩擦: fr[1].join(" · ")});
    },
    plan: () => btn("plan", "编辑收放时序", "Settings2", "border"),
    control: () => note("目标张力控制已自动启用双向材料输运。"),
    transport: () => summary({
      "实际首边（估算）": fmt(geo.first) + " m", 最短首边: fmt(geo.min) + " m", 初始在水长: fmt(geo.length) + " m",
    }),
    substep: () => note("材料输运、残差平滑或应变率映射开启时，求解器会自动启用子步。"),
    remove: ({k, i}) => '<div class="item"><span>第 ' + (i + 1) + " 项</span>" +
      btn("remove:" + k, "移除", "Trash2") + "</div>",
    tip: k => geo.count ? btn("tip:" + k, "选末端 #" + geo.count) + bindingLabel(k,c) : "",
    material: a => materialLabel(c, a),
    add: ({path, title}) => btn("add:" + path, "添加" + title, "Plus", "accent"),
    steps: () => timeStepPanel(c) || note("请核对材料、网格和时间参数"),
  };
  // All panels share the DOM. Mount the tow vector once so error focus finds the visible inputs.
  const positionInGeometry=state.panel==="geometry" && line && !isPolyline(c);
  const renderItem = item => {
    if (item.slot) return annotations[item.slot](item.data);
    if (item.path===G+".kind" && supportsEndpointEdit(c)) {
      const custom=get(c,G+".tip_offset",vec0).some(v=>v!==0);
      return field(c,item.path,{...item,options:{...enums[item.path],endpoints:"指定两端坐标"},
        selected:custom?"endpoints":val(c,item.path)})+
        (custom?btn("endpoints","编辑两端坐标","MoveDiagonal","border"):"");
    }
    if (item.path===G+".tip_offset") {
      if (!positionInGeometry) return tipAdjustment(c);
      const label=towPositionLabel(c);
      let ends="";
      try {
        const points=initialPositions(c,state.files);
        ends=endCoordinates(points.at(0),points.at(points.count),!label || motion(c)==="sinusoidal");
      } catch { /* Incomplete mesh or motion: the input checks report the missing data. */ }
      return (label?field(c,"boundary.tow_point.position",{label,fallback:vec0}):"")+ends+tipAdjustment(c);
    }
    if (item.path==="boundary.tow_point.position")
      return positionInGeometry?"":field(c,item.path,{...item,label:towPositionLabel(c)});
    return field(c,item.path,item);
  };
  const groups = {};
  for (const [key, sections] of Object.entries(inputGroups(c))) {
    if (key==="material") {
      const items=sections.flatMap(section=>section.items);
      const controls=new Map(items.filter(x=>x.path).map(x=>[x.path,x]));
      const form=MaterialEditor.html(c,state.materialRecipe,k=>controls.has(k)?renderItem(controls.get(k)):"");
      groups[key]=block("材料定义",form)+items.filter(x=>x.slot==="sections").map(x=>block("沿缆分段",renderItem(x))).join("");
      continue;
    }
    groups[key] = sections.map(({title, items}) => block(title, items.map(renderItem).join("") +
      (items.some(i=>i.path==="initialization.mode") ? EquilibriumView.panel(c) : ""))).join("");
  }
  if (state.materialRecipe && groups.water) groups.water=note("实心圆换算 · 修改水密度将同步更新每米湿重。")+groups.water;
  return groups;
}

function materialLabel(c, a) {
  const origin = (a.s0 + a.s1) / 2;
  if (a.reference !== "material" || !moving(c) || control(c))
    return note("区间中心距口（初始）：" + fmt(origin) + " m");
  try {
    const data = commandCurve(c);
    return note(
      "放至最长时中心距口：" +
        fmt(origin + data.reduce((v, r) => Math.max(v, r.length - data[0].length), 0)) +
        " m（按指令估算）",
    );
  } catch {
    return "";
  }
}
function fieldValue(target, c, k) {
  const i = target.dataset.index;
  let v = target.value || undefined;
  if (target.validity.badInput) throw Error("请输入完整数字");
  if (target.type === "checkbox") v = target.checked;
  if (target.type === "number" && v != null) {
    v = Number(v);
    if (!Number.isFinite(v)) throw Error("数值必须有限");
  }
  if (i != null) {
    if (v == null) throw Error("向量分量不能为空");
    const a = [...get(c, k, vec0)];
    a[i] = v;
    v = a;
  }
  if (target.tagName === "TEXTAREA") v = tableRows(target.value, k);
  return v;
}
function updateField(target, interactive = true) {
  const k = target.dataset.path, c = structuredClone(state.draft);
  const v = fieldValue(target,c,k);
  if (k===G+".kind" && supportsEndpointEdit(c)) {
    if (v==="endpoints") {
      render();
      return editEndpoints();
    }
    if (c.geometry.initial.tip_offset?.some(Boolean)) {
      c.geometry.initial={kind:v};
      return offer(c,"改用预设直线","保留拖点坐标和标称缆长，移除原来的末端偏移。");
    }
  }
  if (interactive && reviewMeshField(c,k,v)) {
    render();
    return safe(() => openRemesh({[k === "geometry.ds" ? "ds" : "newLength"]:v}));
  }
  const change = prepareField(c, k, v, interactive);
  if (!change) return;
  if (change.title) return offer(change.config, change.title, change.detail);
  if (k==="environment.water.rho" && state.materialRecipe) {
    const recipe=MaterialEditor.withWater(state.materialRecipe,v);
    if (recipe) {
      MaterialEditor.write(change.config,recipe);
      return commit(change.config,state.files,state.plan,state.geometryRef,state.remesh,null,recipe);
    }
  }
  commit(change.config);
}

const planLabels = {
    wait: "启动前等待 (s)",
    out: "放出长度 (m)",
    v1: "放缆速率 (m/s)",
    a1: "放缆加速 (s)",
    b1: "放缆减速 (s)",
    hold: "中间停缆 (s)",
    back: "收回长度 (m)",
    v2: "收缆速率 (m/s)",
    a2: "收缆加速 (s)",
    b2: "收缆减速 (s)",
    rest: "结束保持 (s)",
};
function applySpeedPlan(c, a) {
  put(c, P + ".speed", a.speed);
  put(c, V, a.fn);
  put(c, "time.t_end", a.time);
}
function speedPlanFields(p) {
  const labels = planLabels;
  return '<div class="plan">' +
      Object.entries(labels)
        .map(
          ([k, l]) =>
            "<label>" +
            l +
            '<input aria-label="' +
            l +
            '" type="number" min="0" step="any" data-plan="' +
            k +
            '" value="' +
            esc(p[k]) +
            '"></label>',
        )
        .join("") +
      '</div><div class="line">变速段<select data-plan="curve">' +
      options({ linear: "线性", smooth: "平滑 S 形" }, p.curve) +
      '</select></div>';
}
function planDialog() {
  dialog(
    "生成新的收放时序",
    '<p>从向导参数生成分段表，替换当前速度指令并更新结束时间。外载荷和平台时间不平移。</p>' +
      speedPlanFields(state.plan || defaultPlan) + '<div id="planText"></div><div class="actions">' +
      btn("applyPlan", "预览变更", "Check", "primary") +
      "</div>",
  );
  $("body").oninput = previewPlan;
  previewPlan();
}
function previewPlan() {
  let plan = {};
  for (const x of $("body").querySelectorAll("[data-plan]"))
    plan[x.dataset.plan] = x.tagName === "SELECT" ? x.value : x.valueAsNumber;
  try {
    const a = planSpeed(plan);
    $("planText").innerHTML = summary({
      结束时刻: fmt(a.time) + " s",
      倍率表: (a.fn.points?.length || 0) + " 行",
      "速度插值偏差（中点最大）": fmt(a.error, 8) + " m/s",
    });
    return { a, plan };
  } catch (e) {
    $("planText").textContent = e.message;
  }
}
function uploadTo(c, k, data, name) {
  const path = fileName(c, k);
  if (!path || path.includes("..") || /[:\\]/.test(path) || path.startsWith("/")) put(c, k, name);
  const name2 = fileName(c, k);
  parseAsset(k, data);
  if (
    state.files[name2] &&
    state.files[name2] !== data &&
    !confirm("替换资源 " + name2 + "？已保存版本不受影响。")
  )
    return false;
  commit(c, { ...state.files, [name2]: data });
  return true;
}
function assetText(c, k) {
  try {
    return esc(parseAsset(k, state.files[fileName(c, k)]).desc);
  } catch (e) {
    return esc(e.message);
  }
}

function blankValue(path, value) {
  if (path==="line.EA" && isAxialCurve(value)) return axialLabel(value);
  return blankChoices[path]?.[value] ?? (value + (blankUnit(path) ? " " + blankUnit(path) : ""));
}
function blankField(path) {
  if (path === "geometry.file") {
    const file = state.modeling.centerline;
    const error = state.lineError || (file && state.blankCheck.problems[path]);
    return '<div class="lineFile">' + (file ? '<strong>' + esc(file.resource ? sourceLabel(file.resource) : file.name) + '</strong>' : '') +
      '<button class="border" data-do="lineFile" data-blank="geometry.file">' +
      icon(file ? "RefreshCw" : "Upload") + (file ? "替换文件" : "选择 CSV / TXT") + '</button>' +
      (state.geometryLibrary ? btn("geometryLibrary","工程几何库","Library","border") : "") +
      (error ? '<div class="fail" role="alert">' + esc(error) +
        (file && state.lineError ? "。仍保留原文件。" : "") + '</div>' : "") + '</div>';
  }
  const label = blankLabel(path), value = state.modeling.values[path], choices = blankChoices[path];
  const attr = 'data-blank="' + path + '" aria-label="' + esc(label) + '"';
  const input = choices ? '<select ' + attr + '><option value="">请选择</option>' +
    options(choices, value) + '</select>' :
    '<span class="unit"><input inputmode="decimal" autocomplete="off" placeholder="未填写" ' +
    attr + ' value="' + esc(value) + '"><span>' + esc(blankUnit(path)) + '</span></span>';
  return '<label class="blankField"><span>' + esc(label) + '</span>' + input + '<small></small></label>';
}
function blankPanels() {
  const {groups} = state.blankCheck;
  const key = groups[state.panel] ? state.panel : "geometry";
  const facts = {
    geometry: state.blankCheck.imported ? "外部中心线 · 定长 · 固定拖点" : "无初始偏移 · 材料原长等于中心线长",
    material: "湿重正值向下，负值向上，0 为中性",
    model: "均匀材料 · 只受拉 · 弯曲刚度 EI = 0",
    boundary: "无额外载荷 · 无海床",
    water: "速度分量按全局 X、Y、Z 方向",
    time: "历史间隔按步数填写，0 仅输出终态",
  };
  const ends=key==="geometry" && state.modeling.values["geometry.initial.kind"]==="endpoints";
  const body=ends ? blankField("geometry.initial.kind")+
    '<h4>拖点初始位置（全局）</h4>'+blankPosition.map(blankField).join("")+
    '<h4>末端初始位置（全局）</h4>'+groups.geometry.slice(1).map(blankField).join("") :
    key==="material" ? MaterialEditor.html(MaterialEditor.blankConfig(),state.materialRecipe,
    k=>groups[key].includes(k)?blankField(k):"",true) :
    note(key==="water" && state.materialRecipe ? "修改水密度将同步更新每米湿重。"+facts[key] : facts[key]) + groups[key].map(blankField).join("");
  const position=key==="geometry" && !ends && !state.blankCheck.imported ?
    '<h4>拖点初始位置（全局）</h4>'+blankPosition.map(blankField).join("") : "";
  const html = body + position +
    '<div id="blankHints"></div><div id="blankMetrics"></div>';
  return Object.fromEntries(Object.keys(groups).map(k => [k, k === key ? block(panels[k][0], html) : ""]));
}
function blankHeader() {
  return '<fieldset class="blankHeader"><label class="draftName">工况名称<input id="blankName" maxlength="80" value="' +
    esc(state.name) + '"></label><div id="blankProgress"></div></fieldset>';
}
function blankFooter() {
  return '<fieldset class="blankFooter"><div id="blankNext"></div>' +
    btn("leaveBlank", "退出空白工况", "X") + '</fieldset>';
}
function blankMeshStats(mesh) {
  if (!mesh) return "未定义中心线";
  if (!mesh.count) return "中心线 · 未划分网格";
  return mesh.count + " 单元 · " + (mesh.count + 1) + " 节点 · " +
    (mesh.points ? "弧长步距 " : "实际间距 ") + Number(mesh.h.toPrecision(7)) + " m";
}
function lineNumber(value) {
  return Number(value.toPrecision(7));
}
function endpointMetrics(line) {
  if (!line) return "";
  const rows={};
  if (Number.isFinite(line.distance)) rows["两端距离"]=lineNumber(line.distance)+" m";
  if (line.preview) {
    const [dx,dy,dz]=line.preview.end.map((x,i)=>x-line.preview.start[i]);
    const angle=Math.atan2(Math.abs(dz),Math.hypot(dx,dy))*180/Math.PI;
    rows["初始倾角"]=dz===0?"水平 · 0°":(dz>0?"向上 ":"向下 ")+Number(angle.toFixed(3))+"°";
    rows["标称缆长"]=lineNumber(line.length)+" m";
    rows["初始轴向应变"]=lineNumber(100*line.strain)+"%";
    if (line.preview.count) rows["初始网格"]=line.preview.count+" 单元 · "+(line.preview.count+1)+" 节点";
  }
  return summary(rows)+(line.error?'<p class="guideError" role="alert">'+esc(line.error.message)+'</p>':"");
}
function centerlineAudit(curve) {
  const meters = n => lineNumber(n) + " m";
  const percent = v => lineNumber(100*v) + "%";
  const rows = {原始弧长:meters(curve.length), 网格长度:meters(curve.meshLength),
    离散缩短:meters(curve.loss) + " (" + percent(curve.loss/curve.length) + ")"};
  if (curve.restEdges) {
    rows.材料原长 = meters(curve.restLength);
    rows.初始应变 = curve.minStrain === curve.maxStrain ? percent(curve.minStrain) :
      percent(curve.minStrain) + " 至 " + percent(curve.maxStrain);
  }
  return '<dl class="lineAudit">' + Object.entries(rows).map(([key,value]) =>
    '<div><dt>' + esc(key) + '</dt><dd>' + esc(value) + '</dd></div>').join("") + '</dl>';
}
function centerlineMetrics(curve) {
  if (!curve) return state.modeling.centerline && state.blankCheck.problems["geometry.frame"] ?
    btn("panel:boundary", "设置拖点", "MapPin", "border") : "";
  const xyz = p => p.map(lineNumber).join(", ") + " m", m = n => lineNumber(n) + " m";
  let html = summary({缆口:xyz(curve.start), 缆末端:xyz(curve.end),
    原始点数:curve.points.length, 原始弧长:m(curve.length)});
  if (curve.gap == null || curve.gap > 0)
    html += btn("lineTow", "以缆口坐标设置拖点", "MapPin", "border");
  if (curve.count) {
    html += summary({网格:curve.count + " 单元 · " + (curve.count+1) + " 节点",
      弧长步距:m(curve.h), 最短单元:m(curve.min), 最长单元:m(curve.max)});
    if (curve.restEdges) {
      html += note(state.modeling.values["geometry.rest_mode"] === "unstrained" ?
        "各单元原长等于各自弦长，重划后总原长可能变化。" : "按等弧长区间均分原长，负应变表示几何缩短。");
    }
    if (curve.count > 3000) html += note("节点标记抽样显示，折线与统计使用全部节点。");
  }
  return html;
}
function refreshBlank() {
  const {values, sources} = state.modeling;
  const {groups, preview, config, problems, issues} = state.blankCheck;
  const key = state.panel, keys = Object.keys(groups);
  const pending = keys.filter(k => issues.some(i => i.level === "fail" && panelFor(i.path) === k));
  $("blankProgress").innerHTML = '<span>建模进度</span><strong>' + (keys.length - pending.length) +
    ' / ' + keys.length + ' 组</strong><progress max="' + keys.length + '" value="' +
    (keys.length - pending.length) + '"></progress>';
  for (const input of $("props").querySelectorAll("[data-blank]")) {
    const path = input.dataset.blank;
    if (path === "geometry.file") continue;
    const error = problems[path] || issues.find(i => i.path === path && i.level === "fail")?.message;
    const set = Object.hasOwn(values, path);
    input.setAttribute("aria-invalid", String(!!error && set));
    const hint = input.closest("label").querySelector("small");
    hint.className = error && set ? "fail" : "";
    hint.textContent = !set ? "" : error || (sources[path] === "default" ? "已采用建议值" :
      sources[path] === "file" ? "取自缆口" : "");
  }
  const defaultsLeft = blankPanelSuggestions(key, values);
  const suggest = Object.entries(defaultsLeft).map(([path,v]) => blankLabel(path) + " " + blankValue(path, v));
  $("blankHints").innerHTML = suggest.length ?
    note("建议：" + esc(suggest.join("，"))) + btn("blankDefaults:" + key, "采用以上建议值", "Check", "border") : "";
  const metrics = $("blankMetrics");
  metrics.innerHTML = "";
  if (key === "geometry" && values["geometry.initial.kind"]==="endpoints") {
    metrics.innerHTML=endpointMetrics(state.blankCheck.endpoint);
  } else if (key === "geometry" && state.blankCheck.imported) {
    metrics.innerHTML = centerlineMetrics(preview);
  } else if (key === "geometry") {
    metrics.innerHTML = preview ? summary({末端初始位置:preview.end.map(lineNumber).join(", ") + " m",
      ...(preview.count ? {初始网格:preview.count + " 单元 · " + (preview.count + 1) + " 节点",
        实际间距:Number(preview.h.toPrecision(7)) + " m"} : {初始网格:"未划分"})}) : "";
  } else if (key === "time") {
    const n = values["output.history_interval"];
    if (!problems["time.dt"] && !problems["output.history_interval"])
      metrics.innerHTML = summary({历史输出:n ? "每 " + n + " 步（" + Number((values["time.dt"] * n).toPrecision(8)) + " s）" : "仅终态"});
    if (config || state.blankCheck.stepAdvice)
      metrics.innerHTML += timeStepPanel(config,state.blankCheck.stepAdvice);
  }
  const next = pending.find(k => k !== key);
  $("blankNext").innerHTML = config ? '<button class="primary" data-do="blankReview"' +
    (state.blankRequest ? ' disabled>正在校验…' : '>' + icon("ListChecks") + '校验并核对输入') + '</button>' :
    next ? btn("panel:" + next, "下一项 · " + panels[next][0], "ArrowRight", "border") :
      pending.length ? note("请补齐待填项") : note("请检查输入");
}

function blankPanelSuggestions(key,values) {
  const preset=key==="geometry" && values["geometry.initial.kind"]!=="xyz";
  return blankSuggestions(preset?"boundary":key,values);
}
function blankReviewRows() {
  const {values, sources} = state.modeling;
  const {groups, preview} = state.blankCheck;
  return endpointMetrics(state.blankCheck.endpoint)+summary({工况:state.name, 工程:projectLabel(), 初始网格:blankMeshStats(preview),
    ...(preview.nodes ? {网格折线长:lineNumber(preview.meshLength)+" m", 材料总长:lineNumber(preview.restLength)+" m"} : {}),
    模型:"只受拉 · EI = 0 · 无海床 · 无额外载荷"}) +
    Object.entries(groups).map(([key, paths]) => '<h4>' + panels[key][0] + '</h4>' +
      summary(Object.fromEntries(paths.map(p => [blankLabel(p) + (sources[p] === "default" ? "（建议值）" : ""),
        p === "geometry.file" ? sourceLabel(draftGeometrySource()) : blankValue(p, values[p])])))).join("");
}
