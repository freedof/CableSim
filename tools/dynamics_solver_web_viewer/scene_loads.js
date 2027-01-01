function syncLoadPreview(c, viewing) {
  const box = $("loadPreview"), select = $("previewSeries");
  view.series = null;
  $("layerToggle").disabled = $("follow").disabled = !c;
  if (!c) {
    view.sources = [];
    view.poseChart = view.follow = false;
    select.replaceChildren();
    box.hidden = $("sceneLayers").hidden = true;
    $("layerToggle").setAttribute("aria-expanded", "false");
    $("follow").setAttribute("aria-pressed", "false");
    return;
  }
  view.sources = viewing || route(c) === "dry" ? [] : loadSeries(c);
  const end = val(c, "time.t_end");
  const timed = view.sources.some(s => s.items.some(a => a.time_function && a.time_function.kind !== "constant"));
  const hasTime = timed && end > 0;
  const previous = select.value;
  const choices = view.sources.map(s => new Option(s.title, s.key));
  if (!viewing && motion(c)==="platform-pose") choices.push(new Option("平台运动", "pose"));
  if (moving(c)) choices.unshift(new Option(control(c) ? "目标张力" : "收放指令", "command"));
  select.replaceChildren(...choices);
  if (choices.some(o => o.value === previous)) select.value = previous;
  view.series = view.sources.find(s => s.key === select.value) || null;
  view.poseChart = !viewing && select.value === "pose";
  select.hidden = choices.length < 2;
  box.hidden = viewing || (!hasTime && select.hidden);
  for (const child of box.querySelectorAll("input,label,span")) child.hidden = !hasTime;
  $("loadSeek").max = $("loadTime").max = end;
  view.time = hasTime ? Math.min(view.time, end) : 0;
  $("loadSeek").value = $("loadTime").value = view.time;
  const input = $("sceneLayers").querySelector('[value="loads"]');
  input.closest("label").hidden = !view.sources.length;
}

function setLoadTime(t) {
  if (state.result || !Number.isFinite(t)) return;
  view.time = Math.max(0, Math.min(t, +$("loadSeek").max));
  $("loadSeek").value = view.time;
  $("loadTime").value = +view.time.toPrecision(8);
  const cursor = $("cursor");
  if (cursor) cursor.setAttribute("transform", "translate(" + view.time * +cursor.dataset.scale + ",0)");
  draw();
}

function setSceneLayer(key, value) {
  const input = key === "vesselType" ? $("vesselType") : $("sceneLayers").querySelector('input[value="'+key+'"]');
  if (key === "vesselType") input.value = value;
  else input.checked = value;
  view[key] = value;
}

function sceneControls() {
  $("previewSeries").onchange = () => {
    view.poseChart = $("previewSeries").value === "pose";
    view.series = view.sources.find(s => s.key === $("previewSeries").value) || null;
    state.tab = "chart";
    renderDock();
    draw();
    icons();
  };
  $("loadSeek").oninput = e => setLoadTime(e.target.valueAsNumber);
  $("loadTime").onchange = e => setLoadTime(e.target.value === "" ? view.time : e.target.valueAsNumber);
  const panel = $("sceneLayers"), toggle = $("layerToggle");
  function hide(hidden) {
    panel.hidden = hidden;
    toggle.setAttribute("aria-expanded", !hidden);
  }
  toggle.onclick = () => hide(!panel.hidden);
  panel.onchange = e => {
    if (e.target === $("vesselType")) setSceneLayer("vesselType", e.target.value);
    else setSceneLayer(e.target.value, e.target.checked);
    draw();
  };
  document.addEventListener("pointerdown", e => {
    if (!panel.contains(e.target) && !toggle.contains(e.target)) hide(true);
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && !e.defaultPrevented && !document.querySelector("dialog[open]")) {
      hide(true);
      view.pinned = null;
      if (state.result && view.selection) return selectResult(null);
      draw();
    }
  });
}

function nodalLoadLabel(series, time) {
  const {items} = series, value = series.value(time);
  if (!Number.isFinite(value)) return null;
  const timeText = fmt(time, 5) + " s";
  if (items.length > 1) return {title:"集中力合力", force:fmt(value,4)+" N",
    detail:timeText+" · "+items.length+" 项集中力"};
  const item = items[0], f = item.time_function;
  const varying = f && (f.kind !== "constant" || factor(f,time) !== 1);
  return {title:"当前集中力", force:fmt(value,4)+" N",
    detail:varying ? timeText+" · 基准 "+fmt(Math.hypot(...item.force),4)+" N" : ""};
}

