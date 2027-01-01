// The material panel and the case guide share one private table until Apply.
const AxialCurveEditor=(()=>{
  const fmtN=v=>Number(v.toPrecision(6));
  const percent=p=>fmtN(p.strain*100);
  function enableIteration(c) {
    return route(c)==="line" && c.model?.imex_axial_nonlinear_enabled!==true;
  }
  async function read(f) {
    if (f.size>65536 || !/\.csv$/i.test(f.name)) throw Error("请选择不超过 64 KiB 的 CSV 文件");
    const bytes=await f.arrayBuffer();
    const text=new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(bytes);
    const next=parseAxialCsv(text);
    const hash=await crypto.subtle.digest("SHA-256",bytes);
    const source={name:f.name,text,sha256:[...new Uint8Array(hash)].map(b=>b.toString(16).padStart(2,"0")).join("")};
    verifyAxialCsv(source,next);
    return {next,source};
  }
  function chart(ea) {
    const data=checkAxialCurve(ea).points, end=data.at(-1);
    const x=p=>54+196*(p.strain/end.strain), y=p=>122-99*(p.force_N/end.force_N);
    const grid=[0,.5,1].map(t=>{
      const px=54+196*t,py=122-99*t;
      return '<path d="M54 '+py+'H250 M'+px+' 23V122"/>'+
        '<text text-anchor="end" x="49" y="'+(py+3)+'">'+fmtN(t*end.force_N)+'</text>'+
        '<text text-anchor="middle" x="'+px+'" y="137">'+fmtN(t*end.strain*100)+'</text>';
    }).join("");
    const markers=data.map(p=>'<circle cx="'+x(p)+'" cy="'+y(p)+'" r="'+(data.length>32?1.4:3)+
      '"><title>'+percent(p)+'% · '+p.force_N+' N</title></circle>').join("");
    return '<div class="axPlot"><svg viewBox="0 0 282 158" role="img" aria-label="伸长率与拉力曲线">'+
      '<text x="5" y="12">拉力 (N)</text>'+grid+
      '<text x="152" y="154" text-anchor="middle">伸长率 (%)</text>'+
      '<polyline points="'+data.map(p=>x(p)+","+y(p)).join(" ")+'"/>'+markers+'</svg>'+
      '<div><span>'+data.length+' 点</span><span>0–'+percent(end)+'%</span><span>0–'+end.force_N+' N</span></div></div>';
  }
  function html(c,scalar) {
    return '<div class="axEditor"><div class="matModes" role="group" aria-label="轴向材料模型">'+
      '<button type="button" data-axial="constant">常数 EA</button>'+
      '<button type="button" data-axial="curve">拉力曲线</button></div>'+
      '<div class="axConstant">'+(isAxialCurve(c.line?.EA)?
        '<label class="matInput">常数 EA (N)<input type="number" aria-label="替换为常数 EA" min="0" step="any"></label>'+
        '<button type="button" class="primary" data-ax-reset>用常数替换曲线</button>':scalar)+'</div>'+
      '<div class="axTable" hidden><div class="matActions"><button type="button" data-ax-import class="border">'+
      icon("Upload")+'导入 CSV</button><input type="file" accept=".csv,text/csv" hidden data-ax-file>'+
      '<a download="force_strain.csv" href="data:text/csv;charset=utf-8,strain_percent%2Cforce_N%0A0%2C0%0A1%2C100%0A2%2C250%0A">CSV 示例</a></div>'+
      '<div class="axFilename"></div><div class="axHeader"><span>伸长率 (%)</span><span>拉力 (N)</span></div>'+
      '<div class="axRows"></div><div class="matActions">'+
      '<button type="button" class="border" data-ax-add>'+icon("Plus")+'添加点</button>'+
      '<button type="button" data-ax-cancel>撤销预览</button></div>'+
      '<div class="axPreview"></div><button type="button" class="primary" data-ax-apply></button></div>'+
      '<div class="axStatus" role="status"></div></div>';
  }
  function bind(panel,{config,apply,csv}) {
    const root=panel.querySelector(".axEditor");
    const get=q=>root.querySelector(q), rows=get(".axRows"), preview=get(".axPreview");
    const active=config().line?.EA, existing=isAxialCurve(active);
    const accept=get("[data-ax-apply]"), upload=get("[data-ax-file]"), status=get(".axStatus");
    let file=csv, original=existing?active:null, candidate=null, seq=0, reading=false;
    function fill(data) {
      rows.innerHTML=data.map(([s,f],i)=>'<div><input type="number" step="any" min="0" aria-label="第 '+(i+1)+
        ' 点伸长率 (%)" value="'+esc(s)+'"><input type="number" step="any" min="0" aria-label="第 '+(i+1)+
        ' 点拉力 (N)" value="'+esc(f)+'"><button type="button" data-ax-remove="'+i+
        '" title="删除第 '+(i+1)+' 点" aria-label="删除第 '+(i+1)+' 点">'+icon("X")+'</button></div>').join("");
      get("[data-ax-add]").disabled=data.length>=256;
      icons();
    }
    const values=()=>[...rows.children].map(row=>[...row.querySelectorAll("input")].map(x=>x.value));
    const table=curve=>curve.points.map(p=>[String(100*p.strain),String(p.force_N)]);
    function reset() {
      file=csv;
      original=existing?active:null;
      fill(existing?table(active):[["0","0"],["",""]]);
    }
    function refresh() {
      const c=config(), curve=!get(".axTable").hidden;
      status.textContent="";
      candidate=null;
      accept.disabled=true;
      panel.dataset.pending=String(curve!==existing);
      if (!curve) return;
      panel.dataset.pending="true";
      preview.replaceChildren();
      get(".axFilename").textContent=file?file.name:"手动输入 · 2 表示 2%";
      if (reading) {status.textContent="正在校验 CSV…";return;}
      try {
        const input=values();
        // Keep the exact stored strains if the percent cells have not changed.
        const next=axialTable(input);
        if (original) {
          const before=table(original);
          next.points.forEach((p,i)=>{if(input[i][0]===before[i]?.[0])p.strain=original.points[i].strain;});
          checkAxialCurve(next);
        }
        const pts=next.points;
        preview.innerHTML=chart(next)+'<details><summary>应变与分段斜率</summary>'+
          '<div class="axSlopes"><div><span>应变 (1)</span><span>本段斜率 (N)</span></div>'+
          pts.map((p,i)=>'<div><span>'+fmtN(p.strain)+'</span><span>'+
            (i?fmtN((p.force_N-pts[i-1].force_N)/(p.strain-pts[i-1].strain)):"/")+
            '</span></div>').join("")+'</div></details>';
        const unchanged=sameCurve(next,active) && file===csv;
        panel.dataset.pending=String(!unchanged);
        accept.textContent=unchanged?"已应用":enableIteration(c)?"应用曲线并开启非线性迭代":"应用拉力曲线";
        checkCurveModel(c,true);
        if (!unchanged) {
          candidate=next;
          accept.disabled=false;
          status.textContent="预览中，草稿未改变。";
        }
      } catch(e) {
        accept.textContent="应用拉力曲线";
        status.textContent=e.message;
      }
    }
    function choose(curve) {
      ++seq; reading=false;
      get(".axTable").hidden=!curve;
      get(".axConstant").hidden=curve;
      for(const b of root.querySelectorAll("[data-axial]"))
        b.setAttribute("aria-pressed",String((b.dataset.axial==="curve")===curve));
      refresh();
    }
    function edited(){
      ++seq; reading=false; file=null;
      refresh();
    }
    for(const b of root.querySelectorAll("[data-axial]")) b.onclick=()=>choose(b.dataset.axial==="curve");
    rows.oninput=edited;
    rows.onclick=e=>{
      const b=e.target.closest("[data-ax-remove]");
      if (!b) return;
      const data=values();
      data.splice(+b.dataset.axRemove,1);
      fill(data);edited();
    };
    get("[data-ax-add]").onclick=()=>{
      fill([...values(),["",""]]);edited();
      rows.lastElementChild.firstElementChild.focus();
    };
    get("[data-ax-cancel]").onclick=()=>{reset();choose(existing);};
    get("[data-ax-import]").onclick=()=>upload.click();
    upload.onchange=async()=>{
      const f=upload.files[0];
      upload.value="";
      if (!f) return;
      const id=++seq;
      reading=true;refresh();
      try {
        const {next,source}=await read(f);
        if (!root.isConnected || id!==seq) return;
        file=source;original=next;reading=false;
        fill(table(next));refresh();
      } catch(e) {
        if (id!==seq) return;
        reading=false;refresh();
        status.textContent="导入失败，已保留原表。"+e.message;
      }
    };
    accept.onclick=()=>{
      try {
        if (!candidate || reading) return;
        checkCurveModel(config(),true);
        apply(null,null,{EA:candidate},file);
      } catch(e) {status.textContent=e.message;}
    };
    if (existing) get("[data-ax-reset]").onclick=()=>{
      const ea=get(".axConstant input").valueAsNumber;
      if (!Number.isFinite(ea) || ea<=0) {status.textContent="请填写大于零的 EA。";return;}
      try {apply(null,null,{EA:ea},null);} catch(e) {status.textContent=e.message;}
    };
    reset();choose(existing);
    return refresh;
  }
  return {html,bind,chart,enableIteration,read};
})();
