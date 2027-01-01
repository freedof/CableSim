// Mirror platform_pose_trajectory.cpp: interpolate the prescribed reference pose,
// never infer a hull pose from the cable trajectory.
function platformTrajectory(m) {
  const {Vector3, Euler} = WorkbenchLib;
  const samples = m.samples;
  const valid = a => a?.length === 3 && a.every(Number.isFinite);
  if (!valid(m.offset_body) || !samples || samples.length < 2 || samples[0].time !== 0 ||
      samples.some((s,i) => !valid(s.position) || !valid(s.rpy_rad) || !Number.isFinite(s.time) ||
        (i && s.time <= samples[i-1].time))) throw Error("请检查平台位姿和安装偏移");
  const origin = new Vector3(...m.offset_body);
  function spline(key) {
    const values = samples.map(s => new Vector3(...s[key]));
    const second = samples.map(() => new Vector3());
    const upper = new Float64Array(samples.length);
    for (let i=1; i<samples.length-1; ++i) {
      const l = samples[i].time-samples[i-1].time, r = samples[i+1].time-samples[i].time;
      const diag = 2*(l+r) - l*upper[i-1];
      upper[i] = r/diag;
      const left = values[i].clone().sub(values[i-1]).divideScalar(l);
      second[i].subVectors(values[i+1],values[i]).divideScalar(r).sub(left).multiplyScalar(6)
        .addScaledVector(second[i-1], -l).divideScalar(diag);
    }
    for (let i=samples.length-2; i>0; --i) second[i].addScaledVector(second[i+1],-upper[i]);
    return (i,h,b) => {
      const a = 1-b;
      return values[i].clone().lerp(values[i+1],b)
        .addScaledVector(second[i],(a*a*a-a)*h*h/6)
        .addScaledVector(second[i+1],(b*b*b-b)*h*h/6);
    };
  }
  const position = spline("position"), angles = spline("rpy_rad");
  return time => {
    if (time < 0 || time > samples.at(-1).time || !Number.isFinite(time)) return null;
    let i = 0, j = samples.length-1;
    while (j-i>1) {
      const k = Math.floor((i+j)/2);
      if (time < samples[k].time) j=k;
      else i=k;
    }
    const h = samples[j].time-samples[i].time, t = (time-samples[i].time)/h;
    const center = position(i,h,t), r = angles(i,h,t);
    const rotation = new Euler(r.x,r.y,r.z,"ZYX");
    const port = origin.clone().applyEuler(rotation).add(center);
    return {center, rotation, port};
  };
}

function attachPlatformFrames(frames, config) {
  if (!config || motion(config) !== "platform-pose") return;
  const m = get(config,M);
  if (!m.samples?.length || !m.offset_body) return;
  const sample = platformTrajectory(m);
  for (const f of frames) {
    const pose = sample(f.time);
    if (!pose) continue;
    const head = f.nodes[0];
    pose.gap = pose.port.distanceTo(head);
    // The legacy node CSV prints six significant digits. This is a display
    // warning, not an engineering acceptance tolerance or a position correction.
    pose.mismatch = pose.gap > 1e-5 * Math.max(1, Math.abs(head.x), Math.abs(head.y), Math.abs(head.z));
    f.platform = pose;
  }
}
