// World-space geometry, projected with the same Three.js camera as the cable.
function environmentLayers(c, files, frame, first, length) {
  const platform = motion(c) === "platform-pose";
  const pose = frame ? frame.platform : platform ? platformTrajectory(get(c, M))(0) : null;
  const bed = sea(c), wet = route(c) !== "dry";
  const surface = view.surface && wet;
  const bottomKind = view.floor ? bed : "none";
  const showShip = view.ship && !!pose;
  const warn = $("portWarning");
  warn.hidden = true;
  if (platform && (!pose || pose.mismatch)) {
    warn.hidden = false;
    warn.textContent = !pose ? "本帧无平台位姿，仅显示缆头" :
      "安装点与缆头偏差 " + fmt(pose.gap*1000, 4) + " mm";
  }
  $("shipKey").hidden = !showShip;
  $("vesselOptions").hidden = !showShip;
  if (showShip) {
    const type = $("vesselType").selectedOptions[0].textContent;
    const key = type + (view.wireframe ? " · 线框" : " · 示意");
    if ($("shipKey").textContent !== key) $("shipKey").textContent = key;
  }
  $("waterKey").hidden = !surface;
  $("bedKey").hidden = bottomKind === "none";
  const options = {ship: !!pose, floor: bed !== "none", surface: wet};
  for (const input of $("sceneLayers").querySelectorAll("input")) {
    if (Object.hasOwn(options,input.value)) input.closest("label").hidden = !options[input.value];
  }
  const follow = $("follow");
  follow.setAttribute("aria-pressed",view.follow);
  follow.title = view.follow ? "回到世界视角" : "跟随导缆口";
  follow.setAttribute("aria-label",follow.title);
  let terrain = null, level;
  if (bottomKind === "grid") {
    const key = bottom + ".grid_path";
    const blob = files[fileName(c,key)];
    if (!view.terrain || view.terrain.blob !== blob) {
      const grid = parseAsset(key,blob);
      const min = grid.z.reduce((a,b)=>Math.min(a,b));
      const max = grid.z.reduce((a,b)=>Math.max(a,b));
      view.terrain = {blob, grid:{...grid,min,max}};
    }
    terrain = view.terrain.grid;
    $("bedKey").textContent = "海床 " + fmt(terrain.min) + " 至 " + fmt(terrain.max) + " m";
  } else if (bottomKind === "plane") {
    level = c.environment.seabed.z;
    $("bedKey").textContent = "海床 " + fmt(level) + " m";
  }
  const offset = showShip ? vec(get(c,M+".offset_body")) : new Vec();
  const half = showShip ? Math.max(0.21*length, Math.abs(offset.x)*1.08, Math.abs(offset.y)*2.4) : 0;
  return {surface, bed:bottomKind, terrain, level, pose:showShip ? pose : null, half,
    focus: pose?.port || first};
}

function sceneBounds(nodes, frame, env) {
  const comparing = frame && state.tab==="compare" ? view.comparison : null;
  if (comparing ? comparing.bounds : frame && state.bounds)
    return comparing ? comparing.bounds : state.bounds;
  const low = new Vec(Infinity, Infinity, Infinity), high = low.clone().negate();
  const refLow = low.clone(), refHigh = high.clone();
  function include(points, pose) {
    for (const p of points) {
      low.min(p);
      high.max(p);
    }
    if (pose) {
      refLow.min(pose.center);
      refHigh.max(pose.center);
      low.min(pose.port);
      high.max(pose.port);
    }
  }
  function includeFrames(frames, platform) {
    if (frames.remote) {
      const {x,y,z}=frames.remote.ranges.nodes;
      include(["low","high"].map(k=>({x:x[k],y:y[k],z:z[k]})));
      if (platform && frames[0].platform) for (const f of frames) include([], f.platform);
    } else for (const f of frames) include(f.nodes,platform && f.platform);
  }
  if (frame) includeFrames(state.resultFrames,true);
  else include(nodes,env.pose);
  const bounds = {low,high,refLow,refHigh};
  if (comparing) {
    for (const item of comparing.items.slice(1))
      if (item.visible) includeFrames(item.frames,false);
    comparing.bounds = bounds;
  } else if (frame) state.bounds = bounds;
  return bounds;
}

