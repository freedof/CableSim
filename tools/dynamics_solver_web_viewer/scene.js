const { Vector3: Vec, OrthographicCamera } = WorkbenchLib;
const view = {
  az: 0.72, elev: 0.49, zoom: 1, grid: true,
  nodes: true, labels: true, flow: true, loads: true, time: 0, series: null, sources: [],
  ship: true, vesselType: "survey", wireframe: false, surface: true, floor: true, follow: false,
};
const vec = (a) => new Vec(...(a || [0, 0, 0]));
function initialMesh(c, files) {
  const mesh = initialPositions(c, files);
  return {...mesh, at: i => vec(mesh.at(i)), atDistance: mesh.atDistance && (s => vec(mesh.atDistance(s)))};
}
function previewIndices(count, forces) {
  // Decimate the display only. Always retain the actual load nodes, even between samples.
  const n = Math.min(count, 3000);
  const indices = new Set(Array.from({ length: n + 1 }, (_, i) => Math.round((i / n) * count)));
  for (const { node } of forces)
    if (Number.isInteger(node) && node >= 0 && node <= count) indices.add(node);
  return [...indices].sort((a, b) => a - b);
}
function setAngle(angle = "iso") {
  Object.assign(
    view,
    angle === "xy"
      ? { az: 0, elev: Math.PI / 2 - 0.00001 }
      : angle === "xz"
        ? { az: 0, elev: 0 }
        : { az: 0.72, elev: 0.49 },
    { zoom: 1 },
  );
  $("angle").value = angle;
  draw();
}
function syncCenterlineKey(preview, file = state.modeling?.centerline?.file) {
  const key = $("lineKey");
  key.hidden = !preview;
  if (!preview) {
    view.lineFile = null;
    return;
  }
  if (view.lineFile !== file || !preview.count) {
    view.lineFile = file;
    view.lineSource = view.lineMesh = true;
  }
  for (const button of key.children) {
    button.hidden = button.dataset.do === "lineMesh" && !preview.count;
    button.disabled = !preview.count;
    button.setAttribute("aria-pressed", String(view[button.dataset.do]));
  }
}
function toggleCenterlineLayer(name) {
  const preview = view.blankPreview;
  if (!preview?.nodes || state.result) return;
  view[name] = !view[name];
  if (!view.lineMesh && !view.lineSource) view[name === "lineMesh" ? "lineSource" : "lineMesh"] = true;
  syncCenterlineKey(preview, view.lineFile);
  draw();
}
function draw() {
  const canvas = $("scene"),
    w = canvas.clientWidth,
    h = canvas.clientHeight;
  if (w < 1 || h < 1) return;
  const ratio = Math.min(2, Math.max(window.devicePixelRatio, 1.5)),
    ctx = canvas.getContext("2d");
  canvas.width = w * ratio;
  canvas.height = h * ratio;
  ctx.scale(ratio, ratio);
  const dark = $("viewport").classList.contains("dark");
  document.querySelector('[data-do="grid"]').setAttribute("aria-pressed", view.grid);
  document.querySelector('[data-do="theme"]').setAttribute("aria-pressed", dark);
  const tint = (light, night) => (dark ? night : light);
  $("flow").hidden = true;
  for (const id of ["shipKey","waterKey","bedKey","portWarning"]) $(id).hidden = true;
  $("pointLabel").hidden = true;
  view.samples = null;
  const bg = ctx.createLinearGradient(0, 0, 0, h);
  bg.addColorStop(0, tint("#f2f7fa", "#11151a"));
  bg.addColorStop(1, tint("#e0eef3", "#202931"));
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, w, h);
  const result = state.result,
    c = result ? state.loadedResultConfig : state.draft,
    files = result ? state.record.resources || {} : state.files;
  const frame = result ? state.resultFrames[state.frame] : null;
  try {
    const empty = !frame && !c;
    const preview = empty && view.blankPreview;
    const mesh = frame || empty ? null : initialMesh(c, files);
    const loads = !!mesh && view.loads && view.sources.length > 0;
    const indices = mesh && route(c) !== "dry" ? previewIndices(mesh.count, view.sources) : null;
    const nodes = empty ? [] : frame
      ? frame.nodes.map((n) => new Vec(n.x, n.y, n.z))
      : indices ? indices.map(mesh.at) : Array.from({ length: mesh.count + 1 }, (_, i) => mesh.at(i));
    if ((!empty && !nodes.length) || nodes.some((n) => !Number.isFinite(n.length()))) throw Error("初始几何不完整");
    const first = nodes[0],
      last = nodes.at(-1),
      length = empty ? preview?.length || 0 : geometryOf(c).length;
    const { az, elev } = view;
    const cam = new OrthographicCamera(-1, 1, 1, -1, -1e7, 1e7);
    cam.position.set(Math.sin(az) * Math.cos(elev), -Math.cos(az) * Math.cos(elev), Math.sin(elev));
    cam.up.set(0, 0, 1);
    cam.lookAt(0, 0, 0);
    cam.updateMatrixWorld();
    const proj = (a) => {
      const p = a.clone().project(cam);
      return [p.x, -p.y];
    };
    let x0 = Infinity,
      x1 = -Infinity,
      y0 = Infinity,
      y1 = -Infinity;
    const fit = (p) => {
      const [x, y] = proj(p);
      x0 = Math.min(x0, x);
      x1 = Math.max(x1, x);
      y0 = Math.min(y0, y);
      y1 = Math.max(y1, y);
    };
    const env = empty ? {bed:"none"} : environmentLayers(c, files, frame, first, length);
    const bounds = preview ? {low:vec(preview.start), high:vec(preview.end)} : empty ? {low:new Vec(), high:new Vec()} : sceneBounds(nodes, frame, env);
    const extent = empty ? null : waterExtent(bounds, env, length, fit);
    if (preview) {
      if (preview.points) {
        for (const point of preview.points) fit(vec(point));
      } else {
        fit(bounds.low);
        fit(bounds.high);
      }
    } else if (empty) {
      // This is a camera extent, not a cable or a physical boundary.
      x0 = y0 = -1;
      x1 = y1 = 1;
    }
    if (loads) for (const item of c.loads?.spring_dampers || []) fit(vec(item.anchor));
    if (view.follow) {
      const [u,v] = proj(env.focus);
      const radius = Math.max(length * 0.14, env.half * 0.8);
      x0 = u-radius; x1 = u+radius;
      y0 = v-radius; y1 = v+radius;
    }
    const tall = env.bed !== "none" && Math.max(bounds.high.z,0) - Math.min(bounds.low.z,env.level ?? env.terrain?.min ?? 0) > length * 0.55;
    // Leave room for the load arrow next to the zoom controls on narrow screens.
    const spanWidth = loads && !view.follow ? Math.min(w * 0.69, Math.max(w * 0.48, w - 166)) : w * 0.69;
    const scale = view.zoom * Math.min(
      spanWidth / Math.max(x1 - x0, length * 0.24),
      ((h - 24) * (view.follow ? 0.8 : tall ? 0.7 : 0.51)) / Math.max(y1 - y0, length * 0.22),
    );
    if (!(scale > 0) || !Number.isFinite(scale)) throw Error("请检查长度与网格");
    const pt = (p) => {
      let [x, y] = proj(p);
      return [w * 0.5 + (x - (x0 + x1) / 2) * scale, h * 0.5 + (y - (y0 + y1) / 2) * scale];
    };
    const stroke = (a, b, color, width = 1) => {
      ctx.beginPath();
      ctx.moveTo(...a);
      ctx.lineTo(...b);
      ctx.strokeStyle = color;
      ctx.lineWidth = width;
      ctx.stroke();
    };
    const text = (s, x, y, color, size = 12, align = "left") => {
      ctx.textAlign = align;
      ctx.fillStyle = color;
      ctx.font = size + 'px "Segoe UI","Microsoft YaHei",sans-serif';
      ctx.fillText(document.documentElement.lang==="en" ? english(s) : s, x, y);
    };
    function arrow(a, b, color, l = 8) {
      const r = Math.atan2(b[1] - a[1], b[0] - a[0]);
      stroke(a, b, color, 1.6);
      for (const t of [r - 0.44, r + 0.44])
        stroke(b, [b[0] - l * Math.cos(t), b[1] - l * Math.sin(t)], color, 1.7);
    }
    const z = env.surface ? 0 : (bounds.low.z+bounds.high.z)/2;
    function nice(span) {
      const d = Math.pow(10, Math.floor(Math.log10(span)));
      return [1, 2, 5, 10].find((x) => x * d >= span) * d;
    }
    const step = nice(29 / scale),
      lim = 40;
    if (view.grid && env.bed === "none") {
      const center = view.follow ? env.focus : bounds.low.clone().lerp(bounds.high,0.5);
      const x = Math.round(center.x / step) * step,
        y = Math.round(center.y / step) * step;
      for (let i = -lim; i <= lim; i++) {
        const color = i % 5 ? tint("#6e9cac23", "#7495ab26") : tint("#6592a43a", "#93b9d139");
        const line = (a, b) => stroke(pt(a), pt(b), color);
        if (Math.abs(elev) < 0.001) {
          line(new Vec(x + i * step, y, z - lim * step), new Vec(x + i * step, y, z + lim * step));
          line(new Vec(x - lim * step, y, z + i * step), new Vec(x + lim * step, y, z + i * step));
        } else {
          line(new Vec(x + i * step, y - lim * step, z), new Vec(x + i * step, y + lim * step, z));
          line(new Vec(x - lim * step, y + i * step, z), new Vec(x + lim * step, y + i * step, z));
        }
      }
    }
    if (view.grid && env.bed === "none") {
      // Fade only the reference grid, never the cable or the physical bed.
      const shade = ctx.createLinearGradient(0, 0, 0, h);
      shade.addColorStop(0, tint("#f2f7faf5", "#11151aeb"));
      shade.addColorStop(0.45, tint("#eff6f900", "#11151a00"));
      shade.addColorStop(0.78, tint("#eff6f900", "#11151a00"));
      shade.addColorStop(1, tint("#e0eef3a0", "#20293188"));
      ctx.fillStyle = shade;
      ctx.fillRect(0, 0, w, h);
    }
    const small = w < 560;
    if (preview) {
      const a = pt(bounds.low), b = pt(bounds.high);
      const color = tint("#04765e", "#48e3c1");
      if (preview.points) {
        const path = (points, paint, width, dash) => {
          ctx.save();
          ctx.strokeStyle = paint;
          ctx.lineWidth = width;
          ctx.lineJoin = "round";
          ctx.setLineDash(dash);
          ctx.beginPath();
          for (const p of points) ctx.lineTo(...pt(vec(p)));
          ctx.stroke();
          ctx.restore();
        };
        if (view.lineMesh && preview.nodes) path(preview.nodes, color, 3.8, []);
        if (view.lineSource) path(preview.points, tint("#9c4a0c", "#ffb656"), 2, [7,5]);
      } else stroke(a, b, color, 3);
      function marker(p, r, fill) {
        ctx.beginPath();
        ctx.arc(...p, r, 0, 2 * Math.PI);
        ctx.fillStyle = fill;
        ctx.fill();
        ctx.strokeStyle = tint("#18404a", "#0c2229");
        ctx.lineWidth = 1.5;
        ctx.stroke();
      }
      if (preview.count && (preview.points ? view.lineMesh : view.nodes)) {
        for (const i of previewIndices(preview.count, [])) {
          if (i && i !== preview.count)
            marker(pt(preview.nodes ? vec(preview.nodes[i]) : bounds.low.clone().lerp(bounds.high, i / preview.count)),
              preview.count > 120 ? 2 : 4, tint("#f6ffff", "#ddfff8"));
        }
      }
      if (preview.points || (preview.count && view.nodes)) {
        marker(a, 6, color);
        marker(b, 6, "#ffa336");
      }
      if (preview.points || view.labels) {
        text(preview.points ? "缆口" : "拖点", a[0], a[1] - 14, tint("#07584a", "#7df7dc"), 12, "center");
        if (Math.hypot(a[0]-b[0], a[1]-b[1]) > 45)
          text(state.modeling?.values["boundary.kind"] ? "自由端" : "缆末端",
            b[0], b[1] + 23, tint("#924e04", "#ffc37a"), 12, "center");
      }
    }
    if (empty) return drawAxes();
    drawWaterAndBed(env, extent, {ctx,pt,stroke,tint,text,w,h,step,cam});
    const pts = nodes.map(pt),
      a = pts[0],
      b = pts.at(-1);
    const current = vec(val(c, water + ".velocity")), speed = current.length();
    if (view.flow && speed > 0) {
      $("flow").hidden = false;
      $("flow").querySelector("span").textContent = "来流  " + fmt(speed, 3) + " m/s";
      const [vx, vy] = proj(current),
        norm = Math.hypot(vx, vy);
      if (norm > 1e-8) {
        const u = vx / norm,
          v = vy / norm;
        const half = small ? 16 : 26;
        for (const side of [-1, 1])
          for (let i = -2; i <= 2; i++) {
            const x = w * 0.5 + i * u * w * 0.149 - side * v * h * 0.205,
              y = h * 0.5 + i * v * w * 0.149 + side * u * h * 0.205;
            if (y < 80 || y > h - 64 || x < 46 || x > w - 46) continue;
            const trail = ctx.createLinearGradient(x - u * half, y - v * half, x + u * half, y + v * half);
            trail.addColorStop(0, tint("#1388bb05", "#65cfe505"));
            trail.addColorStop(1, tint("#1786baa8", "#6bd5eeaa"));
            arrow([x - u * half, y - v * half], [x + u * half, y + v * half], trail, small ? 6 : 8);
          }
      }
    }
    if (env.pose) drawVessel(env, {ctx,pt,cam,stroke,tint,scale});
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    const ids = route(c) === "line", divisions = !frame && route(c) === "wet";
    view.samples = { pts, nodes, ids, indices, mesh, divisions, env, frame };
    if (frame || view.pinned?.draft !== c) view.pinned = null;
    const comparing = frame && state.tab==="compare";
    const ink = tint("#213d4c", "#e5f7ff"),
      muted = tint("#587685", "#bcd0dc");
    const measure = Math.hypot(b[0] - a[0], b[1] - a[1]);
    if (view.labels && !view.follow && !frame && route(c) !== "dry" && measure > 185 && h > 275 && view.zoom <= 1.35) {
      const span = first.distanceTo(last);
      const dimension = (isPolyline(c) ? "端距 " : "") + (span >= 0.1 ? span.toFixed(2) : fmt(span, 5)) + " m";
      const gap = isPolyline(c) ? 50 : 33;
      ctx.save();
      ctx.translate(...a);
      ctx.rotate(Math.atan2(b[1] - a[1], b[0] - a[0]));
      const offset = small ? 24 : 34;
      const mid = measure / 2,
        line = tint("#486e81aa", "#acd5dcaa");
      for (const [px, d] of [
        [0, 1],
        [measure, -1],
      ]) {
        ctx.lineWidth = 1;
        stroke([px, 14], [px, offset + 6], line);
        stroke([px, offset], [mid - gap * d, offset], line);
        for (const side of [-1, 1]) stroke([px, offset], [px + 6 * d, offset + side * 2.5], line);
      }
      ctx.translate(mid, offset);
      if (b[0] < a[0]) ctx.rotate(Math.PI);
      text(dimension, 0, 4, muted, 12, "center");
      ctx.restore();
    }
    const tight = measure / Math.max(1, pts.length-1) < 12 && !view.follow;
    const lineRadius = small || tight ? 2.3 : 3.8;
    if (frame && state.tab==="events" && view.eventOverlay) {
      const reference = view.events[view.eventIndex]?.first;
      if (reference!=null && reference!==state.frame && Array.isArray(state.resultFrames[reference]?.nodes)) {
        ctx.save();
        ctx.beginPath();
        for (const n of state.resultFrames[reference].nodes) ctx.lineTo(...pt(new Vec(n.x,n.y,n.z)));
        ctx.setLineDash([6,7]);
        ctx.lineWidth = 2*lineRadius+4;
        ctx.strokeStyle = tint("#a44912","#ffb86c");
        ctx.stroke();
        ctx.restore();
      }
    }
    ctx.beginPath();
    for (const p of pts) ctx.lineTo(...p);
    ctx.save();
    ctx.shadowColor = tint("#0a44544a", "#06141ddd");
    ctx.shadowBlur = 5;
    ctx.shadowOffsetY = 3;
    ctx.strokeStyle = tint("#075863", "#00574e");
    ctx.lineWidth = lineRadius * 2;
    ctx.stroke();
    ctx.restore();
    const cloud = frame && view.cloud;
    if (comparing) paintComparison(ctx,pt,pts,lineRadius,dark);
    else if (cloud) paintField(ctx, pts, cloud, lineRadius);
    else for (const [n, color, shift] of [
      [1.32, tint("#009e9a", "#19dcaf"), 0],
      [0.48, tint("#62ecda", "#b6ffe5"), -0.34],
    ]) {
      ctx.save();
      ctx.translate(0, shift * lineRadius);
      ctx.lineWidth = n * lineRadius;
      ctx.strokeStyle = color;
      ctx.stroke();
      ctx.restore();
    }
    function sphere([x, y], r, color, outer) {
      const grad = ctx.createRadialGradient(x - r * 0.35, y - r * 0.44, r * 0.06, x, y, r);
      grad.addColorStop(0, "white");
      grad.addColorStop(0.43, color);
      grad.addColorStop(0.98, outer);
      ctx.beginPath();
      ctx.arc(x, y, r, 0, Math.PI * 2);
      ctx.fillStyle = grad;
      ctx.fill();
      ctx.strokeStyle = outer;
      ctx.lineWidth = 1.2;
      ctx.stroke();
    }
    if (view.nodes && (ids || divisions || frame)) {
      let previous;
      for (const [i,p] of pts.entries()) {
        if (previous && Math.hypot(p[0]-previous[0],p[1]-previous[1]) < 5) continue;
        if (cloud) {
          ctx.beginPath();
          ctx.arc(...p, cloud.field.edge ? 1.8 : lineRadius+1, 0, Math.PI*2);
          ctx.fillStyle = cloud.field.edge ? ink : cloud.color(i);
          ctx.fill();
          ctx.strokeStyle = "#152733";
          ctx.lineWidth = 1;
          ctx.stroke();
        } else sphere(p, pts.length > 60 || tight ? 2.4 : small ? 3.45 : 5.1, "#edfffe", "#165668");
        previous = p;
      }
    }
    const occupied = [[w-32,h-84,60,156], [42,h-40,86,80], [w/2,h-17,150,30]];
    for (const el of [$("sceneMetaLines"), document.querySelector(".views")])
      occupied.push([el.offsetLeft+el.offsetWidth/2, el.offsetTop+el.offsetHeight/2, el.offsetWidth, el.offsetHeight]);
    const tagged = new Set();
    function tag(p, title, index, accent, edge, top) {
      const r = cloud ? lineRadius + 2 : small || tight ? 6.5 : 9;
      if (cloud) accent = cloud.color(top ? 0 : pts.length - (cloud.field.edge ? 2 : 1));
      function marker() {
        if (!cloud) return sphere(p,r,accent,edge);
        ctx.beginPath();
        ctx.arc(...p,r,0,Math.PI*2);
        ctx.fillStyle = accent;
        ctx.fill();
        ctx.strokeStyle = ink;
        ctx.lineWidth = 1.3;
        ctx.stroke();
      }
      ctx.beginPath();
      ctx.arc(...p, r + 2, 0, Math.PI * 2);
      ctx.fillStyle = tint("#ffffff", "#202a32");
      ctx.fill();
      marker();
      if (!view.labels || p[0] < 0 || p[0] > w || p[1] < 0 || p[1] > h || h < 180) return;
      const sign = top ? -1 : 1;
      const identity = frame?.nodes[index]?.node_id;
      const label = index == null ? title : title + "  ·  节点 #" + index +
        (identity == null ? "" : "  ·  ID " + identity);
      const series = loads && index != null && view.sources.find(s => s.node === index && s.vector);
      const load = series && nodalLoadLabel(series, view.time);
      const measureText = (s, size=12) => {
        ctx.font = size + 'px "Segoe UI","Microsoft YaHei",sans-serif';
        return Math.ceil(ctx.measureText(document.documentElement.lang==="en" ? english(s) : s).width);
      };
      const width = Math.max(measureText(label) + 34, load ? measureText(load.title) + measureText(load.force,14) + 33 : 0,
        load?.detail ? measureText(load.detail,11) + 24 : 0);
      const height = !load ? 28 : load.detail ? 68 : 50;
      const right = top && (!env.pose || pt(env.pose.center)[0] <= p[0] || p[0] < width+30);
      const tx = Math.min(w - width - 8, Math.max(8, p[0] + (right ? 22 : -width - 24)));
      const offset = (small ? 25 : 37) + height/2;
      const bottom = load && !view.follow ? Math.min(h-39, $("marineKey").offsetTop-6) : h-39;
      const ty = Math.max(height/2+4, Math.min(bottom - height/2,
        Math.max((w <= 350 ? 96 : 59) + height/2, p[1] + sign * offset)));
      occupied.push([tx + width/2, ty, width, height]);
      const elbow = [p[0] + (right ? 1 : -1) * 12, ty];
      stroke(p, elbow, muted);
      stroke(elbow, [tx + width / 2, ty], muted);
      ctx.save();
      ctx.fillStyle = tint("#fffffffa", "#222b34f5");
      ctx.shadowColor = "#153f551c";
      ctx.shadowBlur = 7;
      ctx.shadowOffsetY = 2;
      ctx.beginPath();
      const y = ty - height/2;
      ctx.roundRect(tx, y, width, height, 5);
      ctx.fill();
      ctx.restore();
      ctx.lineWidth = 1;
      ctx.strokeStyle = tint("#c6d6df", "#50616e");
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(tx + 12, y + 14, 3.6, 0, Math.PI * 2);
      ctx.fillStyle = accent;
      ctx.fill();
      text(label, tx + 21, y + 18, ink, 12);
      if (load) {
        tagged.add(series);
        text(load.title, tx + 10, y + 39, ink);
        text(load.force, tx + width - 10, y + 39, tint("#a75703", "#ffc365"), 14, "right");
        if (load.detail) text(load.detail, tx + 10, y + 57, muted, 11);
      }
      marker();
    }
    const anchorType = enums[M + ".kind"][motion(c)] || "规定运动";
    const moment = c.tow_connection?.kind === "applied-bending-moment";
    const boundary = env.pose?.mismatch ? "缆头" : !frame && ids ?
      (env.pose ? "导缆口" : anchorType + "导缆口") + (moment ? " · 施矩" : "") : "导缆口";
    tag(a, boundary, ids ? 0 : null, tint("#05b89e", "#25eebf"), "#006458", true);
    tag(b, "缆末端", ids ? (mesh?.count ?? pts.length - 1) : null, "#ffa832", "#b95a00", false);
    if (env.pose) drawMount(env.pose,{ctx,pt,stroke,tint,text,occupied,w,h});
    if (loads) drawLoadLayer({ ctx, mesh, pt, proj, cam, w, h, tint, stroke, text, arrow, occupied, tagged });
    if (frame) view.samples.occupied = occupied;
    if (frame && view.selection && !comparing) paintSelection({ctx, pts, tint, stroke});
    if (view.pinned) {
      const i = view.pinned.index;
      ctx.beginPath();
      ctx.arc(...pts[i], 14, 0, 2*Math.PI);
      ctx.strokeStyle = tint("#09589c", "#6df4ff");
      ctx.lineWidth = 2;
      ctx.stroke();
      describePoint(i, true);
    }
    drawAxes();
    function drawAxes() {
      const origin = [small ? 36 : 50, h - (small ? 32 : 46)];
      for (const [v, l, color] of [
        [new Vec(1, 0, 0), "X", tint("#d45748", "#ff8a79")],
        [new Vec(0, 1, 0), "Y", tint("#0a956d", "#69d9a9")],
        [new Vec(0, 0, 1), "Z", tint("#3876d3", "#73baff")],
      ]) {
        const [x, y] = proj(v),
          r = small ? 24 : 31;
        if (Math.hypot(x, y) < 0.05) continue;
        arrow(origin, [origin[0] + r * x, origin[1] + r * y], color, 5);
        text(l, origin[0] + (r + 12) * x, origin[1] + (r + 12) * y + 4, color, 11, "center");
      }
      const unit = nice(44 / scale);
      $("scale").style.width = unit * scale + "px";
      $("scale").textContent = fmt(unit, 6) + " m";
    }
  } catch (e) {
    ctx.fillStyle = tint("#213d4c", "#dce9ed");
    ctx.fillText((document.documentElement.lang==="en" ? "Preview unavailable" : "暂无法预览") + " · " + e.message, 20, h / 2);
    $("scale").textContent = "";
  }
}
function hitPoint(e) {
  if (!view.samples || state.playing) return -1;
  let hit = -1, best = (e.pointerType === "touch" ? 17 : 10) ** 2;
  view.samples.pts.forEach(([x, y], i) => {
    const distance = (x - e.offsetX) ** 2 + (y - e.offsetY) ** 2;
    if (distance < best) {
      hit = i;
      best = distance;
    }
  });
  return hit;
}
function describePoint(hit, pinned) {
  const { pts, nodes, ids, divisions, indices, mesh, env } = view.samples;
  const canvas = $("scene"), [x,y] = pts[hit];
  if (x < 0 || y < 0 || x > canvas.clientWidth || y > canvas.clientHeight) return;
  const id = indices?.[hit] ?? hit;
  const title = ids ? "节点 #" + id : divisions ? "材料分界 #" + id : "采样点";
  const xyz = nodes[hit].toArray().map((v, i) => "XYZ"[i] + " " + fmt(v,5)).join("   ") + " m";
  const lines = [title + (mesh?.station ? "  ·  初始距口 " + fmt(mesh.station(id),6) + " m" : ""), xyz];
  if (env.bed !== "none") {
    const p = nodes[hit];
    const z = env.terrain ? bedHeight(env.terrain,p.x,p.y) : env.level;
    lines.push(z == null ? "超出地形范围" : "床面 Z " + fmt(z,5) + " m  ·  竖向离床 " + fmt(p.z-z,6) + " m");
  }
  if (pinned && mesh?.station) {
    const edge = i => fmt(mesh.station(i)-mesh.station(i-1),6) + " m";
    const adjacent = [];
    if (id) adjacent.push("近端 " + edge(id));
    if (id < mesh.count) adjacent.push("远端 " + edge(id+1));
    lines.push("原长  ·  " + adjacent.join("   "));
    for (const s of view.sources) {
      const a = s.items[0];
      if (s.node != null ? s.node !== id : !(mesh.station(id) >= a.s0 && mesh.station(id) <= a.s1)) continue;
      if (s.vector) {
        if (s.node != null) {
          const load = nodalLoadLabel(s, view.time);
          if (load) lines.push(load.title+" "+load.force+" · "+fmt(view.time,5)+" s");
          if (s.items.length === 1 && a.time_function)
            lines.push("基准 "+fmt(Math.hypot(...a.force),4)+" N · 倍率 "+fmt(factor(a.time_function,view.time),4));
        }
        lines.push((s.node == null ? s.title : "分量 (X, Y, Z)") + "  [" +
          s.vector(view.time).map(v => fmt(v,4)).join(", ") + "] " + s.unit);
      } else lines.push("弹簧锚点  [" + a.anchor.join(", ") + "] m · ×" + fmt(s.value(view.time)));
    }
  }
  showPointLabel(x, y, lines);
}
function showPointLabel(x,y,lines) {
  const label = $("pointLabel"), canvas = $("scene");
  label.textContent = lines.join("\n");
  label.hidden = false;
  const w = label.offsetWidth, h = label.offsetHeight;
  let top = Math.max(6, Math.min(canvas.clientHeight-h-6, y>h+68 ? y-h-16 : y+16));
  let left = Math.max(8,Math.min(x+22,canvas.clientWidth-w-8));
  if (view.samples?.frame && w) {
    // Keep picked values clear of the cable and of existing endpoint and scene labels.
    const {pts,occupied} = view.samples;
    const candidates = [top, y+16, y-h-16].flatMap(b=>[[x+22,b],[x-w-22,b]])
      .filter(([a,b])=>a>=8 && a+w<=canvas.clientWidth-8 && b>=6 && b+h<=canvas.clientHeight-6);
    const clear = ([a,b])=>!pts.some(([u,v])=>u>=a-6 && u<=a+w+6 && v>=b-6 && v<=b+h+6);
    const free = ([a,b])=>!occupied?.some(([cx,cy,r,s])=>
      Math.abs(cx-a-w/2)<(w+r)/2+5 && Math.abs(cy-b-h/2)<(h+s)/2+5);
    [left,top] = candidates.find(p=>free(p) && clear(p)) || candidates.find(free) ||
      candidates.find(clear) || candidates[0] || [left,top];
  }
  label.style.left = left+"px";
  label.style.top = top+"px";
}
function followFairlead(enabled) {
  view.follow = enabled;
  view.zoom = 1;
  draw();
}

