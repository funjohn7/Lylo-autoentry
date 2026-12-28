"use strict";
(() => {
  const field = id => document.getElementById(id);
  const requestedEnv = new URLSearchParams(location.search).get("env");
  if (requestedEnv === "prod" || requestedEnv === "uat") field("tripEnv").value = requestedEnv;
  const environment = () => field("tripEnv").value;
  const endpoint = path => "trips/"+path+"?env="+environment();
  const statuses = ["已完成","已取消","待司机","已分配司机","待拼车","拼车中","行程中","未知状态"];
  const format = number => number.toLocaleString("zh-CN");
  const rate = (n,total) => total ? (100*n/total).toFixed(2)+"%" : "—";
  const sgDate = new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Singapore",year:"numeric",month:"2-digit",day:"2-digit"});
  let interval = 300, timer, generation = 0, snapshotKey = "", last = null;
  const show = (id,text) => { field(id).textContent = text; };
  function message(text,error=false) {
    show("tripMessage",text);
    field("tripMessage").dataset.error = String(error);
  }
  function moveDay(iso,delta) {
    const date = new Date(iso+"T00:00:00Z");
    date.setUTCDate(date.getUTCDate()+delta);
    return date.toISOString().slice(0,10);
  }
  function filters() {
    const today = sgDate.format(new Date());
    const period = field("tripPeriod").value;
    const custom = period === "custom";
    field("tripStart").disabled = field("tripEnd").disabled = !custom;
    if (!custom) {
      field("tripStart").value = period === "today" ? today : moveDay(today,-30);
      field("tripEnd").value = period === "today" ? today : moveDay(today,-1);
    }
    return {start:field("tripStart").value,end:field("tripEnd").value,swat:field("tripSwat").checked,
            project:field("tripProject").value.trim(),service:field("tripService").value};
  }
  function reset() {
    last = null;
    snapshotKey = "";
    for (const id of ["tripTotal","tripCompleted","tripCancelled","tripBacklog"]) show(id,"—");
    field("tripCharts").hidden = true;
  }
  function renderTrend(data,f) {
    const counts = new Map(data.daily), points = [];
    for (let day=f.start; day<=f.end; day=moveDay(day,1)) points.push([day,counts.get(day)||0]);
    const peak = points.reduce((max,point)=>Math.max(max,point[1]),1);
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns,"svg");
    svg.setAttribute("viewBox","0 0 740 150");
    svg.setAttribute("preserveAspectRatio","none");
    svg.setAttribute("role","img");
    svg.setAttribute("aria-label","每日行程量，峰值 "+peak+" 趟");
    const width = 740 / points.length;
    points.forEach(([day,n],i)=>{
      const bar=document.createElementNS(ns,"rect"), height=145*n/peak;
      Object.entries({x:(i+.1)*width,y:150-height,width:width*.8,height,fill:"currentColor"}).forEach(([k,v])=>bar.setAttribute(k,String(v)));
      const title=document.createElementNS(ns,"title");
      title.textContent=day+" · "+n+" 趟";
      bar.append(title); svg.append(bar);
    });
    const axis=document.createElement("div"); axis.className="axis";
    for(const text of [f.start,"峰值 "+format(peak)+" 趟",f.end]){
      const label=document.createElement("span");label.textContent=text;axis.append(label);
    }
    const details=document.createElement("details"),summary=document.createElement("summary");
    details.className="tripDetail";summary.textContent="逐日数量"; details.append(summary);
    const wrap=document.createElement("div"), table=document.createElement("table");
    wrap.className="tripTable";
    const columns=statuses.filter(name=>data.statuses[name]);
    table.createTHead().append(tableRow(["新加坡日期","总量（趟）",...columns.map(s=>s+"（趟）")],"th"));
    const body=table.createTBody();
    for (const [day,n] of points) {
      const counts=data.dailyStatuses[day] || {};
      body.append(tableRow([day,format(n),...columns.map(s=>format(counts[s]||0))],"td"));
    }
    wrap.append(table); details.append(wrap);field("tripTrend").replaceChildren(svg,axis,details);
  }
  function tableRow(values,tag) {
    const row=document.createElement("tr");
    values.forEach(value=>{const cell=document.createElement(tag);cell.textContent=value;row.append(cell);});
    return row;
  }
  function render(data,f) {
    const pending=Object.values(data.backlog).reduce((a,b)=>a+b,0);
    show("tripTotal",format(data.total)); show("tripCompleted",rate(data.statuses["已完成"]||0,data.total));
    show("tripCancelled",rate(data.statuses["已取消"]||0,data.total)); show("tripBacklog",format(pending));
    field("tripCharts").hidden=!data.total;
    if (!data.total) return;
    renderTrend(data,f);
    const columns=statuses.filter(s=>data.statuses[s]);
    field("tripProjectHead").replaceChildren(tableRow(["项目","总量（趟）","完成率","取消率",...columns.map(s=>s+"（趟）")],"th"));
    field("tripProjects").replaceChildren(...data.projects.map(p=>tableRow([p.name,format(p.count),
      rate(p.statuses["已完成"]||0,p.count),rate(p.statuses["已取消"]||0,p.count),...columns.map(s=>format(p.statuses[s]||0))],"td")));
    Array.from(field("tripProjects").rows).forEach((row,i)=>{
      const project=data.projects[i], cell=row.cells[0], chart=document.createElement("div");
      chart.className="projectStrip"; chart.setAttribute("aria-hidden","true");
      for(const [j,label] of statuses.entries()){
        const n=project.statuses[label]; if(!n) continue;
        const segment=document.createElement("progress");
        segment.className="segment s"+j; segment.value=segment.max=1;
        segment.style.flexGrow=String(n);
        segment.title=label+" "+n+" 趟"; chart.append(segment);
      }
      cell.append(chart);
    });
    if(!f.project) field("tripProjectNames").replaceChildren(...data.projects.map(p=>new Option(p.name,p.name)));
    const backlog=field("tripOpen"); backlog.replaceChildren();
    if(!pending) backlog.textContent="所选日期内无历史未关闭行程。";
    for (const [label,n] of Object.entries(data.backlog).sort((a,b)=>b[1]-a[1])) {
      const row=document.createElement("div"), meter=document.createElement("meter"),count=document.createElement("span");
      row.className="tripBar"; meter.min=0;meter.max=pending;meter.value=n;meter.setAttribute("aria-label",label);
      count.textContent=format(n)+" 趟";row.append(label,meter,count);backlog.append(row);
    }
  }
  const timestamp = data => new Date(data.updated).toLocaleString("zh-CN",{timeZone:"Asia/Singapore",hour12:false});
  async function refresh(force=false) {
    const run=++generation;
    clearTimeout(timer);
    const f=filters(), key=environment()+JSON.stringify(f);
    if(snapshotKey!==key) reset();
    const scope = field("tripScope");
    scope.replaceChildren();
    const items = [
      [environment() === "prod" ? "生产" : "UAT"],
      [f.start + " 至 " + f.end],
      [f.project || "全部项目", Boolean(f.project)],
      [f.service ? field("tripService").selectedOptions[0].textContent : "全部服务", Boolean(f.service)],
      [f.swat ? "包含 SWAT" : "不含 SWAT"]
    ];
    if (f.start <= sgDate.format(new Date()) && sgDate.format(new Date()) <= f.end) items.push(["当日数据仍在更新"]);
    for (const [label, businessValue] of items) {
      const span = document.createElement("span");
      if (businessValue) span.translate = false;
      span.textContent = label;
      if (scope.childNodes.length) scope.append(" · ");
      scope.append(span);
    }
    if(!f.start || !f.end || f.end<f.start) {message("请设置有效的起止日期。",true);return;}
    message(last?"正在刷新 · 上次成功 "+timestamp(last):"正在读取行程…");
    try {
      const response=await fetch("/api/"+endpoint("summary"),{method:"POST",headers:{"X-AutoEntry":"1","Content-Type":"application/json"},
        cache:"no-store",body:JSON.stringify({...f,refresh:force})});
      const data=await response.json();
      if(run!==generation) return;
      if(!response.ok){
        reset();
        if(response.status===401 || response.status===403){
          field("tripProjectNames").replaceChildren();
          field("tripService").replaceChildren(new Option("全部服务",""));
        }
        throw new Error(data.error || "查询失败");
      }
      snapshotKey=key;last=data;render(data,f);
      message((data.stale?"刷新失败，数据可能过期 · ":data.total?"":"查询成功，当前范围无行程 · ")+
        "最后成功 "+timestamp(data)+" SGT · 每 "+interval+" 秒刷新",data.stale);
      let services;
      try {
        services=await api(endpoint("services"));
      } catch(err) {
        if(run===generation) message(field("tripMessage").textContent+" · 服务类型列表加载失败",true);
        return;
      }
      if(run!==generation) return;
      const select=field("tripService");
      select.replaceChildren(new Option("全部服务",""),...services.map(s=>new Option(s.name,s.id)));
      select.value=f.service;
    } catch(err) {
      if(run===generation) message(last?"数据可能过期 · 最后成功 "+timestamp(last)+" SGT · "+err.message:err.message,true);
    } finally {
      if(run===generation && !field("trips").hidden) {
        // All tabs poll on the same clock tick. A slow sync skips missed ticks.
        const period=interval*1000;
        timer=setTimeout(()=>refresh(true),period-(Date.now()%period));
      }
    }
  }
  field("tripFilters").onsubmit=e=>{e.preventDefault();refresh(true);};
  field("tripFilters").onchange=e=>{if(e.target.id==="tripEnv"){
    field("tripProject").value="";
    field("tripService").replaceChildren(new Option("全部服务",""));
    field("tripProjectNames").replaceChildren();
  }
  if(e.target.matches("input,select")) refresh();};
  field("tripLogin").onclick=async()=>{
    try {await api(endpoint("connect"),{});message("请在专用窗口完成登录并进入 Trips，再点击刷新数据。");}
    catch(err){message(err.message,true);}
  };
  async function enter() {
    try {interval=(await api("trips/config")).interval;}catch(err){message(err.message,true);return;}
    if(!field("trips").hidden) refresh();
  }
  window.addEventListener("workspace:navigate",event=>{
    ++generation;clearTimeout(timer);
    if(event.detail==="trips") enter();
  });
  if(!field("trips").hidden) enter();
})();