function waterExtent(bounds, env, length, fit) {
  const {terrain,half,level} = env;
  const low = bounds.low.clone(), high = bounds.high.clone();
  if (half && Number.isFinite(bounds.refLow.x)) {
    const pad = new Vec(1.12,1.12,0.55).multiplyScalar(half);
    low.min(bounds.refLow.clone().sub(pad));
    high.max(bounds.refHigh.clone().add(pad));
  }
  if (terrain) {
    low.min(new Vec(terrain.x,terrain.y,terrain.min));
    high.max(new Vec(terrain.x+(terrain.nx-1)*terrain.dx,terrain.y+(terrain.ny-1)*terrain.dy,terrain.max));
  }
  if (Number.isFinite(level)) {
    low.z = Math.min(low.z,level);
    high.z = Math.max(high.z,level);
  }
  if (env.surface) {
    low.z = Math.min(low.z,0);
    high.z = Math.max(high.z,0);
  }
  for (const x of [low.x, high.x])
    for (const y of [low.y, high.y]) for (const z of [low.z,high.z]) fit(new Vec(x,y,z));
  const pad = length * (env.bed === "none" ? 0.19 : 0.31);
  return {x0: low.x-pad, x1: high.x+pad, y0: low.y-pad, y1: high.y+pad};
}

function polygon(ctx, points, fill, edge, width=1) {
  ctx.beginPath();
  for (const p of points) ctx.lineTo(...p);
  ctx.closePath();
  ctx.fillStyle = fill;
  ctx.fill();
  if (edge) {
    ctx.strokeStyle = edge;
    ctx.lineWidth = width;
    ctx.stroke();
  }
}

function drawWaterAndBed(env, extent, {ctx,pt,stroke,tint,text,w,h,step,cam}) {
  const {x0,x1,y0,y1} = extent;
  const screen = (x,y,z) => pt(new Vec(x,y,z));
  const flat = (z, water) => {
    const corners = [screen(x0,y0,z),screen(x1,y0,z),screen(x1,y1,z),screen(x0,y1,z)];
    const outline = water ? tint("#278dc0aa","#66c8eb95") : tint("#906239c9","#e0bb86c5");
    if (Math.abs(view.elev) < 0.001) {
      const xs = corners.map(p=>p[0]), a = Math.min(...xs), b = Math.max(...xs), top = corners[0][1];
      ctx.fillStyle = water ? tint("#6cc6ef35","#339dcf27") : tint("#ac88474d","#c9a97952");
      const depth = water && env.level < 0 ? screen(x0,y0,env.level)[1]-top : ctx.canvas.height;
      ctx.fillRect(a,top,b-a,water ? depth : 13);
      stroke([a,top],[b,top],outline,2);
      return;
    }
    const fill = water ? tint("#42b3e431","#2885b62e") : tint("#bd995b64","#ad88554a");
    polygon(ctx,corners,fill,outline,1.15);
    if (!view.grid) return;
    const color = water ? tint("#317ca336","#77d7ff30") : tint("#734c2555","#dfc4945e");
    // Bound the number of grid lines when the local camera zooms in.
    const pitch = Math.max(step, (x1-x0)/120, (y1-y0)/120);
    for (let i=0; i<=120; i++) {
      const x = (Math.ceil(x0/pitch)+i)*pitch, y = (Math.ceil(y0/pitch)+i)*pitch;
      if (x<x1) stroke(screen(x,y0,z),screen(x,y1,z),color);
      if (y<y1) stroke(screen(x0,y,z),screen(x1,y,z),color);
    }
  };
  if (env.surface && env.bed === "plane" && env.level < 0) {
    const ends = [[x0,y0],[x1,y0],[x1,y1],[x0,y1]].map(([x,y]) =>
      [screen(x,y,0),screen(x,y,env.level)]);
    ctx.save();
    if (Math.abs(view.elev) > 0.001) {
      for (let i=0; i<4; ++i) {
        const [a,b] = ends[i], [c,d] = ends[(i+1)%4];
        if ((c[0]-a[0])>0) polygon(ctx,[a,b,d,c],tint("#469ec413","#379abd14"));
      }
    }
    ctx.setLineDash([3,5]);
    for (const [a,b] of ends) stroke(a,b,tint("#327da880","#699fbe85"));
    ctx.restore();
    const [a,b] = ends.reduce((p,q)=>q[0][0]>p[0][0]?q:p);
    const x = a[0]+13, y = (a[1]+b[1])/2;
    if (view.labels && b[1]-a[1]>65 && x>0 && x<w-100 && y>75 && y<h-55) {
      const accent = tint("#256287","#9ccbe0");
      stroke([x,a[1]],[x,b[1]],accent);
      for (const z of [a[1],b[1]]) stroke([x-4,z],[x+4,z],accent);
      text(fmt(-env.level)+" m",x+8,y+4,accent,12);
    }
  }
  if (env.bed === "plane") flat(env.level,false);
  if (env.terrain) {
    const t = env.terrain;
    const vertex = (i,j) => new Vec(t.x+i*t.dx,t.y+j*t.dy,t.z[j*t.nx+i]);
    const stride = Math.max(1,Math.ceil(Math.max(t.nx-1,t.ny-1)/64));
    const faces = [];
    for (let j=0;j<t.ny-1;j+=stride) {
      for (let i=0;i<t.nx-1;i+=stride) {
        const right = Math.min(i+stride,t.nx-1), upper = Math.min(j+stride,t.ny-1);
        const points = [vertex(i,j),vertex(right,j),vertex(right,upper),vertex(i,upper)];
        const average = points.reduce((sum,v)=>sum.add(v),new Vec()).multiplyScalar(0.25);
        const height = (average.z-t.min)/(t.max-t.min || 1);
        const shade = 34+Math.round(height*28);
        faces.push({points:points.map(pt),depth:cam.position.dot(average),shade});
      }
    }
    faces.sort((a,b)=>a.depth-b.depth);
    for (const face of faces) {
      const fill = "hsl(37 27% "+face.shade+"% / 0.72)";
      polygon(ctx,face.points,fill,view.grid ? tint("#78562c92","#ead0a466") : fill,0.7);
    }
  }
  if (env.surface) flat(0,true);
}

