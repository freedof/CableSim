// Use reference distance from the current fairlead, not deformed chord length or row number.
function profileStations(frame) {
  if ("stations" in frame) return frame.stations;
  const {nodes, edges, rod} = frame;
  if (nodes.length < 2) return null;
  const s = nodes.map(n => rod ? n.material : n.s);
  if (!s.every(Number.isFinite)) {
    if (rod) return null;
    s[0] = 0;
    for (let i=1; i<s.length; i++) {
      const length = edges[i-1]?.rest_length;
      if (!Number.isFinite(length) || length <= 0) return null;
      s[i] = s[i-1] + length;
    }
  }
  const stations = s.map(v => v-s[0]);
  if (stations.at(-1) <= 0 || stations.some((v,i) =>
    !Number.isFinite(v) || (i && (rod ? v < stations[i-1] : v <= stations[i-1])))) return null;
  return stations;
}

// An element owns the interval to its right. Point fields snap to actual samples.
function profileIndex(s, distance, edge) {
  let a = 0, b = s.length-1;
  while (a+1 < b) {
    const mid = (a+b) >>> 1;
    if (s[mid] <= distance) a = mid;
    else b = mid;
  }
  return edge || distance-s[a] <= s[b]-distance ? a : b;
}

function matchProfileSelection() {
  const hit = view.selection;
  if (!hit) return;
  const cloud = $("cloudField").value;
  const fields = view.fields.filter(f => f.range && f.edge === hit.edge);
  const field = fields.find(f=>f.key === (cloud || view.profileKey)) ||
    fields.find(f=>f.key === hit.channel?.key) || fields[0];
  if (!field) return;
  view.profileKey = field.key;
  if (cloud) $("cloudField").value = field.key;
  hit.channel = hit.channels.find(c=>c.key===field.key) || hit.channel;
}

function renderProfile(target) {
  if (!view.fieldOptions) {
    target.innerHTML = note("没有可用的沿缆物理量");
    return;
  }
  target.innerHTML = '<div class="historyBar"><strong id="profileType"></strong>' +
    '<select id="profileField" aria-label="沿缆物理量">' + view.fieldOptions +
    '</select><output id="profileReading"></output></div>' +
    '<div class="historyPlot"><svg id="profileChart" role="img"></svg></div>';
  $("profileField").onchange = e => {
    $("cloudField").value = e.target.value;
    $("cloudField").onchange();
    $("profileField")?.focus({preventScroll:true});
  };
  syncProfile(state.resultFrames[state.frame]);
}

function profilePath(s, values, edge, x, y, id="profileLine", color="var(--accent)", dash="") {
  let path = "", dots = "", connected = false;
  for (let i=0; i<values.length; ++i) {
    const v = values[i];
    if (!Number.isFinite(v)) { connected = false; continue; }
    const px = x(s[i]).toFixed(2), py = y(v).toFixed(2);
    path += (connected ? "L" : "M") + px + " " + py;
    if (edge) path += "H" + x(s[i+1]).toFixed(2);
    else if (values.length <= 90 || (!connected && !Number.isFinite(values[i+1])))
      dots += `<circle cx="${px}" cy="${py}" r="2.2"/>`;
    connected = true;
  }
  return `<path id="${id}" d="${path}" fill="none" stroke="${color}" stroke-width="2" stroke-dasharray="${dash || "none"}" stroke-linejoin="round"/>` +
    `<g fill="${color}">${dots}</g>`;
}

