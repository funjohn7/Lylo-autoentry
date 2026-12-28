if (location.origin === "http://127.0.0.1:8765" && window.top === window) {
  window.addEventListener("message", async event => {
    const msg = event.data;
    if (event.source !== window || event.origin !== location.origin || msg?.type !== "lylo.request") return;
    try {
      const reply = await chrome.runtime.sendMessage(msg);
      window.postMessage({...reply,type:"lylo.reply",id:msg.id},location.origin);
    } catch {
      window.postMessage({error:"扩展连接中断 / Extension disconnected",type:"lylo.reply",id:msg.id},location.origin);
    }
  });
}