// Body-space sections, +X forward. The same sections drive solid and wire views.
// No display dimension is used to position the fairlead.
function vesselModel(kind) {
  const hulls = [], equipment = [], rails = [];
  const white = "#e4eff2", navy = "#184565", orange = "#ff9d32", ink = "#173949";
  function rectangle(x0,x1,b,y=0) {
    return [[x0,y-b],[x1,y-b],[x1,y+b],[x0,y+b]];
  }
  // Each level gives height, scale around its local center, and side colour below it.
  function loft(plan, levels, roof, cx=0, cy=0, group=equipment) {
    group.push({roof, levels: levels.map(([z,k,wall]) => ({
      wall, ring: plan.map(([x,y]) => [cx+(x-cx)*k, cy+(y-cy)*k, z])
    }))});
  }
  function box(x0,x1,b,z0,z1,wall,roof,y=0) {
    loft(rectangle(x0,x1,b,y),[[z0,1],[z1,1,wall]],roof);
  }
  function rail(a,b,color,radius,side=0) { rails.push({a,b,color,radius,side}); }
  const signs = [-1,1];
  if (kind === "survey") {
    const hull = [[-1,-0.32],[-0.82,-0.37],[0.42,-0.37],[0.73,-0.29],[0.94,-0.15],[1.08,0],
      [0.94,0.15],[0.73,0.29],[0.42,0.37],[-0.82,0.37],[-1,0.32]];
    loft(hull,[[-0.19,0.80],[-0.05,0.96,"#dc6746"],[0.084,1,navy],[0.12,1,white]],"#7eafb7",0,0,hulls);
    const bridge = [[-0.19,-0.24],[0.32,-0.24],[0.46,-0.15],[0.46,0.15],[0.32,0.24],[-0.19,0.24]];
    loft(bridge,[[0.12,1],[0.28,1,white],[0.39,1.10,"#215571"],[0.425,1.12,orange]],"#f3fafb",0.12);
    box(-0.59,-0.37,0.13,0.12,0.228,ink,"#50788d");
    for (const side of signs) {
      box(-0.61,-0.35,0.022,0.12,0.25,"#df762b",orange,side*0.14);
      for (const x of [-0.09,0.04,0.17,0.30])
        rail([x,side*0.24,0.28],[x,side*0.264,0.39],white,0.012,side);
      const bow = [[0.42,0.36],[0.73,0.28],[0.94,0.14],[1.06,0]];
      for (let i=0;i<bow.length-1;i++) {
        const [x,y] = bow[i], [u,v] = bow[i+1];
        rail([x,side*y,0.12],[x,side*y,0.183],white,0.008,side);
        rail([x,side*y,0.183],[u,side*v,0.183],white,0.009,side);
      }
      rail([-0.77,side*0.28,0.12],[-0.92,side*0.19,0.49],orange,0.043);
      rail([-0.56,side*0.28,0.12],[-0.87,side*0.20,0.39],"#dd8031",0.021);
    }
    rail([-0.92,-0.20,0.49],[-0.92,0.20,0.49],orange,0.045);
    rail([-0.92,0,0.49],[-0.92,0,0.43],ink,0.038);
    rail([0.04,0,0.425],[0.04,0,0.68],white,0.024);
    rail([0.04,-0.12,0.58],[0.04,0.12,0.58],white,0.036);
    rail([0.04,0,0.67],[0.04,0,0.69],orange,0.033);
    box(-0.135,-0.01,0.069,0.425,0.475,"#96bbc8",white);
    box(0.60,0.74,0.08,0.12,0.155,navy,white);
  } else {
    // Transverse sections along +X, from the tail to the rounded bow.
    const stations = [[-1.04,0.018],[-0.93,0.046],[-0.73,0.097],[-0.49,0.145],
      [-0.30,0.164],[0.20,0.17],[0.64,0.17],[0.675,0.17,orange],[0.81,0.166],
      [0.92,0.15],[0.99,0.122],[1.04,0.077],[1.066,0.035],[1.071,0.003]];
    const angles = Array.from({length:24},(_,i)=>2*Math.PI*i/24);
    const steel = angles.map(a=>"hsl(202 23% "+(37+18*Math.sin(a+Math.PI/24))+"%)");
    const levels = stations.map(([x,r,wall=steel])=>({
      ring:angles.map(a=>[x,r*Math.cos(a),r*Math.sin(a)]), wall
    }));
    hulls.push({levels, axial:true, roof:ink});
    const fin = "#476573", top = "#88a3af";
    const tail = [[-0.95,-0.014],[-0.71,-0.022],[-0.71,0.022],[-0.95,0.014]];
    loft(tail,[[-0.247,0.52],[-0.02,1,fin]],top,-0.94,0,hulls);
    loft(tail,[[0.02,1],[0.256,0.52,fin],[0.27,0.49,orange]],orange,-0.94,0,hulls);
    const planes = [[-0.955,-0.30],[-0.855,-0.30],[-0.7,-0.04],[-0.7,0.04],
      [-0.855,0.30],[-0.955,0.30],[-0.911,0]];
    loft(planes,[[-0.012,1],[0.012,1,ink]],fin,-0.83,0,hulls);
    const sail = [[-0.015,-0.016],[0.09,-0.055],[0.29,-0.055],[0.322,-0.035],
      [0.33,0],[0.322,0.035],[0.29,0.055],[0.09,0.055],[-0.015,0.016]];
    // Stack the upper sail above the diving planes so they don't cover its roof.
    loft(sail,[[0.15,1],[0.254,0.925,fin]],fin,0.23);
    box(0.12,0.24,0.244,0.245,0.262,ink,top);
    loft(sail,[[0.254,0.925],[0.33,0.87,fin],[0.36,0.86,ink],[0.38,0.84,fin]],top,0.23);
    rail([0.13,0,0.38],[0.13,0,0.485],ink,0.021);
    rail([0.225,0,0.38],[0.225,0,0.535],white,0.022);
    rail([0.225,0,0.535],[0.265,0,0.535],orange,0.025);
  }
  return {hulls,equipment,rails};
}

