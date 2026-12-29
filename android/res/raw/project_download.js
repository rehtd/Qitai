// A one-document channel. It can offer a file, never request an Android path or credential.
(() => {
  if (window.top !== window) return;
  const MAX = 32 * 1024 * 1024, CHUNK = 48 * 1024;
  const origin = location.origin;
  let port, job;
  const send = (op, fields = {}) => port.postMessage(JSON.stringify({op, ...fields}));
  const fail = reason => { job = null; send("error", {reason}); };
  const same = u => u.origin === origin && !u.username && !u.password &&
      (u.protocol === "blob:" || u.protocol === location.protocol);
  const status = key => { if (!job || job !== key) throw Error(); };

  async function prepare(key) {
    try {
      const data = key.blob || await key.response;
      status(key);
      if (!data || !data.size || data.size > MAX) return fail("size");
      key.blob = data;
      send("ready", {type: data.type, size: data.size});
    } catch (_) { if (job === key) fail("read"); }
  }
  async function read(key) {
    try {
      const result = await fetch(key.url, {credentials:"same-origin", redirect:"error",
                                          cache:"no-store", mode:"same-origin"});
      status(key);
      if (!result.ok || result.redirected || !same(new URL(result.url))) throw Error();
      const length = Number(result.headers.get("content-length"));
      if (length > MAX) { result.body?.cancel(); return fail("size"); }
      const reader = result.body.getReader(), chunks = [];
      let total = 0;
      for (;;) {
        const {done, value} = await reader.read();
        if (done) break;
        total += value.byteLength;
        if (total > MAX || job !== key) {
          reader.cancel();
          if (job === key) fail("size");
          return;
        }
        chunks.push(value);
      }
      status(key);
      key.blob = new Blob(chunks, {type: result.headers.get("content-type") || ""});
      await prepare(key);
    } catch (_) { if (job === key) fail("read"); }
  }
  function offer(url, name, type) {
    if (!port) return false;
    if (job) return true;
    try {
      const u = new URL(url, location.href);
      if (!same(u)) { fail("origin"); return true; }
      const blob = u.protocol === "blob:";
      if (!name) name = blob ? "" : decodeURIComponent(u.pathname.split("/").pop());
      job = {url: u.href, pos: 0};
      // Claim blob immediately before the application can revoke its object URL.
      if (blob) job.response = fetch(u.href).then(r => r.blob()).catch(() => null);
      send("offer", {name, type: type || "", blob});
    } catch (_) { fail("read"); }
    return true;
  }
  function receive(event) {
    const message = JSON.parse(event.data);
    if (message.op === "link") { offer(message.url, message.name, message.type); return; }
    if (message.op === "cancel") { job = null; return; }
    const key = job;
    if (!key) return;
    if (message.op === "start") {
      if (key.response) prepare(key);
      else read(key);
      return;
    }
    if (message.op !== "next" || !key.blob) return;
    const part = key.blob.slice(key.pos, key.pos + CHUNK);
    const reader = new FileReader();
    reader.onerror = () => { if (key === job) fail("read"); };
    reader.onload = () => {
      if (key !== job) return;
      key.pos += part.size;
      port.postMessage(":" + reader.result.split(",")[1]);
    };
    reader.readAsDataURL(part);
  }
  function anchor(a) {
    return a instanceof HTMLAnchorElement && a.hasAttribute("download") && a.href &&
           offer(a.href, a.download, a.type);
  }
  function ready(event) {
    if (event.data !== "qitai-project-download" || event.ports.length !== 1) return;
    window.removeEventListener("message", ready);
    port = event.ports[0];
    port.onmessage = receive;
    document.addEventListener("click", e => {
      if (!e.defaultPrevented && anchor(e.target.closest?.("a[download]"))) e.preventDefault();
    });
    // Export libraries also click detached anchors that never bubble to document.
    const click = HTMLAnchorElement.prototype.click;
    HTMLAnchorElement.prototype.click = function() {
      if (!this.isConnected && anchor(this)) return;
      return click.call(this);
    };
  }
  window.addEventListener("message", ready);
})();