// The labels share screen space with boundary labels and viewport controls.
function drawLoadLayer({ ctx, mesh, pt, proj, cam, w, h, tint, stroke, text, arrow, occupied, tagged }) {
  const small = w < 560, size = small ? 11 : 12;
  const colors = [tint("#a75703", "#ffc365"), tint("#2856ad", "#88beff"), tint("#77419b", "#ddabff")];
  const mid = (a, b) => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
  function caption([x,y], title, color) {
    ctx.font = size + 'px "Segoe UI","Microsoft YaHei",sans-serif';
    const width = Math.ceil(ctx.measureText(title).width) + 14;
    const side = width/2+12;
    for (const [dx,dy] of [[side,0],[-side,0],[0,-25],[0,25],[0,-51],[0,51],[-side,-51],[-side,51],[side,-51],[side,51],[0,-77]]) {
      const cx = Math.max(width/2+5, Math.min(w-width/2-5, x+dx)), cy = y + dy;
      if (cy < 30 || cy > h - 27 || Math.abs(cx - x) > width + 18 || Math.hypot(cx-x,cy-y)<16) continue;
      if (occupied.some(([u,v,a,b]) => Math.abs(u-cx) < (width+a)/2 + 3 && Math.abs(v-cy) < b/2+14)) continue;
      occupied.push([cx,cy,width,23]);
      ctx.fillStyle = tint("#ffffffed", "#11191ff5");
      ctx.beginPath();
      ctx.roundRect(cx-width/2,cy-11,width,22,4);
      ctx.fill();
      text(title, cx, cy+4, color, size, "center");
      break;
    }
  }
  function glyph(p, v, color, length) {
    const [u,d] = proj(v.clone().normalize()), projected = Math.hypot(u,d);
    if (!v.length()) return p;
    if (projected < 0.015) {
      // Arrow viewed end-on: dot toward camera, cross away from camera.
      const [x,y] = p;
      ctx.beginPath();
      ctx.arc(x, y, 13, 0, 2*Math.PI);
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.8;
      ctx.stroke();
      if (v.dot(cam.position) > 0) {
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.arc(x,y,3,0,2*Math.PI);
        ctx.fill();
      } else {
        for (const i of [-1,1]) stroke([x-6,y-6*i],[x+6,y+6*i],color,2);
      }
      return p;
    }
    const k = Math.max(17,length * projected) / projected;
    const end = [p[0]+u*k, p[1]+d*k];
    arrow(p, end, color, small ? 6 : 8);
    return end;
  }
  function support(p, anchor, color) {
    const [x,y] = anchor, dist = Math.hypot(x-p[0],y-p[1]);
    if (dist > 28) {
      const dx = (x-p[0])/dist, dy = (y-p[1])/dist;
      const n = Math.min(20, 2*Math.floor(dist/9));
      let prev = p;
      for (let i=0; i<=n; i++) {
        const u = dist*(0.2+0.6*i/n), v = i===0 || i===n ? 0 : (i%2 ? 4 : -4);
        const next = [p[0]+u*dx-v*dy, p[1]+u*dy+v*dx];
        stroke(prev, next, color, 1.65);
        prev = next;
      }
      stroke(prev,anchor,color,1.65);
    } else stroke(p,anchor,color,1.65);
    const r = dist < 15 ? 12 : 6;
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.strokeRect(x-r,y-r,2*r,2*r);
  }
  const sources = view.sources.slice().sort((a,b) => (b === view.series) - (a === view.series));
  const labels = [];
  for (const p of [view.samples.pts[0], view.samples.pts.at(-1)]) occupied.push([...p,22,22]);
  for (const series of sources) {
    const { items, node, unit } = series, item = items[0];
    if (series.vector && unit === "N" && node == null) continue;
    if (node != null && !(Number.isInteger(node) && node >= 0 && node <= mesh.count)) continue;
    if (series.vector) {
      const v = vec(series.vector(view.time));
      if (!Number.isFinite(v.length())) continue;
      const intensity = fmt(v.length(),4) + " " + unit;
      const base = items.reduce((s,a) => s + Math.hypot(...(a.force || a.force_per_length)), 0);
      const ratio = base ? Math.min(1.6, v.length()/base) : 0;
      if (node != null) {
        const p = pt(mesh.at(node));
        const end = glyph(p, v, colors[0], (small ? 23 : 36)*ratio+18);
        if (!tagged?.has(series))
          labels.push([end, (items.length > 1 ? "集中力合力 " : "集中力 ") + intensity, colors[0]]);
      } else {
        const low = Math.max(0,item.s0), high = Math.min(mesh.length,item.s1);
        if (!(high > low)) continue;
        const a = pt(mesh.atDistance(low)), b = pt(mesh.atDistance(high));
        const n = Math.min(16, Math.max(1, Math.floor(Math.hypot(b[0]-a[0],b[1]-a[1])/27)));
        stroke(a,b,colors[1],4);
        let start, end;
        for (let i=0;i<=n;i++) {
          const p = pt(mesh.atDistance(low+(high-low)*i/n));
          end = glyph(p,v,colors[1],(small ? 16 : 26)*ratio+12);
          if (!i) start = end;
        }
        labels.push([mid(start,end), "分布 " + intensity, colors[1]]);
      }
    } else {
      if (node == null || !item.anchor) continue;
      const anchor = pt(vec(item.anchor));
      support(pt(mesh.at(node)),anchor,colors[2]);
      labels.push([anchor, "锚点 " + series.number + " · ×" + fmt(series.value(view.time),3), colors[2]]);
    }
  }
  for (const args of labels) caption(...args);
}
