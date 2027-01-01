const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const vm=require("node:vm");
const path=require("node:path");
const ctx=vm.createContext({structuredClone, WorkbenchLib:require("jsonc-parser")});
for (const name of ["case_schema","case_adapter","case_validator","case_fields","case_checks","case_preview","case_merge"])
  vm.runInContext(fs.readFileSync(path.resolve(__dirname,"../../dynamics_solver_contracts",name+".js"),"utf8"),ctx);

function cable(ds,node,force,kind="node") {
  const config={geometry:{line_length:10,ds,initial:{kind:"horizontal-x"}},model:{element:"der-axial"},
    topology:{kind:"fixed-length"},loads:{nodal_forces:[{node,force:[0,0,force]}]}};
  const bindings={"loads.nodal_forces.0":{kind,node,s:ds*node}};
  return {name:"line",config,editor:{remesh:{bindings}}};
}
const forceKey="loads.nodal_forces[0].force";
test("F28 merge: explicit placement on a new grid and an independent local force",()=>{
  const base=cable(.5,4,-1), mine=cable(.5,4,-7), other=cable(.25,8,-1);
  const plan=ctx.draftMergePlan(base,mine,other);
  const picks={"@mesh":"server",[forceKey]:"local"};
  assert.deepEqual(plan.apply(picks).config.loads,cable(.25,8,-7).config.loads);
  assert.equal(other.config.loads.nodal_forces[0].force[2],-1);
  assert.throws(()=>plan.apply({"@mesh":"server"}),/逐项/);
  assert.throws(()=>plan.apply({...picks,["loads.nodal_forces[0].node"]:"server"}),/逐项/);
  assert.throws(()=>plan.apply({...picks,"@mesh":"base"}),/逐项/);
});
test("F28 merge: same index moved to another station, missing bindings or duplicates stay atomic",()=>{
  for (const variant of ["moved","missing","duplicate","different-kind"]) {
    const base=cable(.5,4,-1), mine=cable(.5,4,-7), other=cable(.25,variant==="moved"?4:8,-1);
    if (variant==="missing") delete other.editor;
    if (variant==="different-kind") other.editor.remesh.bindings["loads.nodal_forces.0"].kind="material";
    if (variant==="duplicate") {
      for (const d of [base,mine,other]) {
        d.config.loads.nodal_forces.push(structuredClone(d.config.loads.nodal_forces[0]));
        d.editor.remesh.bindings["loads.nodal_forces.1"]=d.editor.remesh.bindings["loads.nodal_forces.0"];
      }
    }
    const plan=ctx.draftMergePlan(base,mine,other);
    assert.deepEqual([...plan.groups].map(g=>g.id),["@mesh"]);
    assert.throws(()=>plan.apply({"@mesh":"server",[forceKey]:"local"}));
    assert.deepEqual(plan.apply({"@mesh":"server"}).config.loads,other.config.loads);
  }
});
test("F28 merge: reject bad station and unbound replacement mesh",()=>{
  const base=cable(.5,4,-1), mine=cable(.25,8,-7), other=cable(.5,4,-2);
  mine.editor.remesh.bindings["loads.nodal_forces.0"].s=3;
  assert.throws(()=>ctx.draftMergePlan(base,mine,other).apply({"@mesh":"local"}),/实际网格/);
  assert.throws(()=>ctx.draftMergePlan(base,mine,other).apply({"@mesh":"server",[forceKey]:"local"}),/实际网格/);
  delete mine.editor;
  assert.throws(()=>ctx.draftMergePlan(base,mine,other).apply({"@mesh":"local"}),/缺少节点/);
});
test("F28 merge: source markers follow chosen blank fields; stage changes are not merged",()=>{
  const base={blank:{"line.EA":100,"time.dt":.1}};
  const mine={blank:{"line.EA":200,"time.dt":.1},sources:{"line.EA":"user"}};
  const other={blank:{"line.EA":300,"time.dt":.01},sources:{"line.EA":"resource","time.dt":"user"}};
  const plan=ctx.draftMergePlan(base,mine,other);
  const data=plan.apply({"line.EA":"local","time.dt":"server"});
  assert.equal(data.sources["line.EA"],"user");
  assert.equal(data.blank["line.EA"],200);
  assert.equal(data.blank["time.dt"],.01);
  assert.throws(()=>ctx.draftMergePlan(base,mine,cable(.5,4,1)),/建模阶段/);
});
test("F28 merge: do not split section assignments, material recipes or file references",()=>{
  const base=cable(.5,4,-1);
  base.config.line={sections:[{end:10,material:"A"}],materials:[{name:"A"}]};
  const local=structuredClone(base), remote=structuredClone(base);
  local.config.line.materials[0].EA=1234;
  local.editor.material={version:2};
  local.files={"floor.csv":"local"};
  local.attachment_refs={"floor.csv":{version:1}};
  remote.files={"floor.csv":"remote"};
  remote.attachment_refs={"floor.csv":{version:2}};
  const plan=ctx.draftMergePlan(base,local,remote);
  const merged=plan.apply({"@mesh":"local","@files":"server"});
  assert.equal(merged.config.line.materials[0].EA,1234);
  assert.equal(merged.editor.material.version,2);
  assert.equal(merged.files["floor.csv"],"remote");
  assert.equal(merged.attachment_refs["floor.csv"].version,2);
});
