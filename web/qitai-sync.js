/* Include via <script src="/__qitai_sync.js"></script> in a trusted static project. */
(() => {
  'use strict';
  const storage = 'qitai.progress.v1';
  const get = () => JSON.parse(localStorage.getItem(storage) || 'null');
  async function exchange(body) {
    const signal = new AbortController();
    const timer = setTimeout(() => signal.abort(), 8000);
    try {
      const res = await fetch('/__qitai_progress', {
        method:'POST', headers:{'Content-Type':'application/json','X-Qitai-Sync':'1'},
        body:JSON.stringify(body), redirect:'error', cache:'no-store', signal:signal.signal
      });
      if (res.status === 403 || res.status === 401) throw new Error('请开启进度同步并从栖台重新打开项目。');
      if (!res.ok && res.status !== 409) throw new Error('同步失败，请检查记录大小或重新连接电脑。');
      const snapshot = await res.json();
      if (snapshot.version !== 1 || !Number.isSafeInteger(snapshot.revision)) throw new Error('电脑未提供同步接口。');
      return {...snapshot, conflict:res.status === 409};
    } finally {clearTimeout(timer);}
  }
  async function flush() {
    const pending = get();
    if (!pending) return exchange({});
    const snapshot = await exchange(pending);
    if (!snapshot.conflict && localStorage.getItem(storage) === JSON.stringify(pending)) localStorage.removeItem(storage);
    return snapshot;
  }
  function queue(revision, values) {
    if (!Number.isSafeInteger(revision) || revision < 0 || !values || Array.isArray(values) || typeof values !== 'object')
      throw new TypeError('需要有效版本和 JSON 对象。');
    const raw = JSON.stringify({revision, values});
    if (new TextEncoder().encode(raw).length > 65500) throw new Error('同步记录过大。');
    localStorage.setItem(storage, raw);
  }
  // Projects decide when to queue, retry and resolve conflicts. Never inspect unrelated keys.
  window.QitaiProgress = Object.freeze({
    read:()=>exchange({}), pending:get, queue, flush,
    commit:(revision, values)=>{queue(revision, values);return flush();},
    discard:()=>localStorage.removeItem(storage)
  });
})();
