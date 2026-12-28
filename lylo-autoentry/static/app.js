"use strict";

const $ = id => document.getElementById(id);
const escapeHTML = value => String(value ?? "").replace(/[&<>"']/g, c =>
  ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"})[c]);
const clone = value => JSON.parse(JSON.stringify(value));
const option = (value, label, selected) =>
  `<option value="${escapeHTML(value)}" ${selected ? "selected" : ""}>${escapeHTML(label)}</option>`;
const choices = (names, selected) => names.map(name => option(name, name, name === selected)).join("");
const icons = {
  browser: "M3 4h18v16H3z M3 9h18 M6 6.5h.1 M9 6.5h.1",
  grid: "M3 4h18v16H3z M3 9h18 M3 14.5h18 M10 9v11",
  check: "M9 4H5v17h14V4h-4 M9 2h6v4H9z M8 13l3 3 5-6",
  layers: "M2 8l10-5 10 5-10 5z M2 12l10 5 10-5 M2 16l10 5 10-5",
  list: "M4 5h1 M9 5h11 M4 12h1 M9 12h11 M4 19h1 M9 19h11",
  download: "M12 3v12 M7 10l5 5 5-5 M4 15v5h16v-5",
  external: "M14 3h7v7 M21 3L10 14 M10 5H4v15h15v-6",
  play: "M6 4l13 8-13 8z"
};
document.querySelectorAll("[data-icon]").forEach(el => {
  el.insertAdjacentHTML("afterbegin", `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[el.dataset.icon]}"/></svg>`);
});

const pages = {
  "data-entry": ["Lylo Data Entry", "从订单邮件或网页插件结果提取字段，核对后写入 Excel。"],
  morpheus: ["Morpheus 乘客通知","核对未来行程，使用 WhatsApp Web 发送接车通知。"],
  trips: ["Concierge Trips 运营仪表盘", "按行程日期查看履约情况与历史未关闭行程。"],
  collect: ["网站采集", "在专用浏览器中登录，打开需要录入的订单列表。"],
  map: ["Excel 映射", "选择工作表，将网页字段对应到目标列。"],
  review: ["核对与写入", "检查订单，确认后将合格记录追加到目标工作表。"],
  templates: ["配置模板", "为不同网站和工作簿保存可重复使用的录入设置。"],
  logs: ["执行日志", "最近 100 条本地记录，按时间倒序排列。"]
};
const states = {idle:"待连接", opening:"正在连接", connected:"已连接", running:"采集中",
  paused:"已暂停", done:"采集完成", error:"操作失败", stopped:"已停止"};
const labels = {ready:"可写入", duplicate:"重复", invalid:"异常", skip:"手动跳过"};
const types = {text:"文本", date:"日期", time:"时间", integer:"整数", phone:"电话"};
const settings = ["url","channel","row","detail","next","wait_ms","delay_ms","max_pages","max_rows","minutes"];
let demo, book, templateNames = [], templateName = "", preferred = null;
let linkedBook = null;
let status = {state:"idle", job:"", rows:[], count:0, logs:[], seconds:0};
let rows = [], token = "", dirty = false, manuallyEdited = false, busy = false, written = 0;
let sort = {column:"", direction:1};
let noticeTimer;

function notice(message = "", error = false) {
  clearTimeout(noticeTimer);
  $("notice").hidden = !message;
  $("notice").className = error ? "error" : "";
  $("notice").textContent = message;
  if (message) {
    $("notice").scrollIntoView({block:"nearest"});
    if (!error) noticeTimer = setTimeout(() => notice(), 5500);
  }
}
function navigate(page) {
  Object.keys(pages).forEach(id => {
    $(id).hidden = page !== id;
    $("nav-"+id).classList.toggle("active", id === page);
    if (id === page) $("nav-"+id).setAttribute("aria-current","page");
    else $("nav-"+id).removeAttribute("aria-current");
  });
  $("title").textContent = $("crumb").textContent = pages[page][0];
  document.title = "Lylo AutoEntry · "+pages[page][0];
  $("subtitle").textContent = pages[page][1];
  $("metrics").hidden = ["templates","logs","trips","morpheus","data-entry"].includes(page);
  $("templatePicker").hidden = ["logs","trips","morpheus","data-entry"].includes(page);
  notice();
  window.dispatchEvent(new CustomEvent("workspace:navigate", {detail:page}));
  window.scrollTo(0,0);
}
document.querySelectorAll("[data-page]").forEach(el => {
  el.onclick = () => navigate(el.dataset.page);
});
async function api(path, body) {
  const options = {headers:{"X-AutoEntry":"1"}, cache:"no-store"};
  if (body !== undefined) {
    options.method = "POST";
    if (body instanceof FormData) options.body = body;
    else {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
  }
  let response;
  try { response = await fetch("/api/"+path,options); }
  catch { throw new Error("无法连接本地服务，请检查启动窗口。"); }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "操作失败，请检查设置。");
  return data;
}
async function act(fn) {
  if (busy) return;
  busy = true;
  notice();
  document.querySelectorAll("main section, #templatePicker").forEach(el => el.inert = true);
  try { await fn(); }
  catch (err) { notice(err.message,true); }
  finally {
    busy = false;
    document.querySelectorAll("main section, #templatePicker").forEach(el => el.inert = false);
    refreshActions();
  }
}
function sourceHelp() {
  const sample = $("url").value.trim() === demo.url;
  $("mode").textContent = sample ? "模拟订单" : "自定义网站";
  $("loginHelp").textContent = sample
    ? "首次试用时，打开浏览器并点击模拟登录，看到订单列表后回到这里开始采集。示例工作簿已预载。"
    : "仅采集已获平台及公司授权的数据。请在专用窗口手动登录并完成验证，停留在订单列表页。";
}
function fields() {
  return Array.from($("fields").tBodies[0].rows, tr => Object.fromEntries(
    Array.from(tr.querySelectorAll("[data-prop]"), el => [el.dataset.prop, el.value.trim()])));
}
function renderFields(list) {
  $("fieldCount").textContent = `${list.length} 个字段`;
  $("fields").tBodies[0].innerHTML = list.map((f,i) => `<tr>
    <td><input aria-label="字段名 ${i+1}" data-prop="name" value="${escapeHTML(f.name)}"></td>
    <td><select aria-label="位置 ${i+1}" data-prop="source">${option("list","列表",f.source==="list")}${option("detail","详情",f.source==="detail")}</select></td>
    <td><input aria-label="选择器 ${i+1}" data-prop="selector" value="${escapeHTML(f.selector)}"></td>
    <td><input aria-label="属性 ${i+1}" data-prop="attr" value="${escapeHTML(f.attr)}"></td>
    <td><button class="link danger" data-remove="${i}">删除</button></td></tr>`).join("");
}
function rules() {
  return Array.from($("mapping").tBodies[0].rows, (tr,i) => {
    const field = tr.querySelector(".source");
    return {
      column:book.columns[i],
      source:field.value === "field" ? field.selectedOptions[0].textContent : "",
      fixed:field.value === "fixed" ? tr.querySelector(".fixed").value : "",
      default:tr.querySelector(".default").value,
      type:tr.querySelector(".type").value,
      required:tr.querySelector(".required").checked
    };
  }).filter(rule => rule.source || rule.fixed || rule.default || rule.required);
}
function configuration() {
  const config = {sheet:book.sheet, header:book.header, key:$("key").value, fields:fields(), rules:rules()};
  for (const id of settings) {
    const el = $(id);
    config[id] = el.type === "number" ? (el.value === "" ? null : Number(el.value)) : el.value.trim();
  }
  return config;
}
function normalized(value) {
  const id = value.normalize("NFKC").toLowerCase().replace(/[\s_-]/g,"");
  return new Map([
    ["contactnumber","phone"],["phonenumber","phone"],["电话","phone"],["联系电话","phone"],
    ["bookingreference","bookingid"],["订单号","bookingid"],["订单编号","bookingid"],["预订编号","bookingid"],
    ["姓名","customername"],["客户姓名","customername"],["leadtraveller","customername"]
  ]).get(id) || id;
}
function suggest(column, names) {
  const id = normalized(column);
  const source = names.find(name => name === column) || names.find(name => normalized(name) === id) || "";
  const type = id.endsWith("date") ? "date" : id.endsWith("time") ? "time" :
    id === "passengercount" ? "integer" : id === "phone" ? "phone" : "text";
  return {column, source, type, required:!!source && ["bookingid","customername"].includes(id)};
}
function renderMapping(saved = null) {
  const names = fields().map(f => f.name).filter(Boolean);
  const key = book.columns.includes(saved?.key) ? saved.key : book.columns.find(c => normalized(c) === "bookingid");
  $("key").innerHTML = option("", "请选择查重列", !key) + choices(book.columns,key);
  $("mapping").tBodies[0].innerHTML = book.columns.map(column => {
    const rule = saved?.rules.find(r => r.column === column) || (saved ? {} : suggest(column,names));
    const name = escapeHTML(column);
    const fixed = !!rule.fixed;
    const missing = rule.source && !names.includes(rule.source);
    return `<tr><td>${name}</td><td>
      <select class="source" aria-label="${name} 来源">
        ${option("", "不映射", !rule.source && !fixed)}${option("fixed","固定值",fixed)}
        ${names.map(n => option("field",n,n===rule.source)).join("")}
        ${missing ? option("field",rule.source,true) : ""}
      </select>
      <input class="fixed" aria-label="${name} 固定值" placeholder="输入固定值" value="${escapeHTML(rule.fixed)}" ${fixed ? "" : "hidden"}>
      ${missing ? '<small class="danger">网页字段已移除，请重新选择</small>' : ""}
      </td><td><input class="default" aria-label="${name} 默认值" value="${escapeHTML(rule.default)}"></td>
      <td><select class="type" aria-label="${name} 类型">${Object.entries(types).map(([v,l])=>option(v,l,v===rule.type)).join("")}</select></td>
      <td><input type="checkbox" class="required" aria-label="${name} 必填" ${rule.required ? "checked" : ""}></td></tr>`;
  }).join("");
}
function refreshMapping() {
  renderMapping({key:$("key").value,rules:rules()});
  clearReview();
}
$("addField").onclick = () => { renderFields([...fields(),{source:"list"}]); refreshMapping(); };
$("fields").onclick = event => {
  const button = event.target.closest("[data-remove]");
  if (!button) return;
  renderFields(fields().filter((_,i) => i !== Number(button.dataset.remove)));
  refreshMapping();
};
$("fields").onchange = refreshMapping;
$("mapping").onchange = event => {
  const target = event.target;
  if (target.matches(".source")) {
    target.parentElement.querySelector(".fixed").hidden = target.value !== "fixed";
    target.parentElement.querySelector("small")?.remove();
  }
};
$("url").oninput = sourceHelp;
$("suggest").onclick = () => {
  if (!window.lyloLocale.confirm("用当前表头重新匹配？手动映射和未写入的预览修改将被清除。")) return;
  renderMapping();
  clearReview();
};

function showBook(info, keepSelection = false) {
  if (book && book.id !== info.id && !keepSelection) {
    $("quick").hidden = true;
  }
  book = info;
  $("filename").textContent = linkedBook ? linkedBook.handle.name : info.name;
  $("bookMode").textContent = linkedBook
    ? "已连接本地文件。写入前自动备份。开始录入前，请先保存并关闭 Excel 中的该文件。"
    : "副本模式。用 Chrome 的「连接本地 .xlsx」可直接追加到原文件。";
  $("write").lastChild.textContent = linkedBook ? "确认写入原文件" : "确认写入副本";
  $("sheet").innerHTML = choices(info.sheets,info.sheet);
  $("header").value = info.header;
  $("bookHint").textContent = info.warning || `已读取「${info.sheet}」第 ${info.header} 行，共 ${info.columns.length} 列。切换工作表或修改行号后，请重新读取表头。`;
}
async function useBook(info, applyPreferred = true, loadingTemplate = false) {
  const old = book ? configuration() : null;
  if (applyPreferred && preferred && (loadingTemplate || templateName !== "") && info.sheets.includes(preferred.sheet) &&
      (preferred.sheet !== info.sheet || preferred.header !== info.header)) {
    try { info = await api("book",{id:info.id,sheet:preferred.sheet,header:preferred.header}); }
    catch { notice("模板的表头无法读取，请手动选择工作表和表头行。",true); }
  }
  showBook(info);
  const candidates = loadingTemplate ? [preferred] : [old,preferred];
  const saved = candidates.find(c => c && c.sheet === info.sheet &&
    c.header === info.header && c.rules.every(r => info.columns.includes(r.column)));
  renderMapping(saved);
  clearReview();
  if (info.warning) notice(info.warning,true);
}
async function loadBook(file, link = null) {
  const data = new FormData();
  data.append("file",file);
  const info = await api("book",data);
  linkedBook = link;
  await useBook(info);
}
async function fileHash(file) {
  const hash = await crypto.subtle.digest("SHA-256",await file.arrayBuffer());
  return Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2,"0")).join("");
}
$("connectBook").hidden = typeof window.showOpenFilePicker !== "function";
$("connectBook").onclick = () => act(async () => {
  let handle;
  try {
    [handle] = await window.showOpenFilePicker({
      types:[{description:"Excel .xlsx",accept:{
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":[".xlsx"]}}],
      excludeAcceptAllOption:true
    });
  } catch (err) {
    if (err.name === "AbortError") return;
    throw new Error("无法选择本地文件，请在 Chrome 中重试。");
  }
  const file = await handle.getFile();
  if (file.size > 25 * 1024 * 1024) throw new Error("工作簿超过 25 MB，请拆分。");
  await loadBook(file,{handle, hash:await fileHash(file)});
});
$("sample").onclick = () => act(async () => {
  const info = await api("book",{});
  linkedBook = null;
  await useBook(info);
});
$("upload").onchange = event => {
  const file = event.target.files[0];
  if (!file) return;
  event.target.value = "";
  act(async () => loadBook(file));
};
async function checkLinkedBook(target) {
  const file = await target.handle.getFile();
  if (file.size > 25 * 1024 * 1024 || await fileHash(file) !== target.hash)
    throw new Error("本地工作簿已更新。请关闭 Excel 并重新连接该文件。");
}
async function prepareLocalWrite() {
  if (!linkedBook) return null;
  const target = linkedBook;
  if (await target.handle.requestPermission({mode:"readwrite"}) !== "granted")
    throw new Error("Chrome 尚未授权写入。允许保存到所选文件，或上传文件生成副本。");
  await checkLinkedBook(target);
  return target;
}
async function writeBack(result, target) {
  if (!target) return "";
  let stream;
  try {
    if (result.inputHash !== target.hash)
      throw new Error("工作簿已切换。");
    const response = await fetch(result.output);
    if (!response.ok) throw new Error("无法读取结果副本。");
    const file = await response.blob();
    const hash = await fileHash(file);
    await checkLinkedBook(target);
    stream = await target.handle.createWritable({mode:"exclusive"});
    await stream.write(file);
    await checkLinkedBook(target);
    await stream.close();
    target.hash = hash;
    return "";
  } catch (err) {
    if (stream) await stream.abort().catch(() => {});
    linkedBook = null;
    return "写回原文件失败。已保留备份和可下载的结果副本。请检查文件是否被占用或更新。";
  }
}
$("sheet").onchange = () => { $("header").value = 0; };
$("inspect").onclick = () => act(async () => {
  await useBook(await api("book",{id:book.id,sheet:$("sheet").value,header:Number($("header").value)}),false);
});
function checkBook() {
  if (!book.columns.length || $("sheet").value !== book.sheet || Number($("header").value) !== book.header)
    throw new Error("请在 Excel 映射中读取所选工作表的表头。");
}
function renderTemplates() {
  $("preset").innerHTML = option("", "内置 · 模拟订单", templateName === "") +
    choices(templateNames,templateName) + (templateName === null ? option("","当前配置",true) : "");
  $("templateList").innerHTML = ["",...templateNames].map((name,index) => `<div class="templateRow">
    <strong>${escapeHTML(name || "内置 · 模拟订单")}</strong>
    <div class="actions"><button data-load="${index}">应用</button>${name ? `<button data-copy="${index}">复制</button><button class="danger" data-delete="${index}">删除</button>` : ""}</div></div>`).join("");
}
async function applyTemplate(config,name,initial = false) {
  if (!config || !Array.isArray(config.fields) || !Array.isArray(config.rules) ||
      !config.fields.every(f => f && typeof f.name === "string" && typeof f.selector === "string") ||
      !config.rules.every(r => r && typeof r.column === "string") || typeof config.url !== "string")
    throw new Error("模板格式无效，请使用 AutoEntry 导出的 JSON。");
  preferred = clone(config);
  templateName = name;
  $("name").value = name || "";
  for (const id of settings) $(id).value = config[id] ?? "";
  renderFields(config.fields);
  renderTemplates();
  sourceHelp();
  await useBook(book,!initial,true);
}
async function loadTemplate(name,copy=false) {
  const data = name ? await api("template",{action:"load",name}) : {config:demo};
  await applyTemplate(data.config,name);
  if (copy) {
    $("name").value = name + " 副本";
    $("name").focus();
    notice("已载入配置，请为副本命名并保存。");
  } else {
    navigate("collect");
    if (book.sheet !== preferred.sheet || book.header !== preferred.header)
      notice("已应用网站设置，请在 Excel 映射中选择与模板匹配的工作簿。",true);
  }
}
$("preset").onchange = () => act(async () => loadTemplate($("preset").value));
$("templateList").onclick = event => {
  const button = event.target.closest("button");
  if (!button) return;
  const names = ["",...templateNames];
  act(async () => {
    if (button.dataset.delete) {
      const name = names[button.dataset.delete];
      if (!window.lyloLocale.confirm(`删除模板「${name}」？`)) return;
      templateNames = (await api("template",{action:"delete",name})).templates;
      if (templateName === name) templateName = null;
      renderTemplates();
    } else await loadTemplate(names[button.dataset.load ?? button.dataset.copy],!!button.dataset.copy);
  });
};
$("save").onclick = () => act(async () => {
  checkBook();
  const name = $("name").value.trim();
  if (templateNames.includes(name) && !window.lyloLocale.confirm(`覆盖已有模板「${name}」？`)) return;
  const config = configuration();
  templateNames = (await api("template",{action:"save",name,config})).templates;
  preferred = config;
  templateName = name;
  renderTemplates();
  notice("模板已保存在本机。");
});
$("export").onclick = () => act(async () => {
  checkBook();
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([JSON.stringify(configuration(),null,2)],{type:"application/json"}));
  link.download = ($("name").value.trim() || "autoentry") + ".json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href),1000);
});
$("import").onchange = event => {
  const file = event.target.files[0];
  if (!file) return;
  event.target.value = "";
  act(async () => {
    let config;
    try { config = JSON.parse(await file.text()); }
    catch { throw new Error("无法解析 JSON 模板。"); }
    await applyTemplate(config,null);
    $("name").value = file.name.replace(/\.json$/i,"");
    notice("配置已载入。请检查并保存模板，选择匹配的工作簿。");
  });
};

function count(state) { return rows.filter(r => r.status === state).length; }
function refreshActions() {
  const state = status.state;
  const running = ["running","paused","opening"].includes(state);
  $("openBrowser").disabled = running;
  $("start").disabled = running || state === "idle";
  $("start").lastChild.textContent = ["error","stopped"].includes(state) ? "重新采集" : "开始采集";
  $("pause").disabled = state !== "running";
  $("resume").disabled = state !== "paused";
  $("stop").disabled = !["running","paused"].includes(state);
  $("preview").disabled = state !== "done" || !book?.columns.length;
  $("mapHint").textContent = state === "done" ? "" : "请先在网站采集中完成采集，再生成预览。";
  $("validate").disabled = !rows.length || !!written;
  $("write").disabled = !token || dirty || !count("ready") || !!written;
  $("total").textContent = status.count;
  $("written").textContent = written;
  for (const label of ["ready","duplicate","invalid"])
    $(label).textContent = rows.length && !dirty ? count(label) : "—";
}
function renderLogs() {
  const query = $("logSearch").value.toLowerCase();
  const show = (id,entries) => {
    $(id).innerHTML = entries.length ? entries.map(s => `<div>${escapeHTML(s)}</div>`).join("") : "暂无记录";
  };
  show("history",status.logs.filter(s => window.lyloLocale.translate(s).toLowerCase().includes(query)));
  show("recent",status.logs.slice(0,3));
}
$("logSearch").oninput = renderLogs;
function matches(values,query) {
  return Object.values(values).some(v => String(v).toLowerCase().includes(query));
}
function renderRaw() {
  $("rawPanel").hidden = !status.rows.length;
  $("raw").replaceChildren();
  if (!status.rows.length) return;
  const query = $("rawSearch").value.toLowerCase();
  const cols = Object.keys(status.rows[0]);
  $("raw").innerHTML = `<table><thead><tr>${cols.map(c=>`<th>${escapeHTML(c)}</th>`).join("")}</tr></thead>
    <tbody>${status.rows.filter(r=>matches(r,query)).map(r=>`<tr>${cols.map(c=>`<td>${escapeHTML(r[c])}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}
$("rawSearch").oninput = renderRaw;
let requestId = 0;
async function poll() {
  const id = ++requestId;
  const query = status.state === "done" ? "?since=" + encodeURIComponent(status.job) : "";
  const next = await api("status" + query);
  if (id !== requestId) return;
  if (!next.rows) next.rows = next.job === status.job ? status.rows : [];
  const changed = status.job !== next.job || status.state !== next.state;
  const logsChanged = status.logs[0] !== next.logs[0];
  if (status.job !== next.job) clearReview();
  status = next;
  $("state").textContent = states[next.state];
  $("state").className = "badge " + ({done:"good",connected:"good",error:"bad",paused:"warn"}[next.state] || "");
  $("duration").textContent = `${next.count} 条 · ${next.seconds} 秒`;
  $("progress").textContent = next.message;
  $("nextMap").hidden = next.state !== "done";
  if (changed) renderRaw();
  if (logsChanged) renderLogs();
  refreshActions();
}
async function monitor() {
  try { await poll(); }
  catch { $("progress").textContent = "本地服务连接中断，正在重连。"; }
  setTimeout(monitor, ["running","opening","paused"].includes(status.state) ? 550 : 1800);
}
for (const [id,path] of [["openBrowser","open"],["start","start"]]) {
  $(id).onclick = () => act(async () => {
    if (rows.length && !written && !window.lyloLocale.confirm("新任务将清除当前预览和手动修改，继续吗？")) return;
    await api(path,{config:configuration()});
    await poll();
  });
}
for (const action of ["pause","resume","stop"]) {
  $(action).onclick = () => act(async () => {
    await api("control",{action});
    await poll();
  });
}

function clearReview() {
  rows = [];
  token = "";
  dirty = false;
  manuallyEdited = false;
  written = 0;
  $("reviewBody").hidden = $("result").hidden = true;
  $("reviewTable").tBodies[0].replaceChildren();
  $("reviewHint").textContent = "请先在 Excel 映射中生成预览。";
  refreshActions();
}
for (const panel of ["map","collect"]) {
  $(panel).addEventListener("input",event => {
    if (event.target.id !== "rawSearch" && rows.length) clearReview();
  });
}
function reviewHint() {
  $("validationHint").textContent = dirty ? "已编辑。表内状态仍为上次校验结果，请重新校验全部订单。" :
    `共 ${rows.length} 条 · ${written ? "已写入" : "可写入"} ${count("ready")} · 重复 ${count("duplicate")} · 异常 ${count("invalid")} · 手动跳过 ${count("skip")}。筛选只改变显示范围。`;
}
function renderReview() {
  if (!rows.length) return;
  const table = $("reviewTable");
  const columns = Object.keys(rows[0].values);
  const query = $("search").value.toLowerCase();
  const filter = $("filter").value;
  const indexes = rows.map((_,i)=>i).filter(i => (!filter || rows[i].status === filter) && matches(rows[i].values,query));
  if (sort.column) indexes.sort((a,b) => sort.direction * rows[a].values[sort.column].localeCompare(
    rows[b].values[sort.column],"zh-CN",{numeric:true}));
  table.tHead.innerHTML = `<tr><th>跳过</th><th>状态与原因</th>${columns.map((c,i) =>
    `<th><button data-sort="${i}">${escapeHTML(c)} ${sort.column === c ? (sort.direction > 0 ? "↑" : "↓") : "↕"}</button></th>`).join("")}</tr>`;
  table.tBodies[0].innerHTML = indexes.map(i => {
    const r = rows[i];
    return `<tr data-index="${i}" class="${r.status}">
      <td><input type="checkbox" aria-label="跳过第 ${i+1} 条" ${r.skip ? "checked" : ""} ${written ? "disabled" : ""}></td>
      <td class="issueCell"><strong>${written && r.status === "ready" ? "已写入" : labels[r.status]}</strong>
      ${r.skip ? "" : r.issues.map(issue=>`<div>${escapeHTML(issue)}</div>`).join("")}</td>
      ${columns.map(c => `<td><input data-column="${escapeHTML(c)}" aria-label="第 ${i+1} 条 ${escapeHTML(c)}" value="${escapeHTML(r.values[c])}" ${written ? "readonly" : ""}></td>`).join("")}</tr>`;
  }).join("");
  $("visible").textContent = `显示 ${indexes.length} / ${rows.length} 条`;
  reviewHint();
}
$("filter").onchange = renderReview;
$("search").oninput = renderReview;
$("reviewTable").onclick = event => {
  const button = event.target.closest("[data-sort]");
  if (!button) return;
  const column = Object.keys(rows[0].values)[button.dataset.sort];
  sort = {column,direction:sort.column === column ? -sort.direction : 1};
  renderReview();
};
$("reviewTable").oninput = event => {
  const el = event.target;
  const row = rows[Number(el.closest("tr").dataset.index)];
  if (el.type === "checkbox") row.skip = el.checked;
  else row.values[el.dataset.column] = el.value;
  dirty = true;
  manuallyEdited = true;
  token = "";
  reviewHint();
  refreshActions();
};
async function preview(edited) {
  checkBook();
  const payload = {id:book.id,job:status.job,config:configuration()};
  if (edited) payload.rows = rows.map(({values,skip})=>({values,skip}));
  token = "";
  const result = await api("preview",payload);
  if (payload.job !== status.job) throw new Error("任务已切换，请重新预览。");
  rows = result.rows;
  token = result.token;
  dirty = false;
  written = 0;
  $("result").hidden = true;
  $("reviewBody").hidden = !rows.length;
  $("reviewHint").textContent = `${$("filename").textContent} · ${book.sheet} · 可直接修改单元格或勾选跳过，修改后请重新校验。重复、异常和手动跳过的记录将排除。`;
  if (!edited) {
    manuallyEdited = false;
    sort = {column:"",direction:1};
    $("search").value = $("filter").value = "";
  }
  renderReview();
  navigate("review");
}
$("preview").onclick = () => act(async () => {
  if (manuallyEdited && !written && !window.lyloLocale.confirm("重新从网页数据生成预览会清除手动修改，继续吗？")) return;
  await preview(false);
});
$("validate").onclick = () => act(async () => preview(true));
$("write").onclick = () => act(async () => {
  const ready = count("ready");
  if (!token || dirty || written || !ready) throw new Error("请重新校验。");
  const target = await prepareLocalWrite();
  const filename = $("filename").textContent;
  const location = target ? "原文件" : "副本";
  if (!window.lyloLocale.confirm(`备份「${filename}」，在${location}的「${book.sheet}」追加 ${ready} 条订单？\n跳过 ${rows.length-ready} 条（重复 ${count("duplicate")}、异常 ${count("invalid")}、手动跳过 ${count("skip")}）。`)) return;
  const currentToken = token;
  token = "";
  const result = await api("write",{token:currentToken});
  const warning = await writeBack(result,target);
  written = result.written;
  showBook(result.book);
  $("resultTitle").textContent = linkedBook
    ? `已向「${filename}」追加 ${written} 条订单`
    : `已向副本追加 ${written} 条订单`;
  $("output").href = result.output;
  $("backup").href = result.backup;
  $("folder").textContent = "本地保存位置：" + result.folder;
  const minutes = Number($("minutes").value);
  const saved = minutes > 0 ? ` · 预计节省 ${Math.max(0,written*minutes-status.seconds/60).toFixed(1)} 分钟（人工基准减采集耗时，未计核对时间）` : "";
  $("report").textContent = `写入比例 ${(written/rows.length*100).toFixed(1)}% · 采集用时 ${status.seconds} 秒${saved}。`;
  $("reviewHint").textContent = "下表为本次写入记录。继续录入时，请在 Excel 映射中重新生成预览。";
  $("result").hidden = false;
  renderReview();
  window.scrollTo(0,0);
  if (warning) notice(warning,true);
});
async function init() {
  navigate(Object.hasOwn(pages,location.hash.slice(1)) ? location.hash.slice(1) : "collect");
  refreshActions();
  const initial = await api("init");
  demo = initial.config;
  templateNames = initial.templates;
  status.logs = initial.logs;
  showBook(initial.book);
  await applyTemplate(initial.active || demo,initial.active ? null : "",true);
  renderLogs();
  monitor();
}
init().catch(err => notice(err.message,true));
