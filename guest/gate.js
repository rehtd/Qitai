'use strict';
(() => {
  // A new invite to this origin may change only the fragment.
  window.addEventListener('hashchange', () => {
    if (location.hash) location.reload();
  });
  function credential(hash) {
    // Some chat clients append sharing parameters after the fragment.
    // Only accept the original 43-character key, never a query parameter.
    const match = /^#([A-Za-z0-9_-]{43})(?:[?&][A-Za-z0-9_.-]+=[^#\s]*)?$/.exec(hash);
    return match ? match[1] : '';
  }
  let token = credential(location.hash);
  try {
    history.replaceState(null, '', location.pathname);
  } catch {
    // A restricted WebView may disable the History API.
    if (location.hash) location.replace('#');
  }
  const form = document.querySelector('#gate');
  const field = form.elements.password;
  const download = document.querySelector('#download');
  const title = document.querySelector('#name');
  const context = document.querySelector('#context');
  const error = document.querySelector('#error');
  const retry = document.querySelector('#retry');
  const recover = document.querySelector('#recover');
  const original = document.querySelector('#original');

  function fail(message) {
    error.hidden = false;
    error.textContent = message;
  }
  function connectionError() {
    const e = new Error('暂时连不上分享端，请确认网络和分享电脑都在线。');
    e.transient = true;
    return e;
  }
  async function request(path, password) {
    // Older embedded browsers may have fetch but no AbortController.
    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    let timer;
    const deadline = new Promise((_, reject) => {
      timer = setTimeout(() => {
        if (controller) controller.abort();
        reject(connectionError());
      }, path === 'info' ? 8000 : 15000);
    });
    async function send() {
      const response = await fetch('/_qitai/'+path, {
        method: 'POST', redirect: 'error', signal: controller ? controller.signal : undefined,
        headers: {'Content-Type':'application/json','X-Qitai-Guest':'1'},
        body: JSON.stringify({token, password})
      });
      if (response.status >= 500 || response.status === 408) throw connectionError();
      const info = await response.json().catch(() => null);
      if (!response.ok) throw new Error((info && info.error) || '链接已失效，请联系分享者。');
      if (!info || (path === 'info' ? typeof info.name !== 'string' : info.ok !== true)) {
        throw connectionError();
      }
      return info;
    }
    try {
      return await Promise.race([send(), deadline]);
    } catch (e) {
      if (e instanceof TypeError || e.name === 'AbortError') throw connectionError();
      throw e;
    } finally {
      clearTimeout(timer);
    }
  }

  function incomplete() {
    title.textContent = '邀请链接不完整';
    context.hidden = true;
    fail('请重新扫码或点开聊天中的原链接。也可以让分享者在栖台点「复制链接」，把完整链接（含 # 后的内容）粘贴到下方。');
    recover.hidden = false;
  }
  async function inspect() {
    error.hidden = retry.hidden = recover.hidden = true;
    title.textContent = '正在检查邀请…';
    context.hidden = false;
    context.textContent = '查看邀请不会占用访客名额。';
    try {
      // Only metadata is safe to retry. Entering needs an explicit click every time.
      let meta;
      try {
        meta = await request('info');
      } catch (e) {
        if (!e.transient) throw e;
        context.textContent = '连接暂时中断，正在重试…';
        await new Promise(resolve => setTimeout(resolve, 800));
        meta = await request('info');
      }
      title.textContent = meta.name;
      context.textContent = meta.expires
        ? '有效至 '+new Date(meta.expires*1000).toLocaleString('zh-CN')
        : '长期有效，分享者可随时撤销';
      if (meta.kind === 'service') {
        context.textContent += '。这是在线服务，提交内容会发送给分享者的电脑。';
        if (meta.singleUse) context.textContent += '仅限一个浏览器。请在准备使用的浏览器中点「打开项目」，首次进入后占用名额。';
      }
      field.parentElement.hidden = !meta.protected;
      field.required = meta.protected;
      download.hidden = !meta.download;
      form.hidden = false;
    } catch (e) {
      title.textContent = '无法打开邀请';
      context.hidden = true;
      fail(e.message);
      retry.hidden = !e.transient;
    }
  }
  retry.addEventListener('click', inspect);
  recover.addEventListener('submit', event => {
    event.preventDefault();
    const raw = original.value.trim();
    original.value = '';
    try {
      const link = new URL(raw);
      if (link.origin === location.origin && link.pathname === '/_qitai/' &&
          !link.username && !link.password && /^https?:$/.test(link.protocol)) {
        token = credential(link.hash);
        if (token) return inspect();
      }
    } catch { /* Show the same message without echoing the pasted text. */ }
    fail('请使用同一分享地址的完整原链接。其他邀请请从聊天中直接点开。');
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const zip = event.submitter === download;
    const buttons = form.querySelectorAll('button');
    error.hidden = true;
    buttons.forEach(button => button.disabled = true);
    try {
      const entered = await request('enter', field.value);
      const target = new URL(entered.path || '/', location.origin);
      if (target.origin !== location.origin) throw new Error('项目入口无效，请联系分享者。');
      location.replace(zip ? '/_qitai/download' : target.href);
    } catch (e) {
      fail(e.message);
      if (field.required) field.select();
    } finally {
      buttons.forEach(button => button.disabled = false);
    }
  });
  if (token) inspect();
  else incomplete();
})();
