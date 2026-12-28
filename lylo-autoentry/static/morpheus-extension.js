const passengerExtension = (() => {
  let chatTab;
  function rpc(action,arg={}) {
    arg={...arg,tabId:action==="account"?null:chatTab};
    return new Promise((resolve,reject)=>{
      const id=crypto.randomUUID();
      const finish=()=>{clearTimeout(timer);window.removeEventListener("message",listen);};
      const listen=e=>{
        if(e.origin!==location.origin||e.source!==window||e.data?.type!=="lylo.reply"||e.data.id!==id) return;
        finish();if(e.data.error) reject(Error(e.data.error));else resolve(e.data.result);
      };
      const timer=setTimeout(()=>{finish();reject(Error("扩展未响应，请检查安装和标签页 / Check extension and tabs"));},60000);
      window.addEventListener("message",listen);
      window.postMessage({type:"lylo.request",id,action,arg},location.origin);
    });
  }
  async function send(rows){
    chatTab = await rpc("account");
    for (const row of rows) {
      const claim = await api("morpheus/api/claim",row);
      let state;
      try { state = await rpc("chat",{...row,message:claim.message}); }
      catch { state = "unknown"; }
      await api("morpheus/extension/result",{...row,state});
    }
  }
  return {send};
})();
