const source = "https://morpheus.swatmobility.com", wa = "https://web.whatsapp.com";
const scope = new URLSearchParams({projectId:"", organizationId:""});
const pause = ms => new Promise(resolve=>setTimeout(resolve,ms));
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
async function nav(id,url) {
  await chrome.tabs.update(id,{url});
  for(let i=0;i<150;i++){
    const tab=await chrome.tabs.get(id);
    if(tab.status==="complete" && (tab.url===url ||
        (url.startsWith(wa+"/send?") && tab.url && new URL(tab.url).origin===wa))) return;
    await pause(150);
  }
  throw Error("页面未就绪，请核对登录 / Check sign-in and page loading");
}
// Runs in an isolated world. Every operation is limited to a known origin and route.
async function dom(origin, path, action, arg) {
  if(location.origin!==origin || (path!==null && location.pathname!==path)) throw Error("页面已切换 / Tab changed");
  const visible=e=>e && e.getClientRects().length;
  const all=(selector,root=document)=>[...root.querySelectorAll(selector)].filter(visible);
  const txt=e=>e?.innerText.trim()||"";
  const exact=(selector,label,root)=>all(selector,root).find(e=>txt(e)===label);
  async function wait(fn) {
    for(let i=0;i<100;i++){
      if(location.origin!==origin || (path!==null && location.pathname!==path)) throw Error("页面已切换 / Tab changed");
      const result=fn(); if(result) return result;
      await new Promise(r=>setTimeout(r,150));
    }
    throw Error("页面字段或登录状态待核对 / Check page fields and sign-in");
  }
  const field=(label,root)=>exact("dt",label,root)?.nextElementSibling;
  if(action==="account") return !!await wait(()=>document.querySelector("#pane-side"));
  if(action==="chat"){
    const invalid=()=>/phone number.{0,80}(invalid|isn.t on WhatsApp|not on WhatsApp)|号码.{0,20}(无效|未注册)/i.test(all('[role=dialog], [role=alert]').map(txt).join(" "));
    const editor=await wait(()=>invalid()?"invalid":all('#main footer [contenteditable=true][role=textbox]')[0]);
    if(editor==="invalid") return "failed";
    const norm=s=>s.replace(/\s+/g," ").trim();
    const messages=()=>all("#main .message-out");
    const msgid=e=>e.closest("[data-id]")?.dataset.id||e.querySelector("[data-id]")?.dataset.id;
    const old=new Set(messages().map(msgid));
    if(norm(txt(editor))!==norm(arg.message)) throw Error("草稿已变化 / Draft changed");
    const btn=all('#main footer button,#main footer [role=button]').find(b=>b.querySelector('[data-icon=send],[data-icon=wds-ic-send-filled]'));
    if(!btn) throw Error("找不到发送按钮 / Send unavailable");
    if(Date.parse(arg.pickup)<=Date.now()) return "expired";
    btn.click();
    try {return await wait(()=>{
      const msg=messages().find(e=>msgid(e)&&!old.has(msgid(e))&&all(".selectable-text",e).some(t=>norm(txt(t))===norm(arg.message)));
      if(msg?.querySelector('[data-icon=msg-error],[data-icon=msg-error-filled]')) return "failed";
      if(msg?.querySelector('[data-icon^=msg-dblcheck]')) return "delivered";
      if(msg?.querySelector('[data-icon=msg-check]')) return "sent";
    });} catch{return "unknown";}
  }
  if(action==="phone"){
    (await wait(()=>exact("button","Profile"))).click();
    const cell=await wait(()=>field("Mobile"));
    if(txt(cell).includes("*")){
      exact("button","visibility",cell)?.click();
      try {await wait(()=>!txt(cell).includes("*"));} catch{return "";}
    }
    return txt(cell).replace(/visibility(_off)?|[\s()-]/g,"");
  }
  if(action==="detail"){
    const date=txt(await wait(()=>field("Pickup Date")));
    const status=txt(field("Status"));
    const vehicle=field("Vehicle No.");
    const block=vehicle?.closest("dl")?.parentElement;
    const ok=txt(block?.previousElementSibling)==="Offered";
    return {date,status,clock:ok?txt(field("Pickup",block)?.querySelector("span")):"",plate:ok?txt(vehicle):""};
  }
  if(action==="trips") (await wait(()=>exact("button","Trips"))).click();
  const pager=()=>document.body.innerText.match(/Showing\s+([\d,]+)\s*[-–]\s*([\d,]+)\s+of\s+([\d,]+)/i);
  const stamp=()=>{const m=pager();return m&&m.slice(1).map(s=>Number(s.replaceAll(",","")));};
  let range=await wait(()=>stamp()||(/^No (data|trips|records|results)( found| available)?[.!]?$/im.test(document.body.innerText)?[0,0,0]:null));
  const found=[], seen=new Set(), total=range[2];
  const targeted = action === "passengerList" && arg.scope === "specific";
  const normalize = s => s.trim().toLowerCase();
  const targets = new Map();
  const matched = new Set();
  if (action === "passengerList") {
    if (!["specific","all"].includes(arg.scope)) throw Error("Invalid passenger scope");
    if (targeted) {
      if (!["Name","Employee ID"].includes(arg.field) || !Array.isArray(arg.targets)) throw Error("Invalid passenger selection");
      for (const entry of arg.targets) {
        const key = normalize(entry);
        if (key) targets.set(key,entry.trim());
      }
      if (!targets.size) throw Error("Empty passenger list");
    }
  }
  while(range[2]){
    const controls=all("button").filter(b=>txt(b)==="more_vert" && b.closest("tr"));
    if(controls.length!==range[1]-range[0]+1 || total!==range[2]) throw Error("分页已变化 / Pagination changed");
    for(const button of controls){
      const tr=button.closest("tr"), headers=[...tr.closest("table").querySelectorAll("thead tr:first-child > *")].map(e=>txt(e).split("\n")[0]);
      if (targeted) {
        const column = headers.indexOf(arg.field);
        if (column < 0) return {passengers:[],problem:"请在 Morpheus 显示该列 / Show column in Morpheus: "+arg.field};
        const key = normalize(txt(tr.cells[column]));
        if (!targets.has(key)) continue;
        if (matched.has(key)) return {passengers:[],problem:"匹配到多位乘客，请使用唯一 Employee ID / Multiple matches: "+targets.get(key)};
        matched.add(key);
      }
      const date=txt(tr.cells[headers.indexOf("Date")]);
      if(action==="trips"){
        const day=Date.parse(date.replace(/^\w{3},\s*/,"")+" 00:00 GMT+0800");
        if(!Number.isFinite(day)) throw Error("行程日期无法识别 / Invalid trip date");
        if(day+86400000<=Date.now()||/cancel|complet|no.show|reject|expired|deleted|failed/i.test(txt(tr.cells[headers.indexOf("State")]))) continue;
      }
      button.click();
      const link=await wait(()=>exact("a",action==="passengerList"?"View":"View details"));
      const url=new URL(link.href), prefix=action==="passengerList"?"/v2/passengers/":"/v2/service_sessions/trip-detail/";
      if(url.origin!==origin||!url.pathname.startsWith(prefix)) throw Error("详情链接已变化 / Detail link changed");
      const id=url.pathname.slice(prefix.length);
      for(const [k,v] of new URLSearchParams(location.search)) if(["projectId","organizationId"].includes(k)&&url.searchParams.has(k)&&url.searchParams.get(k)!==v) throw Error("项目已变化 / Project changed");
      if(seen.has(id)) throw Error("重复分页 / Duplicate page");
      seen.add(id); found.push({id,date});
      link.dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",code:"Escape",bubbles:true}));
      if(visible(link)) document.body.click();
      await wait(()=>!visible(link));
    }
    if(range[1]>=total) break;
    const next=all("i,span,button,a").find(e=>txt(e)==="chevron_right");
    if(!next) throw Error("找不到下一页 / Next page unavailable");
    next.click();const expected=range[1]+1;
    range=await wait(()=>{const s=stamp();return s?.[0]===expected&&s;});
  }
  if (action === "passengerList") {
    const missing = [...targets].filter(([key])=>!matched.has(key)).map(([,label])=>label);
    return missing.length ? {passengers:[],problem:"未找到乘客 / Passenger not found: "+missing.join(", ")} : {passengers:found};
  }
  return found;
}
async function run({action,arg={}},sender){
  if(new URL(sender.url).origin!=="http://127.0.0.1:8765") throw Error("Invalid workspace");
  const origin=["account","chat"].includes(action)?wa:source;
  const tabs=await chrome.tabs.query({url:origin+"/*",windowId:sender.tab.windowId});
  if(tabs.length!==1) throw Error("请在当前 Chrome 窗口保留一个已登录标签页 / Keep one signed-in tab: "+origin);
  const tab=tabs[0];
  if(action==="check") return tab.id;
  if(arg.tabId && arg.tabId!==tab.id) throw Error("标签页已变化 / Tab changed");
  let path;
  if(action==="account") path=new URL(tab.url).pathname;
  else if(action==="chat"){
    if(!/^\+[1-9]\d{6,14}$/.test(arg.phone)) throw Error("Invalid phone");
    path=null;await nav(tab.id,wa+"/send"+"?"+new URLSearchParams({phone:arg.phone.slice(1),text:arg.message}));
  } else {
    if(!["passengerList","phone","detail","trips"].includes(action)) throw Error("Unknown action");
    if(action!=="passengerList"&&!uuid.test(arg.id)) throw Error("Invalid ID");
    path=action==="passengerList"?"/v2/passengers":(action==="detail"?"/v2/service_sessions/trip-detail/":"/v2/passengers/")+arg.id;
    if (![scope.get("projectId"),scope.get("organizationId")].every(value=>uuid.test(value)))
      throw Error("请在扩展的 worker.js 配置 Morpheus 项目和组织 / Configure the Morpheus project and organization in worker.js");
    await nav(tab.id,source+path+"?"+scope);
  }
  const [reply]=await chrome.scripting.executeScript({target:{tabId:tab.id},func:dom,args:[origin,path,action,arg]});
  if(reply.result===undefined) throw Error("页面未就绪，请核对登录 / Check page and sign-in");
  return action==="account"?tab.id:reply.result;
}
chrome.runtime.onMessage.addListener((msg,sender,respond)=>{
  run(msg,sender).then(result=>respond({result}),e=>respond({error:e.message}));
  return true;
});