function syncProfile(frame) {
  const svg = $("profileChart");
  if (!svg) return;
  const field = view.cloud?.field || view.fields.find(f => f.key === view.profileKey);
  if (!field) return;
  view.profileKey = field.key;
  const {edge, key, unit} = field;
  $("profileField").value = key;
  $("profileType").textContent = hitName(frame,field);
  const reading = $("profileReading");
  const s = profileStations(frame), bounds = fieldRange([frame],field);
  svg.setAttribute("aria-label", field.label+"沿缆分布，横轴为距导缆口的参考长度，单位米");
  svg.onclick = svg.onpointermove = svg.onpointerleave = null;
  if (!s || !bounds) {
    reading.textContent = !s ? "缺少有效的参考长度" : "本帧未输出";
    svg.replaceChildren();
    return;
  }

  const rows = edge ? frame.edges : frame.nodes;
  const values = Array.from({length:s.length-Number(edge)},(_,i)=>rows[i]?.[key]);
  const selected = view.selection?.edge === edge ? view.selection.i : null;
  function read(i) {
    if (i == null) return frame.time + " s　·　" + fieldNumber(bounds.low) +
      (bounds.high===bounds.low ? "" : " ~ "+fieldNumber(bounds.high)) +
      (unit==="1" ? "" : " "+unit);
    const pos = fieldNumber(s[i]) + (edge ? "–"+fieldNumber(s[i+1]) : "");
    return "#" + i + "　·　" + pos + " m　·　" + fieldNumber(values[i],unit);
  }
  reading.textContent = read(selected);

  const w = svg.clientWidth, h = svg.clientHeight;
  const compact = w < 480, top = 12, bottom = h-22;
  const left = compact ? 60 : 74, right = w - (compact ? 66 : 115);
  if (right <= left || bottom <= top) { svg.replaceChildren(); return; }
  const length = s.at(-1);
  const x = d => left + (right-left)*d/length;
  const span = bounds.high-bounds.low;
  // Do not magnify sub-display rounding into a full-scale oscillation.
  const scale = Math.max(Math.abs(bounds.high),Math.abs(bounds.low));
  const pad = span === 0 ? (scale*0.05 || 1) : Math.max(0,(scale*0.004-span)/2);
  const y = v => top + (bounds.high-v+pad)/(span+2*pad)*(bottom-top);
  const label = (a,b,t,anchor="middle") =>
    `<text x="${a}" y="${b}" text-anchor="${anchor}">${esc(t)}</text>`;
  const grid = d => `<path d="${d}" stroke="var(--grid)"/>`;
  const nx = Math.max(1,Math.min(8,Math.floor((right-left)/68)));
  const ny = bottom-top > 85 ? 4 : 2;
  let markup = label(w-1,h-5,compact ? "距口 (m)" : "距口参考长度 (m)","end");
  for (let i=0; i<=nx; i++) {
    const d = length*i/nx;
    markup += grid(`M${x(d)} ${top}V${bottom}`) + label(x(d),h-5,i===nx ? fieldNumber(length) : Number(d.toPrecision(4)));
  }
  for (let i=0; i<=ny; i++) {
    const py = top+(bottom-top)*i/ny;
    const v = bounds.high+pad-(span+2*pad)*i/ny;
    markup += grid(`M${left} ${py}H${right}`) + label(left-7,py+4,Number(v.toPrecision(4)),"end");
  }
  markup += profilePath(s,values,edge,x,y);
  function marker(i) {
    if (i == null) return "";
    const a = x(s[i]), b = edge ? x(s[i+1]) : a, mid = (a+b)/2;
    const band = edge ? `<rect x="${a}" y="${top}" width="${b-a}" height="${bottom-top}" fill="currentColor" opacity=".15"/>` : "";
    const dot = Number.isFinite(values[i]) ?
      `<circle cx="${mid}" cy="${y(values[i])}" r="4.5" stroke="var(--field)" stroke-width="1.5" fill="currentColor"/>` : "";
    return band + `<path d="M${mid} ${top}V${bottom}" stroke="currentColor" stroke-dasharray="3 3"/>` + dot;
  }
  svg.innerHTML = markup + '<g id="profileSelection" color="var(--text)">' + marker(selected) +
    '</g><g id="profileHover" color="var(--accent)"></g>';
  const locate = e => {
    const px = e.clientX - svg.getBoundingClientRect().left;
    if (px < left-4 || px > right+4) return null;
    return profileIndex(s,(px-left)*length/(right-left),edge);
  };
  let hover = null;
  const preview = i => {
    if (i === hover) return;
    hover = i;
    $("profileHover").innerHTML = marker(i);
    reading.textContent = read(i ?? selected);
  };
  svg.onpointermove = e => preview(locate(e));
  svg.onpointerleave = () => preview(null);
  svg.onclick = e => {
    const i = locate(e);
    if (i != null && rows[i]) selectResult({edge,i});
  };
}
