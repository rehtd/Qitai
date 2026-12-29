'use strict';
(async () => {
  // A second invitation for this origin can be pasted into the same tab.
  window.addEventListener('hashchange', () => {
    if (location.hash) location.reload();
  });
  const token = location.hash.slice(1);
  history.replaceState(null, '', location.pathname);
  const form = document.querySelector('#gate');
  const field = form.elements.password;
  const download = document.querySelector('#download');
  const title = document.querySelector('#name');
  const context = document.querySelector('#context');
  const error = document.querySelector('#error');
  function fail(message) {
    error.hidden = false;
    error.textContent = message;
  }
  async function request(path, password) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch('/_qitai/'+path, {
        method: 'POST', redirect: 'error', signal: controller.signal,
        headers: {'Content-Type':'application/json','X-Qitai-Guest':'1'},
        body: JSON.stringify({token, password})
      });
      const info = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(info.error || '链接已失效，请联系分享者。');
      return info;
    } catch (e) {
      if (e instanceof TypeError || e.name === 'AbortError') throw new Error('分享服务暂时不可用，请稍后再试。');
      throw e;
    } finally {
      clearTimeout(timeout);
    }
  }
  try {
    if (!token) throw new Error('请使用分享者发送的完整链接。');
    const meta = await request('info');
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
    return;
  }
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
})();