function sceneEvents() {
  sceneControls();
  $("follow").onclick = () => followFairlead(!view.follow);
  const canvas = $("scene");
  let start;
  canvas.onpointerdown = (e) => {
    start = [e.clientX, e.clientY, view.az, view.elev];
    canvas.setPointerCapture(e.pointerId);
  };
  canvas.onlostpointercapture = () => (start = null);
  const label = $("pointLabel");
  canvas.onpointerup = e => {
    if (!start || start.drag) return;
    if (state.result && state.tab==="compare") return comparePick(hitResult(e));
    if (state.result) return selectResult(hitResult(e));
    const index = hitPoint(e);
    view.pinned = index < 0 || view.pinned?.index === index ? null : { index, draft: state.draft };
    draw();
  };
  canvas.onpointerleave = () => { if (!view.pinned && !view.selection) label.hidden = true; };
  canvas.onpointermove = (e) => {
    if (!start) {
      if (state.result) {
        if (state.tab!=="compare" && !state.playing && !view.selection) previewResult(hitResult(e));
        return;
      }
      if (view.pinned) return;
      label.hidden = true;
      const hit = hitPoint(e);
      if (hit >= 0) describePoint(hit, false);
      return;
    }
    if (!start.drag && Math.hypot(e.clientX-start[0], e.clientY-start[1]) < 4) return;
    start.drag = true;
    view.az = start[2] - (e.clientX - start[0]) * 0.008;
    view.elev = Math.min(1.56, Math.max(-1.56, start[3] + (e.clientY - start[1]) * 0.008));
    $("angle").value = "custom";
    draw();
  };
  canvas.onwheel = (e) => {
    e.preventDefault();
    zoom(e.deltaY > 0 ? 0.9 : 1.1);
  };
  $("angle").onchange = (e) => setAngle(e.target.value);
  new ResizeObserver(() => {
    draw();
    renderDock();
  }).observe($("sceneArea"));
}
function zoom(factor) {
  view.zoom = Math.min(10, Math.max(0.1, view.zoom * factor));
  draw();
}
