'use strict';
(() => {
  const el = id => document.getElementById(id);
  const node = (tag, label = '') => {
    const element = document.createElement(tag);
    element.textContent = label;
    return element;
  };
  const path = location.pathname;
  const secret = location.hash.slice(1);
  history.replaceState(null, '', path);
  const validLink = /^[a-zA-Z0-9_-]{43}$/.test(secret);
  const full = validLink ? location.origin + path + '#' + secret : '';
  const date = value => new Date(value * 1000).toLocaleString('zh-CN', {hour12:false});
  const size = n => {
    const unit = Math.max(0, Math.min(3, Math.floor(Math.log(n || 1) / Math.log(1024))));
    return (n / 1024 ** unit).toFixed(unit ? 1 : 0) + ' ' + ['B','KiB','MiB','GiB'][unit];
  };
  el('station').textContent = location.host;
  function notice(message) {
    el('notice').hidden = !message;
    el('notice').textContent = message;
    if (message) el('notice').scrollIntoView({block:'nearest'});
  }
  function error(e) {
    notice(e instanceof TypeError ? '无法连接分享站，请检查网络或确认分享站是否在线。' : e.message);
  }
  async function request(action, body) {
    const options = {cache:'no-store', credentials:'same-origin', redirect:'error'};
    if (body) Object.assign(options, {method:'POST', body:JSON.stringify(body),
      headers:{'X-Qitai-Share':'1','Content-Type':'application/json'}});
    const res = await fetch(path + '/' + action, options);
    if (!res.ok) {
      const reason = {401:'请用完整链接访问。', 403:'没有访问权限。', 410:'链接已到期、被更换或撤销。',
        409:'作者已发布新版，请刷新本页。', 429:'访问次数或今日流量已达上限，请稍后再试。'};
      let data;
      if (res.status === 400) data = await res.json();
      throw new Error(data?.error || reason[res.status] || '暂时无法访问，请稍后重试。');
    }
    return res.json();
  }
  function action(label, handler, primary = false) {
    const control = node('button', label);
    control.type = 'button';
    if (primary) control.className = 'primary';
    control.onclick = async () => {
      control.disabled = true;
      notice('');
      try { await handler(); } catch (e) { if (e.name !== 'AbortError') error(e); }
      finally { control.disabled = false; }
    };
    return control;
  }
  function link(label, target, download = true) {
    const a = node('a', label);
    a.href = path + '/' + target;
    if (download) a.download = '';
    else { a.target = '_blank'; a.rel = 'noopener noreferrer'; }
    return a;
  }
  const viewer = el('viewer');
  el('close').onclick = () => viewer.close();
  viewer.onclose = () => el('media').replaceChildren();
  const types = {
    img:'png jpg jpeg webp gif bmp apng avif ico', audio:'mp3 wav ogg oga m4a aac opus flac',
    video:'mp4 webm m4v mov ogv', pre:'md txt csv tsv json yaml yml toml', pdf:'pdf'
  };
  function preview(row, target) {
    const ext = row.path.split('.').pop().toLowerCase();
    const type = Object.keys(types).find(t => types[t].split(' ').includes(ext));
    if (!type) return;
    if (type === 'pdf') return link('查看 PDF', target, false);
    return action('预览', async () => {
      const src = path + '/' + target;
      const media = node(type);
      el('preview-name').textContent = row.path;
      if (type === 'pre') {
        const limit = 256 * 1024;
        const res = await fetch(src, {redirect:'error', headers:row.size > limit ? {Range:'bytes=0-262143'} : {}});
        if (!res.ok || Number(res.headers.get('Content-Length')) > limit) throw new Error('无法预览，请刷新或检查链接权限。');
        media.textContent = (await res.text()) + (row.size > limit ? '\n\n仅展示前 256 KiB。' : '');
      } else {
        media.controls = true;
        media.preload = 'metadata';
        media.alt = row.path;
        media.onerror = () => media.replaceWith(node('p', '无法载入此格式，请检查链接权限或更换浏览器。'));
        media.src = src;
      }
      el('media').replaceChildren(media);
      viewer.showModal();
    });
  }
  function renderFiles(info, hash, policy) {
    let rows, offset = 0;
    function next() {
      const group = document.createDocumentFragment();
      for (const [index, row] of rows.slice(offset, offset + 80)) {
        const li = node('li'), text = node('div', row.path);
        text.append(node('small', size(row.size)));
        li.append(text);
        const view = info.kind === 'files' && preview(row, `preview/${hash}/${index}`);
        if (view) li.append(view);
        if (policy.download) li.append(link('下载', `file/${hash}/${index}`));
        else if (!view) li.append(node('small', info.kind === 'web' ? '体验资源' : '仅列出'));
        group.append(li);
      }
      offset += 80;
      el('list').append(group);
      el('more').hidden = rows.length <= offset;
    }
    const search = el('search');
    search.hidden = info.files.length < 7;
    search.oninput = () => {
      const q = search.value.trim().toLowerCase();
      rows = Array.from(info.files.entries()).filter(([, f]) => f.path.toLowerCase().includes(q));
      offset = 0;
      el('count').textContent = `${rows.length} / ${info.files.length} 项`;
      el('list').replaceChildren();
      if (!rows.length) el('list').append(node('li', '没有找到匹配的文件'));
      next();
    };
    el('more').onclick = next;
    search.oninput();
  }
  function receive(policy) {
    el('rights').textContent = ['可收藏链接', policy.download && '可保存独立副本',
      policy.follow && '可订阅更新提醒'].filter(Boolean).join(' · ');
    if (!full) return;
    el('receivers').append(action('复制完整链接', async () => {
      try {
        await navigator.clipboard.writeText(full);
        notice('链接已复制，请妥善保管。');
      } catch {
        const input = el('transfer');
        input.value = full;
        input.hidden = false;
        input.select();
      }
    }));
    if (navigator.share) el('receivers').append(action('发送到应用', () => navigator.share({text:full})));
  }
  function view({hash, policy, package:pack}) {
    const raw = Uint8Array.from(atob(pack.payload), c => c.charCodeAt(0));
    const info = JSON.parse(new TextDecoder('utf-8', {fatal:true}).decode(raw));
    if (!/^[0-9a-f]{64}$/.test(hash) || '/s/' + info.work !== path) throw new Error('分享内容不匹配。');
    el('access').hidden = true;
    el('password').value = '';
    el('delivery').hidden = false;
    el('kind').textContent = `${info.kind === 'web' ? '静态网页' : '文件分享'} · v${info.revision}`;
    document.title = info.title + ' · 栖台分享';
    el('title').textContent = info.title;
    el('author').textContent = `${info.author} · ${date(info.created)} 发布`;
    el('description').textContent = info.description;
    const files = info.files, total = files.reduce((n, r) => n + r.size, 0);
    const add = (k,v) => el('detail').append(node('dt',k),node('dd',v));
    add('内容', `${files.length} 个文件 · ${size(total)}`);
    add('有效期', policy.expires ? date(policy.expires) + ' 到期' : '长期有效，分享者可撤销');
    add('版本', policy.follow ? '跟随作者发布的新版' : '固定版本');
    if (info.note) add('更新说明', info.note);
    add('使用许可', info.license || '未注明，如需再分发请联系作者。');
    const actions = el('actions');
    if (info.kind === 'web') {
      actions.append(action('在线体验', async () => {
        const launch = await request('launch/' + hash, {});
        const target = new URL(launch.url);
        if (!/^https?:$/.test(target.protocol) || target.origin === location.origin ||
          target.pathname !== '/__launch') throw new Error('无法确认体验地址。');
        location.assign(target.href);
      }, true));
    }
    if (policy.download) {
      const batch = link('打包下载 ZIP', 'archive/' + hash);
      if (info.kind === 'files') batch.className = 'primary';
      actions.append(batch);
    }
    el('limit').textContent = (info.kind === 'web' ? '体验页仅使用发布的资源，外部网络功能可能不可用。' : '') +
      (policy.download ? '保存的副本不会随链接失效而删除。' : '分享者未开放下载。');
    receive(policy);
    renderFiles(info, hash, policy);
    el('report').hidden = false;
    el('report').onclick = async () => {
      if (!confirm('将此分享标记给站点管理员复核？不会附带你的个人资料。')) return;
      try {
        await request('report/' + hash, {});
        el('report').textContent = '已提交复核';
        el('report').disabled = true;
      } catch (e) { error(e); }
    };
  }
  el('login').onsubmit = async event => {
    event.preventDefault();
    const button = event.target.querySelector('button');
    button.disabled = true;
    notice('');
    try {
      await request('enter', {secret, password:el('password').value});
      view(await request('info'));
    } catch (e) { error(e); }
    finally { button.disabled = false; }
  };
  function gate() {
    el('access').hidden = false;
    el('login').hidden = !validLink;
    el('help').hidden = validLink;
  }
  if (/^\/s\/[0-9a-f]{24}$/.test(path)) {
    request('info').then(view).catch(e => {
      gate();
      if (!validLink) error(e);
    });
  } else gate();
})();
