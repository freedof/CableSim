const { test } = require("node:test"),
  assert = require("node:assert/strict"),
  vm = require("node:vm"),
  fs = require("node:fs"),
  path = require("node:path");
const root = path.join(__dirname, ".."),
  cases = path.resolve(root, "../../work/dynamics_solver_cpp/cases");
const ctx = vm.createContext({ structuredClone, WorkbenchLib: {...require("jsonc-parser"), ...require("three")} });
for (const file of ["case_schema", "case_adapter", "case_validator", "case_fields", "case_checks", "case_preview", "batch_plan"])
  vm.runInContext(fs.readFileSync(path.join(root, "../dynamics_solver_contracts", file + ".js"), "utf8"), ctx);
for (const file of ["platform", "result_loader","result_fields","result_history","result_profile","result_events","result_compare","compare_metrics","export_curve","report_document"])
  vm.runInContext(fs.readFileSync(path.join(root, file + ".js"), "utf8"), ctx);
const load = (file) => JSON.parse(fs.readFileSync(path.join(cases, file), "utf8"));
const fails = (c) => ctx.validateSolverCase(c).filter((a) => a.level === "fail");
const copy = (c) => JSON.parse(JSON.stringify(c));
test("seabed geometry is independent of the normal coefficient basis", () => {
  const c = ctx.createCase("fixed");
  c.environment.seabed = {enabled:true,z:-5};
  c.contact = {normal:{stiffness:3000,damping:5}};
  const path = "contact.normal.geometry";
  const surface = ctx.previewInput(c,[{path,value:"surface"}]).config;
  assert.deepEqual(copy(surface.contact.normal), {geometry:"surface",stiffness:3000,damping:5});
  assert.equal(c.contact.normal.geometry,undefined);
  assert.equal(fails(surface).length,0);
  const density = ctx.previewInput(surface,[{path:"contact.normal.basis",value:"per-reference-length"},
    {path:"contact.normal.stiffness_per_length",value:12000}]).config;
  assert.equal(density.contact.normal.geometry,"surface");
  assert.equal(fails(density).length,0);
  delete density.line.diameter;
  assert.ok(fails(density).some(i=>i.path==="line.diameter"));
  surface.contact.normal.geometry = "unsupported";
  assert.ok(fails(surface).some(i=>i.path===path));
});
test("contact basis: switch units without reinterpreting previous values", () => {
  const c = ctx.createCase("fixed");
  c.environment.seabed = {enabled:true,z:-5};
  c.contact = {normal:{stiffness:3000, damping:5}, friction:{enabled:false}};
  const old = copy(c);
  const path = "contact.normal.";
  const paths = obj => Object.entries(obj).map(([k,value])=>({path:path+k,value}));
  const fields = {basis:"per-reference-length", stiffness_per_length:12000, damping_per_length:20};
  const next = ctx.previewInput(c,paths(fields)).config;
  assert.deepEqual(copy(c), old);
  assert.deepEqual(copy(next.contact.normal), fields);
  assert.deepEqual(copy(next.contact.friction), old.contact.friction);
  assert.equal(fails(next).length,0);
  assert.throws(()=>ctx.previewInput(next,paths({stiffness:10})));
  for (const invalid of [{basis:"bad"},{stiffness:0},{damping:0},{damping_per_length:-1},{stiffness_per_length:0}]) {
    const bad = copy(next);
    Object.assign(bad.contact.normal,invalid);
    assert.ok(fails(bad).some(i=>i.path.startsWith(path)));
  }
  assert.ok(fails(ctx.prepareField(copy(c),path+"basis",fields.basis).config).length);
  const back = ctx.previewInput(next,paths({basis:"per-node",stiffness:3000})).config;
  assert.deepEqual(copy(back.contact.normal), {basis:"per-node", stiffness:3000});
});
for (const mode of ["static","static-still-water"]) test(mode+" checks the fairlead speed, bed history and bending route", () => {
  const c=ctx.createCase("fixed");
  c.initialization={mode};
  c.model={element:"der-axial",integrator:"imex-axial"};
  c.environment.seabed={enabled:true,grid_path:"terrain.dat"};
  c.contact={normal:{stiffness:3000,damping:0}};
  const blocked=()=>fails(c).filter(i=>i.path==="initialization.mode");
  assert.equal(blocked().length,0);
  c.contact.friction={enabled:true,static_coefficient:.5};
  assert.equal(blocked().length,1);
  c.environment.seabed={enabled:true,z:-10};
  assert.equal(blocked().length,0);
  c.boundary={kind:"prescribed-motion",tow_point:{position:[0,0,0],
    motion:{kind:"sinusoidal",amplitude:[.01,0,0],frequency_hz:1,phase:0}}};
  assert.equal(blocked().length,1);
  c.boundary.tow_point.motion.phase=Math.PI/2;
  assert.equal(blocked().length,0);
  c.boundary.tow_point.motion={kind:"constant-velocity",velocity:[.1,0,0]};
  assert.equal(blocked().length,1);
  c.boundary.tow_point.motion={kind:"fixed"};
  c.tow_connection={kind:"applied-bending-moment",applied_moment:[0,.03,0]};
  assert.equal(blocked().length,1);
  c.line.EI=.1;
  c.model.element="der-axial-bending";
  assert.equal(blocked().length,0);
});
test("failed solver steps show the trial location without replacing the diagnostic", () => {
  const monitor=vm.createContext({});
  vm.runInContext(fs.readFileSync(path.join(root,"run_monitor.js"),"utf8"),monitor);
  const message="non-finite state: step=13 time_s=1.3 node=1 field=external_force";
  const text=monitor.solverFailureText(message);
  assert.match(text,/第 13 步.*1\.3 s.*节点 #1.*外力模长/);
  assert.ok(text.endsWith(message));
  assert.match(monitor.solverFailureText("max_steps reached before t_end"),/最大步数/);
  assert.equal(monitor.solverFailureText("other error"),"other error");
});
test("step budget blocks impossible runs without rounding up exact multiples", () => {
  const c=ctx.createCase("fixed");
  const budget = time => fails({...c,time}).filter(i=>i.path==="time.max_steps");
  const time={dt:.1,t_end:12,max_steps:100};
  assert.match(budget(time)[0].message,/100 步.*10 s.*120 步/);
  assert.equal(budget({...time,max_steps:120}).length,0);
  assert.equal(budget({...time,t_end:12.001,max_steps:120}).length,1);
  assert.equal(budget({...time,max_steps:null}).length,0);
  assert.equal(budget({dt:.01,t_end:.07,max_steps:7}).length,0);
  assert.equal(budget({...time,max_steps:2147483648}).length,1);
});
test("stiff 10 m line: advice does not change inputs or replace hard step budget checks", () => {
  const c=ctx.createCase("fixed");
  Object.assign(c.line,ctx.solidMaterial({rho:7900,diameter_mm:10,modulus_gpa:230000,
    water_density:1025,element:"der-axial",route:"line"}));
  c.geometry={line_length:10,ds:1,initial:{kind:"vertical-down"}};
  c.model={element:"der-axial",integrator:"imex-axial",compression:"tension-only"};
  c.time={dt:.1,t_end:12,max_steps:100};
  c.output={history_interval:1};
  c.boundary={kind:"prescribed-motion",tow_point:{position:[0,0,0],
    motion:{kind:"sinusoidal",amplitude:[4,0,0],frequency_hz:.1}}};
  const before=copy(c), a=ctx.timeStepAdvice(c);
  assert.equal(a.reason,"轴向波");
  assert.equal(a.recommended,2e-6);
  assert.equal(a.half,1e-6);
  assert.equal(a.currentSteps,120);
  assert.equal(a.steps,6000000);
  assert.equal(a.frames,6000001);
  assert.ok(Math.abs(a.candidates[0].waveSpeed-170628.03)<.01);
  assert.equal(a.candidates.find(x=>x.label==="拖点周期").seconds,.25);
  const issues=ctx.inputChecks(c,{});
  assert.ok(issues.some(i=>i.path==="time.dt" && i.level==="warn" && /0.000002 s/.test(i.message)));
  assert.ok(issues.some(i=>i.path==="time.max_steps" && i.level==="fail"));
  assert.deepEqual(copy(c),before);
  delete c.time.max_steps;
  assert.equal(ctx.inputChecks(c,{}).filter(i=>i.level==="fail").length,0);
  c.time.dt=a.recommended;
  assert.ok(!ctx.inputChecks(c,{}).some(i=>i.path==="time.dt"));
  assert.equal(ctx.timeStepAdvice(c).recommended,a.recommended);
});
test("time scales follow actual mesh, tangent stiffness, mass, bending and drag", () => {
  const c=ctx.createCase("fixed");
  c.geometry={line_length:10,ds:3};
  c.line={mass_per_length:1,EA:10000};
  const axial=()=>ctx.timeStepAdvice(c).candidates.find(x=>x.label==="轴向波");
  assert.equal(axial().h,2.5);
  const t=axial().seconds;
  c.geometry.ds=1.25;
  assert.equal(axial().seconds,t/2);
  c.line.EA=40000;
  assert.equal(axial().seconds,t/4);
  c.line.mass_per_length=4;
  assert.equal(axial().seconds,t/2);
  c.line.EA=ctx.axialTable([[0,0],[1,100],[2,500]]);
  assert.equal(axial().stiffness,40000);
  assert.equal(axial().seconds,t/2);
  c.line.EA.points[2].strain=.01;
  assert.equal(ctx.timeStepAdvice(c),null);
  c.model={element:"der-axial-bending"};
  Object.assign(c.line,{EA:100,EI:1e6});
  assert.equal(ctx.timeStepAdvice(c).reason,"弯曲");
  c.line.EI=0;
  c.environment={water:{current:{velocity:[10,0,0]}}};
  assert.equal(ctx.timeStepAdvice(c).reason,"阻尼与水阻");
  c.geometry.ds=0;
  assert.equal(ctx.timeStepAdvice(c),null);
});
test("per-section reference lengths, short payout edges and quadratic knots", () => {
  const c=ctx.createCase("fixed");
  c.geometry={line_length:2,ds:1,initial:{kind:"polyline",positions:[[0,0,0],[0,0,-1],[0,0,-2]],
    rest_lengths:[.25,1.75]}};
  c.line={mass_per_length:1,EA:100,materials:[{name:"A",EA:100},{name:"B",EA:10000}],
    sections:[{material:"A",end:.25},{material:"B",end:2}]};
  const axial=()=>ctx.timeStepAdvice(c).candidates.find(x=>x.label==="轴向波");
  assert.equal(axial().name,"B");
  assert.equal(axial().h,1.75);
  assert.equal(axial().waveSpeed,100);
  c.line={mass_per_length:1,EA:100};
  c.geometry={line_length:10,ds:1};
  c.topology={kind:"payout-retrieval",payout_retrieval:{speed:.05,min_first_edge_length:.2}};
  assert.equal(axial().h,.2);
  c.model={element:"quadratic-rod"};
  c.geometry={material_knots:[0,.25,.375,1]};
  assert.equal(axial().h,.125);
  c.time={dt:.01,t_end:.12345};
  const a=ctx.timeStepAdvice(c);
  assert.ok(Math.abs(c.time.t_end/a.recommended-a.steps)<1e-10);
});
test("unusually large modulus suggests checking MPa without changing EA", () => {
  const c=ctx.createCase("fixed");
  const recipe={rho:7900,diameter_mm:10,water_density:1025,modulus_gpa:230000,element:"der-axial",route:"line"};
  Object.assign(c.line,ctx.solidMaterial(recipe));
  const before=copy(c);
  assert.match(ctx.materialWarnings(c.line,10,false,230000)[0].message,/230000 MPa.*230 GPa/);
  assert.ok(ctx.inputChecks(c,{}).some(x=>x.path==="line.EA" && x.level==="warn" && /230000 GPa/.test(x.message)));
  assert.deepEqual(copy(c),before);
  Object.assign(c.line,ctx.solidMaterial({...recipe,modulus_gpa:230}));
  assert.ok(!ctx.inputChecks(c,{}).some(x=>x.path==="line.EA"));
});
test("F25-3d: manual and CSV curves agree, use percent once and do not extrapolate", () => {
  const header="strain_percent,force_N\n";
  const table=ctx.parseAxialCsv("\uFEFF"+(header+"0,0\n1,100\n2,250\n").replaceAll("\n","\r\n"));
  assert.deepEqual(copy(table),copy(ctx.axialTable([[0,0],[1,100],[2,250]])));
  assert.equal(table.points[2].strain,.02);
  for (const [force,value] of [[-1,null],[0,0],[100,.01],[175,.015],[250,.02],[251,null]])
    assert.equal(ctx.strainAtForce(table,force),value);
  for (const bad of ["strain,force_N\n0,0\n1,10","force_N,strain_percent\n0,0\n1,10",
    ...["0,0","0,0\n\n1,1","0,1\n1,2","0,0\n2,10\n1,12","0,0\n1,10\n1,11",
      "0,0\n1,10\n2,10","0,0\n1,","0,0\n2,10,N","0,0\n1%,10","0,0\n1e-400,1",
      "0,0\n1,Infinity","0,0\n1,1e308","0,0\n1,=5+5"].map(x=>header+x)])
    assert.throws(()=>ctx.parseAxialCsv(bad));
  const rows=Array.from({length:256},(_,i)=>[i,i]);
  assert.equal(ctx.axialTable(rows).points.length,256);
  assert.throws(()=>ctx.axialTable([...rows,[256,256]]));
  assert.throws(()=>ctx.checkAxialCurve({...table,extrapolate:true}));
});
test("F25-3d: protect curve laws on model and scalar sweep paths", () => {
  const c=ctx.createCase("fixed");
  c.line.EA=ctx.axialTable([[0,0],[1,100],[2,250]]);
  c.model.integrator="imex-axial";
  c.model.imex_axial_nonlinear_enabled=true;
  for (const element of ["der-axial","centerline-lumped","der-axial-bending"]) {
    c.model.element=element;
    ctx.checkCurveModel(c);
    assert.ok(!ctx.sweepFields(c).some(x=>x.key==="line.EA"));
  }
  for (const [path,value] of [["model.integrator","xpbd"],["model.imex_axial_nonlinear_enabled",false],
    ["model.compression","bilinear"],["contact.friction.enabled",true],["boundary.kind","moving"]]) {
    const other=copy(c);
    ctx.put(other,path,value);
    assert.throws(()=>ctx.checkCurveModel(other),path);
  }
  const wet=ctx.convertRoute(load("f18_fixed_wet/still_unload.json"),"wet");
  wet.model={element:"quadratic-rod",axial_strain:"pointwise"};
  wet.line.EA=c.line.EA;
  ctx.checkCurveModel(wet);
  wet.model.axial_strain="linear-projection";
  assert.throws(()=>ctx.checkCurveModel(wet),/pointwise/);
});
test("F25: solid material uses mm, GPa and SI equivalents for each supported element", () => {
  const area = Math.PI * .01**2 / 4;
  const close = (a,b) => assert.ok(Math.abs(a-b) <= 1e-13*Math.abs(b), a+" vs "+b);
  const base = {rho:7900, diameter_mm:10, modulus_gpa:200};
  for (const [element,route] of [["der-axial","line"],["centerline-lumped","line"],
    ["der-axial-bending","line"],["quadratic-rod","dry"],["quadratic-rod","wet"]]) {
    const d={...base,element,route};
    if (route!=="dry") d.water_density=1000;
    const line=ctx.solidMaterial(d);
    close(line.mass_per_length,7900*area);
    close(line.EA,2e11*area);
    if (element==="der-axial-bending" || route!=="line")
      assert.ok(Math.abs(line.EI-98.17477042468103)<1e-10);
    else assert.equal(line.EI,undefined);
    if (route==="dry") {
      assert.deepEqual(Object.keys(line),["mass_per_length","EA","EI"]);
      assert.throws(()=>ctx.solidMaterial({...d,water_density:1025}));
    } else {
      assert.equal(line.diameter,.01);
      close(line.wet_weight_per_length,6900*9.81*area);
      assert.equal(ctx.solidMaterial({...d,rho:1000}).wet_weight_per_length,0);
      assert.ok(ctx.solidMaterial({...d,rho:800}).wet_weight_per_length<0);
    }
    for (const bad of [{rho:0},{rho:true},{diameter_mm:1e-300},{diameter_mm:-1},{modulus_gpa:1e308},
      {element:"unknown"},{EA:100},{rho:NaN}]) assert.throws(()=>ctx.solidMaterial({...d,...bad}));
  }
});
test("F25-2: reject missing properties, preserve overrides and allow neutral or buoyant wet lines", () => {
  const c=ctx.createCase("fixed");
  const def={mode:"equivalent",mass_per_length:.8,EA:1e5};
  assert.throws(()=>ctx.materialTarget(c,def),/湿重/);
  Object.assign(def,{diameter:.015,wet_weight_per_length:0});
  assert.equal(ctx.materialTarget(c,def).line.wet_weight_per_length,0);
  c.model.element="der-axial-bending";
  assert.throws(()=>ctx.materialTarget(c,def),/EI/);
  Object.assign(def,{EI:2,wet_weight_per_length:-.5});
  const overrides={damping_per_length:.25,materials:[{name:"A",EA:1e6}],sections:[{material:"A",end:3}]};
  Object.assign(c.line,copy(overrides));
  const before=copy(c);
  const target=ctx.materialTarget(c,def);
  assert.deepEqual(copy(c),before);
  Object.assign(c.line,target.line);
  assert.equal(c.line.wet_weight_per_length,-.5);
  for (const [key,value] of Object.entries(overrides)) assert.deepEqual(c.line[key],value);
  assert.throws(()=>ctx.checkMaterialDefinition({...def,damping_per_length:10}));
});
test("F25-2: solid binding is checked against the receiving water density and derived values", () => {
  const c=ctx.createCase("fixed");
  const source={definition:{mode:"solid",rho:1025,diameter_mm:12,modulus_gpa:5}};
  ctx.put(c,"environment.water.rho",1025);
  const {recipe,line}=ctx.materialTarget(c,source.definition);
  Object.assign(c.line,line);
  assert.equal(line.wet_weight_per_length,0);
  ctx.verifyMaterialSnapshot(c,{recipe,source});
  ctx.put(c,"environment.water.rho",1000);
  assert.throws(()=>ctx.verifyMaterialSnapshot(c,{recipe,source}));
  assert.ok(ctx.materialTarget(c,source.definition).line.wet_weight_per_length>0);
});
test("F25: equivalent inputs are never inferred from diameter or auto-corrected", () => {
  const c=ctx.createCase("fixed");
  Object.assign(c.line,{diameter:0.003,mass_per_length:1,wet_weight_per_length:-20});
  const before=copy(c);
  assert.equal(ctx.materialWarnings(c.line,10).length,0);
  assert.deepEqual(copy(c),before);
  c.line.wet_weight_per_length=20;
  assert.ok(ctx.inputChecks(c,{}).some(i=>i.level==="warn" && i.message.includes("湿重超过自重")));
  assert.equal(ctx.materialWarnings(c.line,10,true).length,0);
  c.line.mass_per_length=7900;
  assert.ok(ctx.materialWarnings(c.line,10)[0].message.includes("79000 kg"));
  c.line.materials=[{name:"A",mass_per_length:1,wet_weight_per_length:20}];
  c.line.sections=[{material:"A",end:c.geometry.line_length}];
  assert.ok(ctx.inputChecks(c,{}).some(i=>i.path==="line.sections" && i.message.includes("A：湿重超过自重")));
});
test("physical grid spacing edits are not viewport grid switches", () => {
  const matches = vm.runInNewContext(
    fs.readFileSync(path.join(root,"agent_view.js"),"utf8") + "\nagentView.matches",
    {state:{tab:"model"}});
  for (const q of ["缆上的网格间距减半，再把水流改成沿 X 正方向每秒 0.1 米，剩下的照旧。",
                   "将网格间距改成 0.15 m","网格大小改成 250 mm"]) {
    assert.equal(matches(q), false, q);
  }
  for (const q of ["显示视窗网格","把网格隐藏","打开来流方向"]) {
    assert.equal(matches(q), true, q);
  }
});

function blankInput() {
  return {
    "geometry.line_length":10, "geometry.initial.kind":"vertical-down", "geometry.ds":0.5,
    "model.element":"der-axial", "boundary.kind":"fixed", ...ctx.blankSuggestions("boundary", {}),
    "line.mass_per_length":1, "line.wet_weight_per_length":0, "line.diameter":0.05, "line.EA":1000,
    "line.damping_per_length":0, "environment.water.current.kind":"still",
    ...ctx.blankSuggestions("water", {}), "time.dt":0.001, "time.t_end":1, "output.history_interval":0,
  };
}
test("endpoint line maps 3D positions to the existing solver shape, not a tip constraint",()=>{
  const values={...blankInput(),"geometry.initial.kind":"endpoints","geometry.length_mode":"auto",
    "geometry.end.0":-2,"geometry.end.1":6,"geometry.end.2":-13,
    "boundary.tow_point.position.0":1,"boundary.tow_point.position.1":2,"boundary.tow_point.position.2":-1};
  const {preview,endpoint,config}=ctx.inspectBlank(values);
  assert.equal(preview.length,13);
  assert.equal(preview.count,26);
  assert.equal(endpoint.strain,0);
  assert.deepEqual(copy(config.geometry.initial),{kind:"horizontal-x",tip_offset:[-16,4,-12]});
  assert.deepEqual(copy(config.boundary),{kind:"fixed",tow_point:{position:[1,2,-1],motion:{kind:"fixed"}}});
  for (const name of ["der-axial","centerline-lumped","der-axial-bending"]) {
    config.model.element=name;
    const mesh=ctx.initialPositions(config,{});
    assert.deepEqual(copy(mesh.at(0)),[1,2,-1]);
    assert.deepEqual(copy(mesh.at(13)),[-.5,4,-7]);
    assert.deepEqual(copy(mesh.at(26)),[-2,6,-13]);
  }
});
test("endpoint length, pretension and invalid geometry are checked before creating a draft",()=>{
  const input={...blankInput(),"geometry.initial.kind":"endpoints","geometry.length_mode":"specified",
    "geometry.end.0":8,"geometry.end.1":0,"geometry.end.2":-6,"geometry.line_length":9.9};
  const result=ctx.inspectBlank(input);
  assert.equal(result.config.geometry.line_length,9.9);
  assert.ok(Math.abs(result.endpoint.strain-1/99)<1e-12);
  assert.ok(ctx.initialPositions(result.config,{}).at(20).every((v,i)=>Math.abs(v-[8,0,-6][i])<1e-12));
  for (const changes of [{"geometry.line_length":12},{"geometry.line_length":0},{"geometry.ds":1e-9},
    {"geometry.end.0":0,"geometry.end.2":0},{"geometry.end.1":null},{"geometry.end.2":Infinity},
    {"geometry.length_mode":"bad"},{"boundary.tow_point.position.2":"invalid"}]) {
    const bad=ctx.inspectBlank({...input,...changes});
    assert.equal(bad.config,null);
    assert.ok(bad.issues.some(x=>x.level==="fail"));
  }
});
test("named materials follow reference length, including repeated profiles and remeshing",()=>{
  const example=load("f23_material_sections/two_materials.json");
  assert.deepEqual(copy(fails(example)),[]);
  assert.equal(ctx.sectionSummary(example).mass,7);
  const c=ctx.inspectBlank(blankInput()).config;
  c.line.materials=[{name:"A"},{name:"B",EA:2000,mass_per_length:3,wet_weight_per_length:-.5}];
  c.line.sections=[{end:2,material:"A"},{end:7.5,material:"B"},{end:10,material:"A"}];
  assert.deepEqual(copy(fails(c)),[]);
  const totals=ctx.sectionSummary(c);
  assert.equal(totals.mass,21);
  assert.equal(totals.weight,-2.75);
  assert.deepEqual(copy(totals.ranges.map(r=>r.EA)),[1000,2000,1000]);
  const [scan]=ctx.sweepPlan(c,[{key:"geometry.ds",values:[.66]},{key:"line.EA",values:[1200]}]);
  assert.equal(scan.error,"");
  assert.deepEqual(copy(ctx.sectionSummary(scan.config).ranges.map(r=>r.EA)),[1200,2000,1200]);
  c.line.materials[0].EA=500;
  assert.ok(!ctx.sweepFields(c).some(f=>f.key==="line.EA"));
  c.line.sections[0].end=3.37;
  assert.ok(fails(c).some(e=>e.path==="line.sections"));
  const {config,after}=ctx.planRemesh(c,.5,{kind:"uniform",breaks:[]},{});
  assert.deepEqual(copy(fails(config)),[]);
  assert.equal(after.station(7),3.37);
  assert.deepEqual(copy(c.line),copy(config.line));
});
test("incomplete, invalid or unsupported section assignments cannot silently fall back",()=>{
  for (const change of [
    c=>delete c.line.sections, c=>c.line.sections[0].material="C",
    c=>c.line.sections[1].end=2, c=>c.line.sections[1].end=1,
    c=>c.line.materials[1].name="A", c=>c.line.materials[1].EA=0,
    c=>c.line.materials[1].EI=.01, c=>c.line.materials[1].CD=1,
    c=>c.topology.kind="payout-retrieval",
  ]) {
    const c=load("f23_material_sections/two_materials.json");
    change(c);
    assert.ok(fails(c).some(e=>e.path==="line.sections"),String(change));
  }
});
test("static remesh pins arbitrary load stations, checks fixed IDs and preserves the source",()=>{
  const c=ctx.inspectBlank(blankInput()).config;
  const key="loads.nodal_forces.0";
  c.loads={nodal_forces:[{node:20,force:[0,0,-20]}],
    distributed_forces:["material","fairlead"].map(reference=>({reference,s0:1.24,s1:2.26,force_per_length:[0,0,2]}))};
  const prior=copy(c);
  const plan=kind=>ctx.planRemesh(c,.6,{kind:"local",start:2,end:4,fine:.13,breaks:[6.37]},{[key]:{kind,s:2.51}});
  const {config,after,bindings}=plan("material");
  assert.deepEqual(copy(c),prior);
  assert.deepEqual(copy(config.loads.distributed_forces),prior.loads.distributed_forces);
  const stations=Array.from({length:after.count+1},(_,i)=>after.station(i));
  for(const s of [1.24,2.26,2.51,6.37]) assert.ok(stations.some(x=>Math.abs(x-s)<1e-11));
  assert.equal(after.station(bindings[key].node),2.51);
  assert.equal(fails(config).length,0);
  assert.equal(plan("head").bindings[key].node,0);
  assert.equal(plan("node").bindings[key].node,20);
  assert.equal(plan("tip").bindings[key].node,after.count);
  assert.throws(()=>ctx.verifyMeshInfo(config,{bindings:{[key]:{...bindings[key],s:3}}}),/不符/);
  assert.throws(()=>ctx.planRemesh(c,2,{kind:"uniform",breaks:[]},{[key]:{kind:"node"}}),/没有节点/);
  assert.throws(()=>ctx.planRemesh(c,.1,{kind:"uniform",breaks:[11]},{[key]:{kind:"tip"}}),/超出/);
  assert.throws(()=>ctx.planRemesh(c,.1,{kind:"uniform",breaks:[]},{}),/确认/);
  for (const bad of [[],[10],config.geometry.initial.rest_lengths.map(x=>x*2)]) {
    const invalid=copy(config);
    invalid.geometry.initial.rest_lengths=bad;
    assert.ok(fails(invalid).length);
  }
});
test("graded spacing grows and can be coarsened without retaining obsolete nodes",()=>{
  const c=ctx.inspectBlank(blankInput()).config;
  const {config,after}=ctx.planRemesh(c,.5,{kind:"graded",end:3,fine:.1,breaks:[]},{});
  const h=config.geometry.initial.rest_lengths;
  // 13 intervals: round up the integrated density to respect the spacing cap.
  assert.ok(Math.abs(h[0]-.75*Math.expm1(Math.log(5)/13))<1e-12 && after.max<=.5+1e-12);
  for(let i=1;after.station(i+1)<3;i++) assert.ok(h[i]>h[i-1]);
  assert.equal(ctx.planRemesh(config,1,{kind:"uniform",breaks:[]},{}).after.count,10);
  assert.throws(()=>ctx.planRemesh(c,1e-9,{kind:"uniform",breaks:[]},{}),/100000/);
  assert.throws(()=>ctx.planRemesh(ctx.createCase("dry"),.1,{kind:"uniform",breaks:[]},{}),/定长/);
});
test("source curvature refinement is local; reproduction preserves exact nonuniform intervals",()=>{
  const line=vm.runInContext("Centerline",ctx);
  const src=line.parse("0,0,0\n1,0,0\n2,0,0\n2,0,-2");
  for(const mode of ["specified","unstrained"]) {
    const transform={method:"arc-chord-v1",unit:"m",frame:"global",head:"first",tow:[0,0,0],ds:.5,
      rest_mode:mode,...(mode==="specified"?{rest_length:3.8}:{})};
    const c=ctx.inspectBlank(blankInput()).config;
    c.geometry=line.reproduce(src,transform);
    const {recipe,config,after}=ctx.planRemesh(c,.5,{kind:"curvature",fine:.1,threshold:.5,breaks:[.37]}, {},src,transform);
    assert.deepEqual(copy(line.reproduce(src,recipe)),copy(config.geometry));
    assert.equal(fails(config).length,0);
    assert.ok(after.count>9 && after.count<35 && after.min<.11 && after.max>.3);
    assert.ok(config.geometry.initial.positions.some(p=>p[0]===2 && Math.abs(p[2])<1e-10));
    assert.ok(Math.abs(after.station(1)-.37)<1e-11);
  }
});
test("polyline: mesh stations, load locations and input guards follow the actual imported nodes", () => {
  const c = ctx.inspectBlank(blankInput()).config;
  c.geometry = {line_length:1.5, ds:1, initial:{
    kind:"polyline", rest_mode:"unstrained", positions:[[0,0,0],[1,0,0],[1,0,-.5]]}};
  assert.equal(fails(c).length, 0);
  const mesh = ctx.initialPositions(c, {});
  assert.equal(mesh.count, 2);
  assert.equal(mesh.station(1), 1);
  assert.deepEqual(Array.from(mesh.atDistance(1.25)), [1,0,-.25]);
  assert.ok(!ctx.sweepFields(c).some(x=>x.key === "geometry.ds"));
  assert.ok(!ctx.inputParameters(c).has("geometry.initial.kind"));
  for (const [key, value] of [
    ["geometry.initial.positions", [[0,0,0],[0,0,0]]],
    ["geometry.initial.positions", [[0,0,0],[NaN,1,1]]],
    ["geometry.initial.kind","horizontal-x"], ["geometry.initial.rest_mode","bad"],
    ["geometry.initial.tip_offset",[0,0,0]], ["boundary.tow_point.position",[1e-8,0,0]],
    ["geometry.ds",.8], ["geometry.line_length",1.6], ["model.element","quadratic-rod"],
    ["topology.kind","payout-retrieval"], ["boundary.tow_point.motion.kind","constant-velocity"],
  ]) {
    const bad = copy(c);
    ctx.put(bad, key, value);
    assert.ok(fails(bad).length, key);
  }
  c.geometry.initial.rest_mode = "specified";
  c.geometry.line_length = 1.6;
  assert.equal(fails(c).length, 0);
  const strained = ctx.initialPositions(c, {});
  assert.equal(strained.station(1), .8);
  assert.deepEqual(Array.from(strained.atDistance(.4)), [.5,0,0]);
  assert.match(ctx.comparisonGeometry(c), /外部折线.*2 单元/);
});
test("F28 cards: all six steps round trip without editing applied fields", () => {
  const choices=vm.runInContext("blankChoices",ctx);
  const values=blankInput(), applied={};
  const groups=ctx.inspectBlank(values).groups;
  assert.deepEqual(Object.keys(groups),["geometry","material","model","boundary","water","time"]);
  for (const [step,paths] of Object.entries(groups)) {
    const fields=Object.fromEntries(paths.map(k=>[k,{raw:String(values[k]),source:"user",
      unit:choices[k]?"":ctx.blankUnit(k)}]));
    const card=copy({version:1,guide:"blank",step,fields});
    const before=copy(applied);
    ctx.blankCardStep(applied,card);
    const submitted=copy(ctx.blankCardStep(applied,card,true)).fields;
    assert.deepEqual(applied,before);
    for (const k of paths) {
      const vector=k.startsWith("boundary.tow_point.position.");
      assert.equal(vector?submitted["boundary.tow_point.position"][+k.at(-1)]:submitted[k],values[k],k);
      applied[k]=values[k];
    }
  }
  assert.deepEqual(copy(ctx.inspectBlank(applied).config),copy(ctx.inspectBlank(values).config));
});

test("F28 cards: incomplete and hidden fields, units and default provenance",()=>{
  const key="environment.water.current.kind", v="environment.water.current.velocity.";
  const base=blankInput();
  delete base[key];
  const card={step:"water",fields:{[key]:{raw:"constant",source:"user",unit:""}}};
  const speed={source:"user",unit:"m/s"};
  for (const raw of ["-","1e","1e-","."]) {
    card.fields[v+0]={...speed,raw};
    ctx.blankCardStep(base,card);
    assert.throws(()=>ctx.blankCardStep(base,card,true),/有效数字/);
  }
  card.fields[v+0].raw="0.500";
  assert.throws(()=>ctx.blankCardStep(base,card,true),/XYZ/);
  for (const i of [1,2]) card.fields[v+i]={...speed,raw:"0"};
  assert.deepEqual(copy(ctx.blankCardStep(base,card,true).fields[v.slice(0,-1)]),[.5,0,0]);
  card.fields[v+0].source="default";
  assert.throws(()=>ctx.blankCardStep(base,card),/建议值/);
  card.fields[v+0]={...speed,raw:"2",unit:"m"};
  assert.throws(()=>ctx.blankCardStep(base,card),/单位/);
  card.fields[v+0].unit="m/s";
  card.fields[key].raw="still";
  assert.throws(()=>ctx.blankCardStep(base,card),/跨步骤/);
});

test("blank: no implicit physics, including zeros and false", () => {
  assert.equal(ctx.inspectBlank({}).issues.length, 6);
  const values = blankInput(), {config, groups} = ctx.inspectBlank(values);
  assert.equal(config.line.wet_weight_per_length, 0);
  assert.equal(config.line.damping_per_length, 0);
  assert.equal(config.line.added_mass_enabled, false);
  assert.equal(config.output.history_interval, 0);
  for (const path of Object.values(groups).flat()) {
    const incomplete = {...values};
    delete incomplete[path];
    assert.equal(ctx.inspectBlank(incomplete).config, null, path);
    assert.ok(ctx.inspectBlank(incomplete).problems[path], path);
  }
  assert.deepEqual(copy(ctx.blankSuggestions("material", values)), {});
  assert.equal(ctx.inspectBlank({...values,"line.wet_weight_per_length":-2}).config.line.wet_weight_per_length, -2);
});
test("blank: invalid fields and incomplete conditional groups cannot produce inputs", () => {
  const v = blankInput();
  for (const [path, value] of Object.entries({
    "geometry.initial.kind":"custom", "geometry.line_length":-1, "geometry.ds":1e-8,
    "line.mass_per_length":0, "line.EA":NaN, "line.diameter":0, "line.Cd_t":-1,
    "line.damping_per_length":-0.5, "environment.water.rho":0, "line.added_mass_enabled":"false",
    "time.dt":Infinity, "time.t_end":0, "output.history_interval":1.5,
  })) {
    const check = ctx.inspectBlank({...v, [path]:value});
    assert.equal(check.config, null, path);
    assert.ok(check.problems[path], path);
  }
  const partial = ctx.inspectBlank({...v, "environment.water.current.kind":"constant", "line.added_mass_enabled":true});
  assert.equal(partial.preview.count, 20);
  assert.equal(partial.config, null);
  assert.equal(Object.keys(partial.problems).length, 5);
  const center = ctx.inspectBlank({...v, "geometry.ds":0});
  assert.equal(center.preview.count, 0);
  assert.deepEqual(copy(center.preview.end), [0,0,-10]);
  assert.equal(ctx.inspectBlank({...v, "boundary.tow_point.position.2":"-"}).preview, null);
});
test("batch preview: deterministic product, velocities, and isolated snapshots",()=>{
  const source=ctx.createCase("fixed"), before=copy(source);
  const rows=ctx.sweepPlan(source,[
    {key:"environment.water.current.velocity.0",values:ctx.sweepValues("0， 1e-1")},
    {key:"time.dt",values:[0.01,0.005]}]);
  assert.deepEqual(copy(rows.map(r=>r.values)),[[0,0.01],[0,0.005],[0.1,0.01],[0.1,0.005]]);
  assert.equal(rows[0].config.environment.water.current.kind,"still");
  assert.equal(rows[2].config.environment.water.current.kind,"constant");
  assert.ok(rows.every(r=>!r.error));
  assert.deepEqual(copy(source),before);
});
test("spring rest length is optional, editable and non-negative",()=>{
  const c=ctx.createCase("fixed");
  const path="loads.spring_dampers.0.rest_length";
  c.loads={spring_dampers:[{node:20,anchor:[1,0,-5],stiffness:100,damping:2}]};
  assert.deepEqual(copy(fails(c)),[]);
  const updated=ctx.previewInput(c,[{path,value:1}]).config;
  assert.equal(updated.loads.spring_dampers[0].rest_length,1);
  assert.ok(!Object.hasOwn(c.loads.spring_dampers[0],"rest_length"));
  for(const value of [-1,Infinity,"1"]) {
    updated.loads.spring_dampers[0].rest_length=value;
    assert.ok(fails(updated).length>0);
  }
});
test("sweep mesh requires confirmed bindings even for the old last node",()=>{
  const c=ctx.createCase("fixed");
  c.loads={nodal_forces:[{node:20,force:[0,0,-1]}],spring_dampers:[
    {node:20,anchor:[1,0,0],stiffness:3,damping:0,rest_length:1.25}]};
  const axes=[{key:"geometry.ds",values:[0.5]}];
  const remesh={bindings:{"loads.nodal_forces.0":{kind:"tip",node:20,s:5},
    "loads.spring_dampers.0":{kind:"tip",node:20,s:5}}};
  assert.match(ctx.sweepPlan(c,axes)[0].error,/确认/);
  const [r]=ctx.sweepPlan(c,axes,remesh);
  assert.equal(r.error,"");
  assert.equal(r.config.loads.nodal_forces[0].node,10);
  assert.equal(r.config.loads.spring_dampers[0].node,10);
  assert.equal(r.config.loads.spring_dampers[0].rest_length,1.25);
  assert.equal(c.loads.nodal_forces[0].node,20);
  c.loads.nodal_forces[0].node=4;
  assert.match(ctx.sweepPlan(c,axes,remesh)[0].error,/确认/);
  remesh.bindings["loads.nodal_forces.0"]={kind:"material",node:4,s:1};
  assert.equal(ctx.sweepPlan(c,axes,remesh)[0].config.loads.nodal_forces[0].node,2);
});
test("batch parameters cannot bypass supported fields, combination count or numeric checks",()=>{
  const source=ctx.createCase("dry");
  for (const key of ["geometry.ds","environment.water.current.velocity.0","__proto__.bad","model.element"])
    assert.throws(()=>ctx.sweepPlan(source,[{key,values:[0.5]}]));
  const axis={key:"time.dt",values:[0.001]};
  assert.throws(()=>ctx.sweepPlan(source,[axis,axis]));
  for (const values of [[],[0,0],[NaN],Array.from({length:33},(_,i)=>i)])
    assert.throws(()=>ctx.sweepPlan(source,[{...axis,values}]));
  for (const text of ["","0,","-","0x123","1e309"]) assert.throws(()=>ctx.sweepValues(text));
  assert.ok(ctx.sweepPlan(source,[{...axis,values:[-1]}])[0].error);
});
test("platform pose: circular offset, natural cubic heave and independent cable head", () => {
  const config = load("f05_platform_pose/rotation.json");
  const motion = config.boundary.tow_point.motion;
  const pose = ctx.platformTrajectory(motion);
  assert.equal(pose(-0.1), null);
  assert.equal(pose(1.1), null);
  for (const t of [0,0.125,0.5,1]) {
    const p = pose(t);
    assert.ok(Math.abs(p.port.x-1-0.6*Math.cos(0.3+0.3*t))<1e-12);
    assert.ok(Math.abs(p.port.y+2-0.6*Math.sin(0.3+0.3*t))<1e-12);
  }
  const f = {time: 0.5, nodes: [{x:1,y:-2,z:0.25}]};
  ctx.attachPlatformFrames([f], config);
  assert.equal(f.platform.mismatch, true);
  assert.ok(Math.abs(f.platform.gap-0.6)<1e-12);
  assert.equal(f.nodes[0].x, 1);
  motion.offset_body = [0,0,0];
  ctx.attachPlatformFrames([f],config);
  assert.equal(f.platform.gap,0);
  const simple = {time: 0.5, nodes:f.nodes};
  ctx.attachPlatformFrames([simple],ctx.createCase("fixed"));
  assert.equal(simple.platform, undefined);
  const heave = ctx.platformTrajectory({offset_body:[0,0,0],
    samples:[0,1,0].map((z,time)=>({time,position:[0,0,z],rpy_rad:[0,0,0]}))});
  assert.equal(heave(0.5).center.z,0.6875);
  assert.deepEqual(copy(fails(ctx.createCase("platform"))),[]);
});
test("repository cases: preserve JSON and only edit selected field", () => {
  const list = fs.readdirSync(cases, { recursive: true }).filter((f) => f.endsWith(".json"));
  assert.ok(list.length >= 39);
  for (const file of list) {
    const c = load(file),
      draft = ctx.parseInput(JSON.stringify(c), ctx.WorkbenchLib.visit);
    assert.deepEqual(copy(fails(draft)), [], file);
    assert.deepEqual(copy(draft), c);
    ctx.put(draft, "time.dt", 0.00015625);
    assert.deepEqual(copy(draft), { ...c, time: { ...c.time, dt: 0.00015625 } });
  }
  assert.throws(() => ctx.parseInput('{"time":{"dt":2,"dt":1}}', ctx.WorkbenchLib.visit), /重复/);
  assert.throws(() => ctx.parseInput('{"line_length":1}', ctx.WorkbenchLib.visit), /嵌套/);
});
test("preserve explicit zero and both end forces on route change", () => {
  assert.equal(ctx.factor({ kind: "constant", scale: 0 }, 1), 0);
  const fn = { kind: "ramp", t0: 5, t1: 10, start_scale: 1, end_scale: 0 };
  assert.deepEqual(
    [5, 7.5, 10].map((t) => 25 * ctx.factor(fn, t)),
    [25, 12.5, 0],
  );
  const c = load("f18_fixed_wet/still_unload.json"),
    wet = ctx.convertRoute(c, "wet");
  assert.equal(c.model.element, "der-axial-bending-bilinear");
  assert.equal(wet.model.element, "quadratic-rod-bilinear");
  assert.equal(wet.model.integrator, undefined);
  assert.deepEqual(wet.loads, c.loads);
  assert.equal(wet.loads.nodal_forces.length, 2);
  assert.deepEqual(copy(fails(wet)), []);
  const contact = { contact: { friction: { enabled: true } } };
  assert.equal(ctx.friction(contact)[0][0], 0.3);
  contact.contact.friction.static_coefficient = 0;
  assert.equal(ctx.friction(contact)[0][0], 0);
});
test("graded stations respect the initial first edge, coarse tail and loaded node range", () => {
  const c = load("8c_fairlead_mesh/case.json");
  const p = c.topology.payout_retrieval;
  p.initial_first_edge_length = 0.08;
  const g = ctx.geometryOf(c);
  assert.equal(g.count, 17);
  assert.equal(g.station(0), 0);
  assert.equal(g.station(1), 0.08);
  assert.ok(Math.abs(g.station(9) - 1.98) < 1e-12);
  assert.ok(Math.abs(g.station(g.count) - 5.98) < 1e-12);
  c.loads = { nodal_forces: [{ node: 17, force: [1,0,0] }] };
  assert.deepEqual(copy(fails(c)), []);
  c.loads.nodal_forces[0].node++;
  assert.ok(fails(c).some(i => i.path === "loads.nodal_forces.0.node"));
  p.fairlead_mesh.near_ds = 0;
  assert.equal(ctx.geometryOf(c).station, undefined);
});
test("load preview vector sum, sign reversal, reference and spring scale", () => {
  const time_function = { kind:"ramp", t0:0, t1:2, start_scale:1, end_scale:-1 };
  const c = { loads: {
    nodal_forces: [{node:3, force:[3,0,0]}, {node:3, force:[0,0,4], time_function},
      {node:4, force:[1,0,0]}, {node:4, force:[-1,0,0]}],
    distributed_forces: [{s0:-1,s1:1, reference:"material", force_per_length:[0,0,2], time_function}],
    spring_dampers: [{node:3, anchor:[1,0,0], time_function}],
  }};
  const [first, second, density, spring] = ctx.loadSeries(c);
  assert.equal(first.value(0), 5);
  assert.equal(first.value(1), 3);
  assert.deepEqual(copy(first.vector(2)), [3,0,-4]);
  assert.equal(second.value(1), 0);
  assert.equal(density.vector(2)[2], -2);
  assert.equal(density.value(2), 2);
  assert.match(density.title, /材料/);
  assert.equal(spring.value(1), 0);
});
test("preview resolves sine extrema, short ramps and refuses excessive sampling", () => {
  const sine = { kind: "sinusoidal", offset: 1, amplitude: 0.8, phase: 0.37, frequency_hz: 3 };
  const ramp = { kind: "ramp", t0: 0.0102, t1: 0.0103 };
  const times = ctx.previewTimes(100, [sine, ramp], 300);
  const force = times.map((t) => 10 * ctx.factor(sine, t));
  assert.ok(Math.abs(Math.min(...force) - 2) < 1e-10);
  assert.ok(Math.abs(Math.max(...force) - 18) < 1e-10);
  assert.ok(times.includes(ramp.t0) && times.includes(ramp.t1));
  assert.ok(times.every((t, i) => i === 0 || t > times[i - 1]));
  assert.throws(() => ctx.previewTimes(1000, [sine]), /超过 2000 周期/);
});
test("only referenced file replacements count, without exposing file contents", () => {
  const c = ctx.createCase("fixed");
  c.environment.seabed = { enabled: true, grid_path: "bed.txt" };
  c.boundary.tow_point.motion = { kind: "csv", csv: "tow.csv" };
  const old = { "bed.txt": "old-grid-data", "tow.csv": "old-csv-data" };
  const next = { ...old, unused: "other" };
  assert.equal(ctx.inputChanges(c, c, old, next).length, 0);
  next["bed.txt"] = "new-grid-data";
  next["tow.csv"] = "new-csv-data";
  const rows = ctx.inputChanges(c, c, old, next);
  assert.equal(rows.length, 2);
  assert.match(rows[0].path, /tow\.csv/);
  assert.match(rows[1].path, /bed\.txt/);
  assert.doesNotMatch(JSON.stringify(rows), /-data/);
});
test("F02 speed area, stop changes, smooth and asymmetric ramps", () => {
  const c = load("f02_uniform_current/three_node_hold_cycle.json"),
    q = ctx.commandCurve(c);
  assert.equal(Math.max(...q.map((r) => r.length)), 4.125);
  assert.equal(q.at(-1).length, 3);
  const plan = vm.runInContext("defaultPlan", ctx);
  for (const curve of ["linear", "smooth"]) {
    const a = ctx.planSpeed({ ...plan, hold: 40, curve });
    assert.ok(Math.abs(a.time - 80) < 1e-9);
    c.topology.payout_retrieval.speed_time_function = a.fn;
    c.time.t_end = a.time;
    const final = ctx.commandCurve(c).at(-1);
    for (const x of [final.out, final.back]) assert.ok(Math.abs(x - 1.125) < 1e-11);
    assert.ok(a.error < 0.0001);
  }
  const asym = ctx.planSpeed({ ...plan, v1: 0.15, b2: 0.75 });
  c.topology.payout_retrieval.speed = asym.speed;
  c.topology.payout_retrieval.speed_time_function = asym.fn;
  c.time.t_end = asym.time;
  assert.ok(Math.abs(ctx.commandCurve(c).at(-1).length - 3) < 1e-9);
  assert.throws(() => ctx.planSpeed({ ...plan, out: 0.01 }));
});
test("incompatible model and command fields are located", () => {
  for (const [template, key, value] of [
    ["line", "model.mass_discretization", "lumped"],
    ["wet", "model.integrator", "imex-axial"],
    ["dry", "model.axial_strain", "linear-projection"],
    ["dry", "output.trace_nominal_step", 999999],
    ["wet", "model.compression", "linear"],
    [
      "line",
      "topology.payout_retrieval.speed_time_function.points",
      [
        [0, 1],
        [0, 2],
      ],
    ],
  ]) {
    const c = ctx.createCase(template);
    ctx.put(c, key, value);
    assert.ok(fails(c).length, key);
  }
  const platform = load("f05_platform_pose/rotation.json");
  platform.boundary.tow_point.position = [0, 0, 0];
  assert.ok(fails(platform).length);
});
test("archives use only one authorized case, batch and complete matching timeline", async t => {
  const config=ctx.inspectBlank(blankInput()).config;
  config.environment.seabed={enabled:true,kind:"flat",z:-4};
  const files={
    "run.log":"STDERR\n",
    "input/case.json":JSON.stringify(config),
    "output/case.json":'{"line_length":99}',
    "output/summary.json":'{"final_time":1}',
    "output/nodes_history.csv":"step,time,node,x,y,z\n1,1,0,0,0,0\n1,1,1,0,0,-5",
    "output/edges_history.csv":"step,time,edge,tension\n1,1,0,-20",
    "output/summary_history.csv":"step,time\n1,1",
  };
  const rows=Object.keys(files).map((name,i)=>({
    case_id:"old",batch_id:"b",kind:"legacy",file_id:"f"+i,relative_name:name,
    origin:name==="run.log"?"direct_log":name.startsWith("input/")?"legacy_input":"direct_output",
  }));
  ctx.WorkbenchClient={
    loadArchiveText:async id=>files[rows.find(r=>r.file_id===id).relative_name],
    loadOutputText:async (cid,rid,name)=>files["output/"+name],
  };
  t.after(()=>{delete ctx.WorkbenchClient;});
  const read=(entries=rows)=>ctx.readArchive("old",entries);
  for (const change of [{case_id:"other"},{batch_id:"another"},{run_id:"new"}])
    await assert.rejects(read([{...rows[0],...change},...rows.slice(1)]),/清单/);
  await assert.rejects(read([...rows,rows[0]]),/清单/);
  assert.equal((await read(rows.slice(0,-1))).archive.ready,false);
  const run=await read();
  assert.equal(run.run_id,null);
  assert.equal((await ctx.readArchiveFrames(run))[0].fairlead,-20);
  assert.deepEqual(copy(run.config),copy(config));
  assert.match(run.archive.warning,/穿透平床/);
  await assert.rejects(ctx.loadCsvFrames({config,files:run.files,case_id:"old",run_id:"actual"}), /暂停播放/);
  files["output/summary.json"]='{"final_time":2}';
  await assert.rejects(ctx.readArchiveFrames(run),/末帧时间/);
  files["output/summary_history.csv"]="step,time\n1,2";
  await assert.rejects(ctx.readArchiveFrames(run),/摘要/);
  files["run.log"]="STDERR\nerror: failed";
  assert.equal((await read()).archive.ready,false);
});
test("result rows: preserve peaks, unknown forces, simultaneous rod releases", () => {
  const nodes = "step,time,x,y,z\n1,0,1,2,3";
  const f = ctx.readFrames(nodes, "step,time,edge,tension\n1,0,0,2\n1,0,1,10\n1,0,2,2", "")[0];
  assert.equal(f.max, 10);
  assert.equal(f.fairlead, 2);
  assert.equal(ctx.readFrames(nodes, "", "")[0].max, null);
  assert.throws(() => ctx.readFrames(nodes + "oops", "", ""));
  assert.equal(ctx.readFrames("time_s,release_count,x,y,z\n2,0,0,0,0\n2,1,0,0,0", "", "", true).length, 2);
});
test("payout IDs survive sorting and are distinct from positions in the current chain", () => {
  const csv = "step,time,node,x,y,z,node_id\n1,0,2,2,0,0,1\n1,0,0,0,0,0,0\n1,0,1,1,0,0,";
  const f = ctx.readFrames(csv + "7", "step,time,edge,tension\n1,0,0,4\n1,0,1,5", "")[0];
  assert.deepEqual(copy(f.nodes.map(n=>n.node_id)), [0,7,1]);
  assert.match(ctx.nodeIdentitySummary(f.nodes), /0 · 7 · 1/);
  assert.equal(ctx.nodeIdentitySummary([{node:0}]), "");
  ctx.view = {fields:[]};
  try {
    assert.equal(ctx.inspectRows(f,{i:1,edge:false})["节点 ID"],7);
    assert.equal(ctx.inspectRows(f,{i:0,edge:true})["端点 ID"],"0 → 7");
  } finally {
    delete ctx.view;
  }
  for (const id of ["1", "-1", "", "1.2", "2147483648"])
    assert.throws(()=>ctx.readFrames(csv + id, "", ""), /节点 ID/);
  assert.equal(ctx.readFrames("step,time,node,x,y,z\n0,0,0,0,0,0", "", "")[0].nodes[0].node_id, undefined);
});
test("cloud values follow CSV connectivity, not row order; absent and zero are different", () => {
  const nodes = "step,time,node,s,x,y,z,vx,vy,vz,curvature,contact_force\n" +
    "1,0,2,2,2,0,0,0,0,0,,0\n1,0,0,0,0,0,0,0,3,4,0,0\n1,0,1,1,1,0,0,,0,0,2,0";
  const edges = "step,time,edge,node_i,node_j,tension,rest_length,strain,axial_force_N\n" +
    "1,0,1,1,2,0,1,-0.1,-3\n1,0,0,0,1,4,1,0.2,4";
  const f = ctx.readFrames(nodes,edges,"")[0];
  assert.equal(f.fairlead,4);
  assert.equal(f.edges[1].strain,-0.1);
  assert.equal(f.referenceLength,2);
  assert.equal(f.nodes[0].speed,5);
  const range = key => ctx.fieldRange([f],ctx.resultFields(false).find(v=>v.key===key));
  assert.deepEqual(copy(range("speed")),{low:0,high:5,missing:1});
  assert.deepEqual(copy(range("axial_force_N")),{low:-3,high:4,missing:0});
  assert.equal(range("bending_force"),null);
  assert.notEqual(ctx.rampColor(0,range("contact_force")),ctx.rampColor(null,range("contact_force")));
  assert.throws(()=>ctx.readFrames(nodes,edges.replace("1,1,2,0","1,1,1,0"),""),/端点/);
  assert.throws(()=>ctx.readFrames(nodes,edges+"\n1,0,0,0,1,4,1,0.2,4",""),/编号/);
});
test("a sparse seek across payout and retrieval invalidates frame indices, even at equal counts", () => {
  const fs = ctx.readFrames("step,time,x,y,z\n1,0,0,0,0\n3,1,0,0,0\n4,2,0,0,0","",
    "step,time,topology_event_count\n1,0,0\n3,1,2\n4,2,2");
  assert.deepEqual(copy(fs.map(f=>f.epoch)),[0,1,1]);
});
test("rod observations are samples, not edges, even at two sides of the same release time", () => {
  const fs = ctx.readFrames("time_s,release_count,material,x,y,z,tension_N,moment_Nm\n" +
    "1,0,0,0,0,0,2,0\n1,1,0,0,0,0,3,0.04", "", "", true);
  assert.ok(ctx.resultFields(true).every(f=>!f.edge));
  assert.equal(fs[1].nodes[0].moment_Nm,0.04);
  assert.equal(fs[1].nodes[0].speed,undefined);
  assert.notEqual(fs[1].epoch,fs[0].epoch);
  const tension = ctx.resultFields(true).find(f=>f.key==="tension");
  assert.equal(ctx.fieldRange(fs,tension).high,3);
  assert.equal(ctx.fieldRange([fs[0]],tension).high,2);
});
test("selected histories separate adjacent tensions and never interpolate a missing measurement", () => {
  const frames = [0,0.03,0.2].map((time,j)=>({
    time,epoch:0,nodes:[{}, {z:-j,vx:1,contact_friction_fx:-2}, {}],
    edges:[{tension:1+j,strain:j===1?null:j/100},{tension:8+j}]
  }));
  const series = (edge,i) => {
    const hit = {edge,i,...ctx.historyWindow(frames,1)};
    return Object.fromEntries(ctx.historyChannels(frames,hit,ctx.resultFields(false)).map(channel=>
      [channel.key,copy(ctx.historyRows(frames,{...hit,channel}))]));
  };
  const node = series(false,1);
  assert.deepEqual(node.adjacent0,[[0,1],[0.03,2],[0.2,3]]);
  assert.deepEqual(node.adjacent1,[[0,8],[0.03,9],[0.2,10]]);
  assert.equal(node.tension,undefined);
  assert.equal(node.contact_friction_fx[1][1],-2);
  assert.equal(node.speed,undefined);
  assert.deepEqual(series(true,0).strain,[[0,0],[0.03,null],[0.2,0.02]]);
  assert.equal(ctx.nearestTime(node.z,-1),0);
  assert.equal(ctx.nearestTime(node.z,0.09),1);
  assert.equal(ctx.nearestTime(node.z,0.19),2);
  assert.equal(ctx.nearestTime(node.z,4),2);
});
test("local plots stop at both mesh boundaries, even at equal time or a repeated index", () => {
  const fs = ctx.readFrames("time_s,release_count,material,x,y,z,tension_N,moment_Nm\n"+
    "0,0,0,0,0,0,1,0\n1,0,0,0,0,0,2,0\n1,1,0,0,0,0,3,0\n1.2,1,0,0,0,0,4,0\n1.3,2,0,0,0,0,5,0","","",true);
  const hit = {edge:false,i:0,...ctx.historyWindow(fs,2)};
  const channels = ctx.historyChannels(fs,hit,ctx.resultFields(true));
  const channel = channels.find(c=>c.key==="tension");
  assert.deepEqual(copy(ctx.historyRows(fs,{...hit,channel})),[[1,3],[1.2,4]]);
  assert.ok(!channels.some(c=>c.key.startsWith("adjacent")));
  assert.equal(ctx.historyWindow(fs,1).last,1);
  assert.equal(ctx.historyWindow(fs,4).first,4);
});
test("profiles use current reference distances, including short entrance edges and a moving material origin", () => {
  const nodes = [{s:0,x:0},{s:0.125,x:0.25},{s:0.625,x:0.26}];
  const edges = [{rest_length:0.125},{rest_length:0.5}];
  const s = ctx.profileStations({nodes,edges});
  assert.deepEqual(copy(s),[0,0.125,0.625]);
  assert.equal(ctx.profileIndex(s,0.12,true),0);
  assert.equal(ctx.profileIndex(s,0.125,true),1);
  assert.equal(ctx.profileIndex(s,0.625,true),1);
  assert.equal(ctx.profileIndex(s,0.12,false),1);
  assert.equal(ctx.profileIndex(s,0.40,false),2);
  assert.deepEqual(copy(ctx.profileStations({nodes:[{},{},{}],edges})),copy(s));
  assert.equal(ctx.profileStations({nodes:[{},{},{}],edges:edges.slice(0,1)}),null);
  assert.equal(ctx.profileStations({nodes:[{s:0},{s:2},{s:1}],edges}),null);
  const rod = {rod:true,nodes:[-0.25,0,0.5].map(material=>({material}))};
  assert.deepEqual(copy(ctx.profileStations(rod)),[0,0.25,0.75]);
  delete rod.nodes[1].material;
  assert.equal(ctx.profileStations(rod),null);
});
test("profile steps span their own element; neither steps nor polylines bridge missing output", () => {
  const p = (values,edge)=>ctx.profilePath([0,1,4,7,9],values,edge,x=>x,y=>y);
  assert.match(p([1,-2,null,3],true),/M0.00 1.00H1.00L1.00 -2.00H4.00M7.00 3.00H9.00/);
  const nodes = p([0,2,undefined,-1,4],false);
  assert.match(nodes,/M0.00 0.00L1.00 2.00M7.00 -1.00L9.00 4.00/);
  assert.doesNotMatch(nodes,/NaN|undefined/);
});
test("comparison aligns by time and release side, keeps native outputs and never extends a shorter run",()=>{
  const primary=[0,0.25,0.5,0.5,1].map(time=>({time}));
  const frames=[0.1,0.2,0.5,0.5,0.8,1.1].map((time,i)=>({time,fairlead:i}));
  const item={frames,fields:[]};
  assert.equal(ctx.comparisonFrame(item,primary,0),undefined);
  assert.equal(ctx.comparisonFrame(item,primary,1),frames[1]);
  assert.equal(ctx.comparisonFrame(item,primary,2),frames[2]);
  assert.equal(ctx.comparisonFrame(item,primary,3),frames[3]);
  assert.equal(ctx.comparisonIndex(frames,0.5),3);
  assert.equal(ctx.comparisonIndex(frames,1.2),-1);
  assert.equal(ctx.comparisonIndex([{time:2}],2),0);
  const series=ctx.comparisonSeries(item,{field:{read:f=>f.fairlead},mode:"history"},primary);
  assert.deepEqual(copy(series),{s:[0.1,0.2,0.5,0.5,0.8],values:[0,1,2,3,4],edge:false});
});
test("station histories follow current reference distance across remeshing; missing and zero are distinct",()=>{
  const edge={key:"tension",edge:true};
  const frames=[[0,1],[0,0.5,1.5],[0,0.4]].map((xs,time)=>({
    time,nodes:xs.map(s=>({s})),edges:[{tension:0},{tension:12}]
  }));
  const config={mode:"station",field:edge,distance:0.8};
  const data=ctx.comparisonSeries({frames,fields:[edge]},config,frames);
  assert.deepEqual(copy(data.values),[0,12,null]);
  const rod={rod:true,nodes:[-0.25,0.5,0.75].map((material,tension)=>({material,tension}))};
  const item={frame:rod,fields:[{key:"tension",edge:false}]};
  assert.equal(ctx.comparisonSample(rod,item.fields[0],0.8).start,0.75);
  assert.deepEqual(copy(ctx.comparisonSeries(item,{...config,mode:"profile"},frames)),
    {s:[0,0.75,1],values:[0,1,2],edge:false});
  assert.equal(ctx.comparisonSeries({...item,fields:[]},config,frames),null);
});
test("comparison slots reject failed or duplicate runs and keep remaining series colors stable",()=>{
  const run={status:"completed",config:{},case_id:"shared",run_id:"1"};
  const m={items:[{id:"A",run},{id:"C",run:{...run,run_id:"2"}}]};
  assert.throws(()=>ctx.comparisonSlot(m,run),/已在/);
  assert.throws(()=>ctx.comparisonSlot(m,{...run,status:"failed"}),/已完成/);
  assert.equal(ctx.comparisonSlot(m,{...run,run_id:"3"}).id,"B");
  m.items.push({id:"B",run},{id:"D",run});
  assert.throws(()=>ctx.comparisonSlot(m,{...run,run_id:"3"}),/最多/);
});
test("signed time deltas honor the window, native peaks, event sides and missing channels",()=>{
  const data=(times,values)=>({frames:times.map((time,i)=>({time,fairlead:values[i]})),fields:[]});
  const a=data([0,1,2,2,3,4,5],[40,3,6,8,9,10,80]);
  const b=data([0,1,1.8,2,2,3.1,4],[10,4,12,4,8,6,null]);
  const m={mode:"history",field:{read:f=>f.fairlead},window:ctx.comparisonWindow(a.frames,1,4)};
  for (const r of [a,b]) r.series=ctx.comparisonSeries(r,m,a.frames);
  const delta=ctx.historyDelta(a,b,m);
  assert.deepEqual(copy(delta.values),[1,-2,0,-3,null]);
  assert.ok(Math.abs(delta.maxLag-0.1)<1e-12);
  const stats=ctx.comparisonStats(delta);
  assert.deepEqual(copy(stats),{count:4,total:4,index:3,max:3,at:3,mae:1.5,rmse:Math.sqrt(3.5)});
  assert.deepEqual(copy(ctx.historyDelta(a,b,{...m,exact:true}).values),[1,-2,0,null,null]);
  const peaks=ctx.comparisonPeaks(a.series,b.series);
  assert.equal(peaks.ref.value,10);
  assert.equal(peaks.other.time,1.8);
  assert.equal(peaks.delta,2);
  assert.equal(ctx.comparisonPeaks(a.series,{s:[0],values:[12]}),null);
  assert.equal(ctx.comparisonStats({values:[undefined,null,NaN]}),null);
});
test("comparison presets clip event windows, reject invalid ranges and keep paired endpoints",()=>{
  const frames=[0,1,1,2].map(time=>({time}));
  assert.deepEqual(copy(ctx.comparisonWindow(frames,0.3,1)),{start:0.3,end:1,first:1,last:2});
  for (const range of [[-1,1],[1,1],[0,3],[1.1,1.2],[0,NaN]]) {
    assert.throws(()=>ctx.comparisonWindow(frames,...range));
  }
  const events=[{name:"放缆启动",time:0,type:"phase"},{name:"停缆",time:1,type:"phase"},
    {name:"回收节点",mesh:true,time:1.95,type:"in",ordinal:1}];
  const p=ctx.comparisonPresets(frames,events);
  assert.equal(p[1].end,1);
  assert.equal(p[2].end,2);
  assert.equal(p[3].end,2);
  assert.match(p[3].name,/回收 #1/);
});
test("profile deltas weight the shared length, including unequal cells and point fields",()=>{
  const a={edge:true,s:[0,1,2],values:[1,4]};
  const b={edge:true,s:[0,0.25,1.5],values:[3,1]};
  const d=ctx.profileDelta(a,b);
  assert.deepEqual(copy(d),{s:[0,0.25,1,1.5],values:[2,0,-3],edge:true});
  const stats=ctx.comparisonStats(d);
  assert.equal(stats.total,1.5);
  assert.equal(stats.at,1.25);
  assert.equal(stats.mae,2/1.5);
  assert.equal(stats.rmse,Math.sqrt(5.5/1.5));
  const rod={edge:false,s:[0,0.5,1],values:[1,2,null]};
  assert.deepEqual(copy(ctx.profileDelta(a,rod).values),[0,1,null]);
});
test("shape distance compares the same reference coordinates, never extrapolating past the tip",()=>{
  function line(s,offset) {
    const nodes=s.map(x=>({x,y:x*2+offset*3,z:-x+offset*4}));
    return {frame:{time:2,nodes},series:{s}};
  }
  const a=line([0,1,3],0), b=line([0,0.25,0.5,2],1);
  const shape=ctx.spatialDelta(a,b,{mode:"shape"});
  assert.deepEqual(copy(shape.s),[0,0.25,0.5,1,2]);
  assert.deepEqual(copy(shape.values),[5,5,5,5,5]);
  assert.equal(ctx.comparisonPosition(b.frame,b.series.s,2.1),null);
  b.frame.time=2.01;
  assert.equal(ctx.spatialDelta(a,b,{mode:"shape",exact:true}),null);
});
test("a crossing between output points remains visible without changing the shape statistics",()=>{
  const line=(a,b)=>({frame:{time:0,nodes:[{x:0,y:a,z:0},{x:1,y:b,z:0}]},series:{s:[0,1]}});
  const a=line(0,0), b=line(-1,1);
  b.delta=ctx.spatialDelta(a,b,{mode:"shape"});
  const plot=ctx.shapePlot(a,b,v=>v*60);
  assert.equal(plot.values[plot.s.indexOf(0.5)],0);
  assert.deepEqual(copy(b.delta.values),[1,1]);
});
test("comparison inputs use run snapshots, not editor defaults, and never print resource contents",()=>{
  const item=(id,dt,content)=>({id,run:{config:{time:{dt},loads:[{node:dt}],
    environment:{seabed:{grid_path:"bed.csv"}}},resources:{"bed.csv":content}}});
  const rows=ctx.comparisonParameters([item("A",1,"raw1"),item("B",2,"raw2"),item("C",1,"raw2")]);
  assert.deepEqual(copy(rows.find(r=>r.path==="loads[0].node").values),[1,2,1]);
  assert.deepEqual(copy(rows.find(r=>r.path.includes("bed.csv")).values),["文件 A","文件 B","文件 B"]);
  assert.doesNotMatch(JSON.stringify(rows),/raw/);
});
test("exported CSV keeps intervals, missing values, quoted names and signed numbers",()=>{
  const base={run:{run_id:"a"}};
  const csv=ctx.curveCsv({title:"张力",unit:"N",axis:"位置",spatial:true,
    lines:[{label:'=test,"line"',edge:true,time:0.4,s:[0,1,2,3],values:[-1,null,0]}]},base);
  const rows=csv.trimEnd().split("\r\n");
  assert.equal(csv.charCodeAt(0),0xfeff);
  assert.equal(rows.length,4);
  assert.ok(rows[1].includes('"\'=test,""line"""'));
  assert.match(rows[1],/,0,0,1,0\.4,-1,"N",""$/);
  assert.match(rows[2],/,1,1,2,0\.4,,"N",""$/);
  assert.match(rows[3],/,2,2,3,0\.4,0,"N",""$/);
});
test("offline report keeps both event sides and does not extend expired results",()=>{
  const frame=(time,x)=>({time,nodes:[{x,y:0,z:0}],fairlead:x});
  const base={id:"A",frames:[frame(0,0),frame(1,2),frame(1,3),frame(2,4)]};
  const other={id:"B",frames:[frame(0,0),frame(1,10),frame(1,11)]};
  const p=ctx.reportPlaybackData({base,items:[base,other],first:1,last:3,index:2});
  assert.equal(p.index,1);
  assert.deepEqual(copy(p.runs[1].lookup),[0,1,-1]);
  assert.deepEqual(copy(p.runs[1].frames.map(f=>f[1])),[10,11]);
});
test("terminal-only results and all-missing fields do not fabricate export curves",()=>{
  const frame={time:1,fairlead:0},base={frames:[frame],frame};
  assert.equal(ctx.resultCurve({tab:"chart",base}),null);
  assert.equal(ctx.curveSvg({lines:[{s:[1,2],values:[null,NaN]}]},base),null);
});
test("topology diagnostics use event time and event-specific sides, never repeated frame values", () => {
  const nodes="step,time,x,y,z\n0,0,0,0,0\n1,1,0,0,0\n2,2,0,0,0\n3,3,0,0,0";
  const columns="step,time,fairlead_tension,topology_event_count,payout_node_release_count,payout_node_retrieval_count,"+
    "last_topology_event_kind,topology_event_time,release_parent_tension,release_near_tension,release_far_tension,"+
    "retrieval_near_tension,retrieval_far_tension,retrieval_merged_tension,topology_event_water_kinetic_energy_jump";
  const history=[columns,"0,0,30,0,0,0,0,-1,0,0,0,0,0,0,0","1,1,31,1,1,0,1,0.96,11,12,10,0,0,0,0",
    "2,2,32,1,1,0,1,0.96,11,12,10,0,0,0,0","3,3,33,2,1,1,2,2.8,11,12,10,9,8,7,-0.00001"].join("\n");
  const frames=ctx.readFrames(nodes,"",history), events=ctx.runEvents(frames);
  assert.deepEqual(copy(events.map(e=>[e.time,e.first,e.last,e.pair,e.far])),[[0.96,0,1,[11,12],10],[2.8,2,3,[9,7],8]]);
  assert.equal(events[0].jumps[0][1],0);
  assert.equal(events[1].jumps[0][1],-1e-5);
  assert.equal(ctx.runEvents(frames,ctx.createCase("fixed"))[0].jumps.length,0);
  assert.deepEqual(copy(ctx.eventSamples(frames,events[0],0.1).map(r=>r.v)),[31]);
  assert.equal(ctx.eventSamples(frames,events[1],0.025).length,0);
});
test("grouped changes, stale diagnostics and observation counts never imply an instantaneous jump",()=>{
  const a={nodes:[{}],time:0,eventCount:0,released:0,retrieved:0};
  const b={...a,time:1,eventCount:2,released:1,retrieved:1,
    eventData:{last_topology_event_kind:2,topology_event_time:0.9,retrieval_merged_tension:2}};
  const e=ctx.runEvents([a,b])[0];
  assert.equal(e.group.count,2);
  assert.equal(e.pair,undefined);
  b.eventCount=1; b.released=0; b.eventData.topology_event_time=-1;
  assert.equal(ctx.runEvents([a,b])[0].source,"相邻帧");
  assert.equal(ctx.runEvents([{rod:true,nodes:[{}]},{rod:true,nodes:[{},{}]}]).length,0);
  assert.equal(ctx.runEvents([a],ctx.createCase()).length,0);
});
test("paired rod samples retain both frames, momentum vector change and signed energy change",()=>{
  const frames=ctx.readFrames("time_s,release_count,material,x,y,z,tension_N\n1,0,0,0,0,0,3\n1,1,0,0,0,0,2","",
    "time_s,release_count,spans,px,py,pz,kinetic_J\n1,0,3,3,0,0,7\n1,1,4,0,4,0,6",true);
  const e=ctx.runEvents(frames)[0];
  assert.deepEqual(copy(e.pair),[3,2]);
  assert.equal(ctx.eventCounts(e,frames),"3 → 4");
  assert.deepEqual(copy(e.jumps.map(row=>row[1])),[5,-1]);
  assert.deepEqual(copy(ctx.eventSamples(frames,e,0.1).map(r=>r.i)),[0,1]);
});
test("planned changes follow saved phases, feedback changes follow output speed",()=>{
  const c=load("f02_uniform_current/three_node_hold_cycle.json");
  const frames=[0,0.2,6,36,41,70].map((time,i)=>({time,nodes:[],payoutSpeed:[0,1,0,-1,0,0][i]}));
  const phases=ctx.runEvents(frames,c);
  assert.deepEqual(copy(phases.map(e=>[e.time,e.last])),[[0,0],[5,2],[35,3],[40,4]]);
  assert.equal(phases[0].first,null);
  c.topology.payout_retrieval.tension_control={enabled:true};
  assert.deepEqual(copy(ctx.runEvents(frames,c).map(e=>e.time)),[0.2,6,36,41]);
});