const vessels = {survey: vesselModel("survey"), submarine: vesselModel("submarine")};

function drawVessel({pose,half}, {ctx,pt,cam,stroke,tint,scale}) {
  const {hulls,equipment,rails} = vessels[view.vesselType];
  const wire = view.wireframe, size = scale*half;
  const world = a => vec(a).multiplyScalar(half).applyEuler(pose.rotation).add(pose.center);
  const outline = tint("#20456097","#0d263b88");
  const front = tint("#116678","#8ce9ee"), back = tint("#14718f72","#65bfd777");
  const up = new Vec(0,0,1).applyEuler(pose.rotation).dot(cam.position);
  const across = new Vec(0,1,0).applyEuler(pose.rotation).dot(cam.position);
  const under = up < 0;
  function drawPart(part) {
    const rings = part.levels.map(level=>level.ring.map(a=>pt(world(a))));
    const last = rings.length-1;
    if (wire && part.axial) {
      // Trace the changing hull radius without drawing every surface facet.
      for (let i=0;i<=last;i++) {
        const ring = rings[i];
        for (let j=0;j<ring.length;j++) {
          if (i%2===0 || i===last) stroke(ring[j],ring[(j+1)%ring.length],back);
          if (i && j%3===0) stroke(rings[i-1][j],ring[j],front);
        }
      }
      return;
    }
    if (wire) {
      for (const i of [0,last]) {
        const loop = rings[i];
        for (let j=0;j<loop.length;j++) {
          const next = (j+1)%loop.length;
          stroke(loop[j],loop[next],(i===0) === under ? front : back,1.1);
          if (i===0) stroke(loop[j],rings[last][j],back);
        }
      }
      return;
    }
    // Counterclockwise outward faces have negative signed area in screen pixels.
    for (let i=1;i<=last;i++) {
      const lo = rings[i-1], hi = rings[i];
      for (let j=0;j<lo.length;j++) {
        const k = (j+1)%lo.length, a = lo[j], b = lo[k], c = hi[k];
        if ((b[0]-a[0])*(c[1]-a[1]) >= (b[1]-a[1])*(c[0]-a[0])) continue;
        const wall = part.levels[i].wall;
        const fill = Array.isArray(wall) ? wall[j] : wall;
        polygon(ctx,[a,b,c,hi[j]],fill,part.axial ? fill : outline,0.55);
      }
    }
    const fromStart = part.axial ? new Vec(1,0,0).applyEuler(pose.rotation).dot(cam.position)<0 : under;
    polygon(ctx,fromStart ? rings[0] : rings[last],fromStart && !part.axial ? part.levels[1].wall : part.roof,outline,0.8);
  }
  function drawGroup(group) {
    const parts = group.map(part => {
      const corners = part.levels[0].ring;
      const depth = corners.reduce((s,a)=>s+world(a).dot(cam.position),0)/corners.length;
      return {part,depth,base:corners[0][2]};
    });
    // Draw stacked components from their support upwards, not by centroid alone.
    parts.sort((a,b)=>(a.base-b.base)*(under ? -1 : 1) || a.depth-b.depth);
    for (const {part} of parts) drawPart(part);
  }
  function drawRails() {
    for (const {a,b,color,radius,side} of rails) {
      if (side && across*side <= 0) continue;
      if ((wire && radius < 0.02) || radius*size < 0.47) continue;
      const p = pt(world(a)), q = pt(world(b));
      if (!wire) stroke(p,q,outline,radius*size+1.2);
      stroke(p,q,wire ? front : color,wire ? 1.2 : Math.max(0.85,radius*size));
    }
  }
  ctx.save();
  ctx.lineJoin = ctx.lineCap = "round";
  if (under) drawRails();
  drawGroup(under ? equipment : hulls);
  drawGroup(under ? hulls : equipment);
  if (!under) drawRails();
  ctx.restore();
}

