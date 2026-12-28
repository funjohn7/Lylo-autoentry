(() => {
  const el = id => document.getElementById(id);
  const labels = {
    ready:"待发送", blocked:"资料待补全", failed:"发送失败", unknown:"发送结果待核对",
    sending:"发送中", sent:"已发送（单勾）", delivered:"已送达", expired:"接车时间已过"
  };
  const selected = new Set();
  let rows = [], failed = [], issues = [], active = false, pending = false, timer;
  let previewMatchesScope = true;
  const token = row => JSON.stringify([row.passenger,row.trip,row.phone,row.pickup,row.plate]);
  function buttons() {
    for (const id of ["morSource","morWhatsApp","morScan","morScope","morMatch","morTargets","morAll"])
      el(id).disabled = pending;
    el("morSend").disabled = pending || !selected.size;
    const ready = rows.filter(row => row.state === "ready");
    el("morAll").checked = ready.length > 0 && ready.every(r => selected.has(token(r)));
    el("morAll").indeterminate = selected.size > 0 && !el("morAll").checked;
  }
  function draw() {
    const table = el("morRows"), failures = el("morFailures");
    table.replaceChildren(); failures.replaceChildren();
    for (const row of rows) {
      const key = token(row), tr = table.insertRow(), cell = tr.insertCell();
      if (row.state === "ready") {
        const box = document.createElement("input");
        box.type = "checkbox"; box.checked = selected.has(key); box.disabled = pending;
        box.setAttribute("aria-label", row.trip);
        box.onchange = () => { if (box.checked) selected.add(key); else selected.delete(key); buttons(); };
        cell.append(box);
      }
      for (const text of [row.trip,row.phone,row.pickup.slice(0,16).replace("T"," "),row.plate,row.message]) {
        const td = tr.insertCell(); td.translate = false; td.textContent = text || "—";
      }
      tr.insertCell().textContent = labels[row.state];
    }
    const needsReview = rows.filter(row => ["unknown","blocked"].includes(row.state));
    for (const row of [...failed,...needsReview,...issues]) {
      const line = document.createElement("p"), reason = document.createElement("span");
      reason.textContent = row.reason;
      line.append(row.phone || "—", " · ", row.trip || row.passenger, " · ",reason); failures.append(line);
    }
    if (!failures.childElementCount) failures.textContent = "暂无失败或待核对记录";
    el("morCopy").disabled = !failed.some(row => row.phone);
    buttons();
  }
  async function refresh() {
    clearTimeout(timer);
    try {
      const state = await api("morpheus/status");
      rows = previewMatchesScope ? state.rows : state.rows.filter(r=>r.state!=="ready"); failed = state.failures || []; issues = state.issues || []; pending = state.busy;
      el("morStop").hidden = state.progress !== "正在扫描";
      const ready = new Set(rows.filter(r=>r.state==="ready").map(token));
      for (const key of selected) if (!ready.has(key)) selected.delete(key);
      el("morProblem").textContent = state.problem;
      el("morStatus").replaceChildren();
      const scope = {all:"所有乘客", specific:"指定乘客"}[state.scope];
      for (const text of [state.progress,scope,"已扫描乘客",String(state.scanned),"已核对的未来行程",String(state.found ?? 0)]) {
        if (text) { const span = document.createElement("span"); span.textContent = text; el("morStatus").append(span," "); }
      }
      draw();
    } catch (err) {
      pending = true; buttons(); el("morProblem").textContent = err.message;
    }
    if (active) timer = setTimeout(refresh,pending ? 1400 : 12000);
  }
  async function action(path, body = {}) {
    pending = true; buttons(); clearTimeout(timer);
    try {
      await navigator.locks.request("lylo-passenger-notices",{ifAvailable:true},async lock=>{
        if(!lock) throw Error("其他工作台正在处理 / Another workspace is busy");
        if(path==="scan"){
          invalidatePreview();
          await api("morpheus/browser/scan",body);
          previewMatchesScope = true;
        } else {
          await api("morpheus/browser/"+path,body);
        }
      });
    } catch(err){ notice(err.message,true); }
    finally {el("morStop").hidden=true;await refresh();}
  }
  el("morSource").onclick = () => action("open/source");
  el("morWhatsApp").onclick = () => action("open/whatsapp");
  el("morStop").onclick = async () => {
    try { await api("morpheus/browser/stop",{}); await refresh(); } catch(err) { notice(err.message,true); }
  };
  function updateScope() {
    const specific = el("morScope").value === "specific";
    el("morMatchLabel").hidden = el("morTargetLabel").hidden = !specific;
    el("morTargets").required = specific;
  }
  function invalidatePreview() {
    previewMatchesScope = false;
    selected.clear();
    rows = rows.filter(row=>row.state !== "ready");
    draw();
  }
  el("morScope").onchange = () => { updateScope(); invalidatePreview(); };
  el("morMatch").onchange = invalidatePreview;
  el("morTargets").oninput = invalidatePreview;
  updateScope();
  el("morScan").onclick = () => {
    const scope = el("morScope").value;
    const targets = scope === "specific" ? el("morTargets").value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean) : [];
    if (scope === "specific" && !targets.length) {
      notice("请先输入指定乘客名单",true); el("morTargets").focus(); return;
    }
    selected.clear();
    action("scan",{scope,field:el("morMatch").value,targets});
  };
  el("morAll").onchange = () => {
    selected.clear();
    if (el("morAll").checked) rows.filter(r=>r.state==="ready").forEach(r=>selected.add(token(r)));
    draw();
  };
  el("morSend").onclick = () => {
    if (selected.size && window.lyloLocale.confirm("通过 WhatsApp 发送已选的 "+selected.size+" 条通知？"))
      action("send",{selected:Array.from(selected,key=>JSON.parse(key))});
  };
  el("morCopy").onclick = async () => {
    const numbers = new Set(failed.map(r=>r.phone).filter(Boolean));
    try { await navigator.clipboard.writeText([...numbers].join("\n")); notice("已复制失败号码"); }
    catch { notice("请在失败清单中选中号码并复制",true); }
  };
  function showModule(visible) {
    active = visible; clearTimeout(timer);
    if (active) refresh();
  }
  window.addEventListener("workspace:navigate", event => showModule(event.detail === "morpheus"));
  if (!el("morpheus").hidden) showModule(true);
})();
