(() => {
  let snapshot, mode = "row", selected = -1;
  const table = () => snapshot.tables[Number($("tables").value)];
  function targets() {
    $("quickBook").textContent = "当前工作簿 · " + $("filename").textContent +
      (linkedBook ? "（直接写入，自动备份）" : "（生成副本）");
    const previous = $("target").value;
    $("target").innerHTML = option("", "新增工作表，保留表头", !previous) + choices(book.sheets, previous);
    $("columnLabel").hidden = !$("target").value;
  }
  function render() {
    const {values,merged} = table();
    const header = $("hasHeader").checked;
    const bad = merged || values.some(r => r.length !== values[0].length);
    $("rowMode").classList.toggle("primary",mode === "row");
    $("colMode").classList.toggle("primary",mode === "column");
    $("grid").innerHTML = "<table><tbody>" + values.map((row,i) => "<tr>" + row.map((value,j) => {
      const active = selected === (mode === "row" ? i : j);
      const tag = header && !i ? "th" : "td";
      return '<'+tag+' class="'+(active ? 'picked' : '')+'"><button data-i="'+i+'" data-j="'+j+'">'+escapeHTML(value || "　")+'</button></'+tag+'>';
    }).join("") + "</tr>").join("") + "</tbody></table>";
    $("transfer").disabled = bad || selected < 0;
    $("selection").textContent = bad ? "合并单元格或不规则表格，请使用字段映射。" :
      selected < 0 ? "请选择需要录入的内容。" : mode === "row" ?
      "已选第 " + (selected+1) + " 行 · " + values[0].length + " 列" :
      "已选第 " + (selected+1) + " 列 · " + (values.length-Number(header)) + " 条数据";
  }
  function reset() { selected = -1; render(); }
  $("scan").onclick = () => act(async () => {
    snapshot = await api("tables",{});
    showBook(snapshot.book);
    $("tables").innerHTML = snapshot.tables.map((t,i) => option(i,"表格 "+(i+1)+" · "+t.values.length+" 行 × "+t.values[0].length+" 列",i===0)).join("");
    $("quick").hidden = false;
    $("quickResult").hidden = true;
    targets();
    $("tables").onchange();
    $("quick").scrollIntoView({block:"start"});
  });
  $("tables").onchange = () => { $("hasHeader").checked = table().header; reset(); };
  $("rowMode").onclick = () => { mode = "row"; reset(); };
  $("colMode").onclick = () => { mode = "column"; reset(); };
  $("hasHeader").onchange = reset;
  $("target").onchange = () => { $("columnLabel").hidden = !$("target").value; };
  $("grid").onclick = event => {
    const cell = event.target.closest("button");
    if (!cell) return;
    selected = Number(mode === "row" ? cell.dataset.i : cell.dataset.j);
    if (mode === "row" && $("hasHeader").checked && selected === 0) selected = -1;
    render();
  };
  $("transfer").onclick = () => act(async () => {
    if (snapshot.book.id !== book.id) throw new Error("工作簿已切换，请重新识别表格。");
    const target = await prepareLocalWrite();
    const result = await api("quick",{capture:snapshot.capture,job:snapshot.job,id:book.id,
      table:Number($("tables").value),mode,index:selected,header:$("hasHeader").checked,
      target:$("target").value,column:$("destCol").value});
    const warning = await writeBack(result,target);
    snapshot.book = result.book;
    showBook(result.book, true);
    targets();
    clearReview();
    reset();
    $("area").textContent = (linkedBook ? "原文件已写入 " : "副本已写入 ") + result.area;
    $("quickDownload").href = result.output;
    $("quickBackup").href = result.backup;
    $("quickFolder").textContent = result.folder;
    $("quickResult").hidden = false;
    $("quickResult").scrollIntoView({block:"nearest"});
    if (warning) notice(warning,true);
  });
})();