function drawMount(pose, {ctx,pt,stroke,tint,text,occupied,w,h}) {
  const a=pt(pose.center), b=pt(pose.port);
  const ink = tint("#633891","#ebbbff");
  ctx.save();
  const gap = Math.hypot(b[0]-a[0], b[1]-a[1]);
  if (gap > 8) {
    stroke(a,b,"#142d41ad",3.6);
    ctx.setLineDash([5,3]);
    stroke(a,b,ink,2);
    ctx.setLineDash([]);
    ctx.fillStyle = "#412e56";
    ctx.fillRect(a[0]-4,a[1]-4,8,8);
    ctx.strokeStyle = ink;
    ctx.lineWidth = 1.6;
    ctx.strokeRect(a[0]-4,a[1]-4,8,8);
    if (view.labels && w>450 && a[0]>10 && a[0]<w-10 && a[1]>70 && a[1]<h-42) {
      const x = Math.max(35,Math.min(w-35,a[0]+(a[0]>b[0] ? 40 : -40)));
      for (const d of [45,-45,65,-65]) {
        const y = a[1]+d;
        if (y<60 || y>h-40 || occupied.some(([u,v,l,k])=>Math.abs(x-u)<l/2+32 && Math.abs(y-v)<k/2+14)) continue;
        stroke(a,[x,y],ink,1);
        ctx.fillStyle = tint("#ffffffef","#202735f5");
        ctx.beginPath();
        ctx.roundRect(x-27,y-11,54,22,5);
        ctx.fill();
        text("参考点",x,y+4,ink,12,"center");
        occupied.push([x,y,54,22]);
        break;
      }
    }
  }
  ctx.strokeStyle = pose.mismatch ? "#ff655d" : ink;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.arc(...b,13,0,Math.PI*2);
  ctx.stroke();
  ctx.restore();
}
