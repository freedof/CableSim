const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function compare(lang="zh") {
  const ctx=vm.createContext({document:{documentElement:{lang}},uiText:s=>s,
    WorkbenchLib:require("jsonc-parser")});
  for (const file of ["../dynamics_solver_contracts/case_schema","../dynamics_solver_contracts/case_adapter",
    "editor","draft_conflict"]) {
    vm.runInContext(fs.readFileSync(path.resolve(__dirname,"..",file+".js"),"utf8"),ctx);
  }
  return vm.runInContext("draftConflict",ctx);
}

test("F28: distinguish conflicting, same and independent edits with stable labels",()=>{
  const doc=(length,ds,name,kind)=>({name,blank:{"geometry.line_length":length,"geometry.ds":ds,
    "geometry.initial.kind":kind}});
  const rows=compare().rows([doc(10,.5,"case","a"),doc(12,.25,"case","b"),doc(15,.25,"renamed","a")]);
  assert.equal(rows[0].side,"both");
  assert.deepEqual([...rows[0].values],["10","12","15"]);
  assert.deepEqual(Object.fromEntries(rows.map(r=>[r.key,r.side])),{
    "geometry.line_length":"both","geometry.ds":"same",name:"remote","geometry.initial.kind":"local"});
});

test("F28: hide raw bytes, escape user input and distinguish changed same-name attachments",()=>{
  const doc=data=>({name:"<img>",config:{},files:{'x" onfocus="x.csv':data},
    centerline:{name:"profile.csv",data}});
  const [base,mine,other]=["BASE_PRIVATE","LOCAL_PRIVATE","BASE_PRIVATE"].map(doc);
  const diff=compare("en");
  const rows=diff.rows([base,mine,other]);
  assert.equal(rows.length,2);
  for (const row of rows) {
    assert.equal(row.side,"local");
    assert.equal(row.values[0],row.values[2]);
    assert.notEqual(row.values[0],row.values[1]);
  }
  const html=diff.render(base,mine,other,2,{seq:4},"");
  assert.match(html,/Base #2/);
  assert.match(html,/Server #4/);
  assert.doesNotMatch(html,/PRIVATE|<img| onfocus="/);
});

test("F28: no differences for reordered keys; compare changed load nodes and forces separately",()=>{
  const doc=(node,force)=>({config:{loads:{nodal_forces:[{node,force}]},line:{sections:[{material:"a",end:2}]}}});
  const base=doc(4,[0,0,-1]), mine=doc(4,[0,0,-7]), other=doc(8,[0,0,-1]);
  mine.config.line.sections=[{end:2,material:"a"}];
  const rows=compare().rows([base,mine,other]);
  assert.deepEqual(Object.fromEntries(rows.map(r=>[r.key,r.side])),{
    "loads.nodal_forces[0].node":"remote","loads.nodal_forces[0].force":"local"});
});
