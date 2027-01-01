const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const script = fs.readFileSync(path.join(__dirname,"..","draft_workspace.js"),"utf8");

async function setup(notifications=0) {
  let id = 0;
  const requests = [], timers = new Map(), online = {};
  const button = {classList:{toggle(){}},querySelector:()=>null};
  const state = {projectId:"one",name:"A",files:{},panel:"geometry",draftDirty:true,
    origin:"workspace",modeling:{values:{length:1},sources:{length:"user"}}};
  const env = {
    state,structuredClone,WorkbenchClient:{tag:"login1"},navigator:{onLine:true},
    crypto:{randomUUID:()=>String(++id)}, at:()=>"", uiText:s=>s, $:()=>button, unsavedEdits:()=>false,
    setTimeout(fn,ms) { timers.set(++id,{fn,ms}); return id; }, clearTimeout(key){ timers.delete(key); },
    document:{addEventListener(){},querySelector:()=>null}, window:{addEventListener(name,fn){online[name]=fn;}},
    draftEpoch:0, openCodeChat:{working:()=>false,reviewing:()=>false},
    watchDraft(_,row,handlers) { env.stream=handlers; return ()=>{env.closed=true;}; },
    async api(url,body,method) {
      if (url==="draft-workspace") return {enabled:true,recent:null,notifications};
      if (url.endsWith("/workspace")) return {};
      if (url.endsWith("/preview")) return {candidate_digest:"checked"};
      requests.push({url,body,method});
      if (env.handle) await env.handle(body);
      return {request_id:body.request_id,seq:(body.expected_seq||0)+1,digest:"ok",draft_id:"a"};
    }
  };
  const work = vm.runInNewContext(script+"\ndraftWorkspace",env);
  await work.start();
  state.origin="blank";
  work.reset();
  return {work,env,requests,state,button,timers,online};
}
test("F28: coalesce edits and flush the newest input after a late acknowledgement", async()=>{
  const {work,env,requests,state,button,timers}=await setup();
  state.modeling.values.length=2;
  work.changed();
  assert.equal(timers.size,1);
  assert.equal([...timers.values()][0].ms,1000);
  let release;
  env.handle=()=>new Promise(resolve=>{release=resolve;});
  const leave=work.leave();
  state.modeling.values.length=3;
  work.changed();
  assert.equal(requests.length,1);
  assert.equal(work.warn(),true);
  env.handle=null;
  release();
  assert.equal(await leave,true);
  assert.deepEqual(requests.map(r=>r.body.snapshot.blank.length),[2,3]);
  assert.equal(requests[1].body.expected_seq,1);
  assert.equal(requests[1].body.candidate_digest,"checked");
  assert.equal(work.warn(),false);
  assert.equal(button.textContent,"草稿已同步");
});
test("F28: reconnect reuses the original request before sending edits made offline",async()=>{
  const {work,env,requests,state,online}=await setup();
  env.handle=async()=>{throw new Error("lost reply");};
  assert.equal(await work.leave(),false);
  assert.equal(work.warn(),true);
  state.modeling.values.length=4;
  work.changed();
  env.handle=null;
  online.online();
  assert.equal(await work.leave(),true);
  assert.deepEqual(requests[0],requests[1]);
  assert.equal(requests[2].body.snapshot.blank.length,4);
});
test("F28: delayed responses cannot replace another draft or cross login sessions",async()=>{
  const {work,env,requests,state,timers}=await setup();
  let release;
  env.handle=()=>new Promise(resolve=>{release=resolve;});
  const flight=work.leave();
  state.name="B";
  work.reset();
  release();
  assert.equal(await flight,false);
  assert.equal(work.warn(),true);
  env.WorkbenchClient.tag="login2";
  await [...timers.values()][0].fn();
  work.stop();
  assert.equal(timers.size,0);
  assert.equal(requests.length,1);
});
test("F28: never report a partial save of linked data", async()=>{
  const {work,state,button,requests}=await setup();
  state.files={"coordinates.csv":"data"};
  work.changed();
  assert.equal(await work.leave(),false);
  assert.equal(work.warn(),true);
  assert.equal(work.canPublish("one"),false);
  assert.match(button.textContent,/未同步/);
  assert.equal(requests.length,0);
});
test("F28: flush edits before a proposal and bind the last known head for a file-bound page",async()=>{
  const {work,state,requests}=await setup();
  assert.equal(work.assistantRef(),undefined);
  await work.beforeAssistant();
  assert.deepEqual({...work.assistantRef()},{draft_id:"a",seq:1,digest:"ok"});
  state.files={"motion.csv":"local"};
  work.changed();
  await work.beforeAssistant();
  assert.deepEqual({...work.assistantRef()},{draft_id:"a",seq:1,digest:"ok",page_only:true});
  assert.equal(requests.length,1);
  assert.equal(work.warn(),true);
});
test("F28: never overwrite typing while reading an approved assistant snapshot",async()=>{
  const {work,state,env}=await setup();
  await work.beforeAssistant();
  env.draftEpoch=1;
  const write={draft_id:"a",seq:2,previous_seq:1,digest:"next",request_id:"approved"};
  env.api=async url=>{
    if (url.endsWith("/operations/approved")) return {...write,action:"assistant.edit",changed:true};
    state.modeling.values.length=7;
    work.changed();
    return {...write,state:"active",content:{blank:{length:2}}};
  };
  await assert.rejects(work.acceptAssistant(write),/未覆盖/);
  assert.equal(state.modeling.values.length,7);
  assert.equal(work.warn(),true);
});
test("F28: pending local edits cannot be sent for approval when synchronization fails",async()=>{
  const {work,env}=await setup();
  env.handle=async()=>{throw Object.assign(Error("conflict"),{httpStatus:409});};
  await assert.rejects(work.beforeAssistant(),/尚未同步/);
  assert.equal(work.assistantRef(),undefined);
  await assert.rejects(work.beforeAssistant(),/同步状态/);
});
test("F28: a late auto-refresh cannot replace newly typed input",async()=>{
  const {work,env,state,button}=await setup(1);
  await work.beforeAssistant();
  let finish, applied=false;
  env.resetDraft=()=>{applied=true;};
  env.api=()=>new Promise(resolve=>{finish=resolve;});
  env.stream.change(2);
  assert.equal(typeof finish,"function");
  state.modeling.values.length=8;
  work.changed();
  finish({draft_id:"a",seq:2,state:"active",content:{blank:{length:3}}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(applied,false);
  assert.equal(state.modeling.values.length,8);
  assert.equal(button.textContent,"草稿冲突");
  assert.equal(await work.leave(),false);
  work.stop();
  assert.equal(env.closed,true);
});
test("F28: a newer revision arriving during a save is checked after the receipt",async()=>{
  const {work,env,state}=await setup(1);
  await work.beforeAssistant();
  state.modeling.values.length=2;
  work.changed();
  const api=env.api;
  let fetched=0;
  env.api=async(url,body,method)=>{
    if (method==="PATCH" && body.expected_seq) env.stream.change(3);
    if (!body) {
      ++fetched;
      return {draft_id:"a",seq:3,state:"active",content:{blank:{length:3}}};
    }
    return api(url,body,method);
  };
  env.resetDraft=(_,name,files,meta)=>{state.modeling=meta.modeling;work.reset(meta.personalDraft);};
  env.toast=()=>{};
  await work.leave();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(fetched,1);
  assert.equal(state.modeling.values.length,3);
  assert.equal(work.assistantRef().seq,3);
});
test("F28: a stale publish stops at comparison, not a retry of the original save",async()=>{
  const {work,env,button}=await setup(1);
  await work.beforeAssistant();
  let attempts=0;
  env.api=async url=>{
    if (url.endsWith("/publish")) {
      attempts++;
      throw Object.assign(Error("stale"),{httpStatus:409});
    }
    return {draft_id:"a",seq:2};
  };
  await assert.rejects(work.publish("A"),/stale/);
  assert.equal(button.textContent,"草稿冲突");
  await assert.rejects(work.publish("A"),/stale/);
  assert.equal(attempts,1);
});
