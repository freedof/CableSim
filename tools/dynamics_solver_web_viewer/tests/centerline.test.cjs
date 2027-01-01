const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const root = path.resolve(__dirname,"..");
const ctx = vm.createContext({TextDecoder});
for (const file of ["case_schema", "case_preview"])
  vm.runInContext(fs.readFileSync(path.join(root,"../dynamics_solver_contracts",file+".js"),"utf8"),ctx);
const line = vm.runInContext("Centerline",ctx);
const close = (a,b) => assert.ok(Math.abs(a-b) < 1e-12, a + " != " + b);
const plain = x => structuredClone(x);

test("XYZ: optional header, BOM, comments, scientific notation and ordered 3D coordinates", () => {
  const s = line.parse('\uFEFFX,Y,Z\r\n# meters\n\n0,0,0\n"3",4,0\r3\t4\t+1.2e1');
  assert.deepEqual(plain(s.rows), [4,5,6]);
  const c = line.transform(s,"m","first");
  assert.equal(c.length,17);
  const m = line.resample(c,4.5);
  assert.equal(m.count,4);
  assert.deepEqual(plain(m.nodes),[[0,0,0],[2.55,3.4,0],[3,4,3.5],[3,4,7.75],[3,4,12]]);
  assert.ok(m.max <= 4.5);
  assert.ok(m.loss > 0);
});

test("XYZ: identify bad rows, invalid files, missing columns and repeated points", async () => {
  for (const [text,error] of [
    ["# empty",/至少/], ["0 0 0",/至少/], ["x,y,z\n0,,1",/第 2 行：Y/],
    ["0 0 0\n1 1 1 1",/第 2 行/], ["0,0,1\n2,NaN,0",/Y/], ["0,0,0\n2,1,1e400",/Z/],
    ["x y z\n0 0 0\n1 2 3\n0 0 -0",/第 4 行与第 2 行/],["z,x,y\n0 0 0",/第 1 行/],
  ]) assert.throws(() => line.parse(text),error);
  await assert.rejects(line.read({name:"case.json"}), /CSV/);
  await assert.rejects(line.read({name:"case.txt", size:5*1024*1024}), /MiB/);
  await assert.rejects(line.read({name:"a.CSV", arrayBuffer:async()=>Uint8Array.of(255)}), /UTF-8/);
});

test("XYZ: millimetres, reversed file and translated fairlead retain the original sample rows", () => {
  const s = line.parse("100 0 0\n100 0 -3000\n4100 0 -3000");
  const copy = plain(s);
  const c = line.transform(s,"mm","last",[1,2,3]);
  assert.deepEqual(plain(c.points),[[1,2,3],[-3,2,3],[-3,2,6]]);
  close(c.length,7);
  for (const ds of [10, 0.2, 0.13, 1]) {
    const m = line.resample(c,ds);
    assert.equal(m.count, Math.ceil(7/ds));
    assert.deepEqual(plain(m.nodes[0]),[1,2,3]);
    assert.deepEqual(plain(m.nodes.at(-1)),[-3,2,6]);
    assert.ok(m.max <= ds + 1e-12);
  }
  assert.deepEqual(plain(s),copy);
});

test("XYZ: distinguish source length, chord sum and specified material length", () => {
  const c = line.transform(line.parse("0 0 0\n1 0 0\n1 2 0"),"m","first");
  const m = line.resample(c,1.5);
  close(c.length,3);
  close(m.meshLength,Math.sqrt(1.25)+1.5);
  const free = line.material(m,"unstrained");
  close(free.restLength,m.meshLength);
  assert.deepEqual(free.restEdges,m.edges);
  const fixed = line.material(m,"specified",2.5);
  assert.deepEqual(plain(fixed.restEdges),[1.25,1.25]);
  close(fixed.minStrain, Math.sqrt(1.25)/1.25 - 1);
  close(fixed.maxStrain, 0.2);
  const fine = line.resample(c,0.25);
  assert.equal(fine.loss,0);
  close(line.material(fine,"specified",2.5).restLength,2.5);
  assert.throws(() => line.material(m,"specified",0));
});

test("XYZ: warn on a reversal, reject collapsed chords, overflow and unreasonable mesh sizes", () => {
  const c = line.transform(line.parse("0 0 0\n1 0 0\n-2 0 0"),"m","first");
  assert.match(c.warnings[0],/第 2 行/);
  assert.throws(() => line.resample(c,2),/端点重合/);
  for (const ds of [0, -1, Infinity, NaN, 1e-8]) assert.throws(() => line.resample(c,ds));
  assert.throws(() => line.transform(line.parse("0 0 0\n1 0 0"),"m","first",[1e20,0,0]),/第 2 行/);
  assert.throws(() => line.transform(line.parse("-1e308 0 0\n1e308 0 0"),"m","first"),/第 2 行/);
});
