'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const kinds = {
    problem: ['问题描述', '例如，配对码输入后一直显示正在连接。'],
    suggestion: ['你的建议', '你希望在哪一步增加或改善什么功能？'],
    experience: ['使用感受', '例如，顺利在手机上打开了电脑里的项目。'],
    rating: ['补充说明（选填）', '哪些地方好用，哪些地方还能改进？']
  };
  const statuses = {new:'已收到', doing:'处理中', fixed:'已修复', closed:'已关闭'};
  const receiptFormat = /^[A-Za-z0-9_-]{43}$/;
  const versionFormat = /^\d{1,3}\.\d{1,3}\.\d{1,3}$/;
  const report = $('report');
  let diagnostic, verified = '', busy = false;
  function tell(id, message, error = false) {
    $(id).toggleAttribute('data-error', error);
    $(id).textContent = message;
  }
  // Only the fixed fields below can cross from a client. Never submit a fragment,
  // an arbitrary URL parameter, the referrer or the browser's user-agent string.
  function context() {
    const hash = location.hash;
    if (hash || location.search) history.replaceState(null, '', location.pathname);
    if (hash.length > 768 || !hash.startsWith('#context=')) return;
    let v;
    try { v = JSON.parse(decodeURIComponent(hash.slice(9))); } catch { return; }
    const d = v?.diagnostic;
    if (!['bundle','source','mobile','web'].includes(d?.edition) ||
        !['on','off','unknown'].includes(d.access) ||
        typeof d.paired !== 'boolean' || typeof d.hasProjects !== 'boolean') return;
    diagnostic = {edition:d.edition, access:d.access, paired:d.paired, hasProjects:d.hasProjects};
    if (['windows','android','browser','other'].includes(v.platform)) $('platform').value = v.platform;
    if (typeof v.version === 'string' && versionFormat.test(v.version)) {
      $('version').value = v.version;
      $('technical').open = true;
    }
    const edition = {bundle:'电脑安装包',source:'电脑源码版',mobile:'手机 App',web:'网页端'};
    const access = {on:'已开启',off:'未开启',unknown:'未知'};
    $('snapshot').textContent = [edition[d.edition], '手机访问' + access[d.access],
      d.paired ? '已有配对' : '无配对', d.hasProjects ? '已有项目' : '暂无项目'].join(' · ');
    $('include').checked = false;
    $('diagnosis').hidden = false;
  }
  function detach() {
    diagnostic = null;
    $('diagnosis').hidden = true;
    $('snapshot').textContent = '';
    $('include').checked = false;
    $('manual').value = '';
    $('manual').hidden = true;
  }
  function view(query) {
    $('new').hidden = query;
    $('query').hidden = !query;
    $('write').setAttribute('aria-pressed', String(!query));
    $('lookup').setAttribute('aria-pressed', String(query));
    if (query) $('receipt').focus();
  }
  function render() {
    const kind = report.elements.kind.value;
    const stars = kind === 'rating';
    $('stars').hidden = !stars;
    $('stars').disabled = !stars;
    $('stars').querySelector('input').required = stars;
    $('problem').hidden = kind !== 'problem';
    $('prompt').textContent = kinds[kind][0];
    $('message').placeholder = kinds[kind][1];
    $('message').required = !stars;
    const score = Number(report.elements.rating.value);
    $('score').textContent = score ? score + ' 星' : '';
    $('stars').querySelectorAll('span').forEach((s,i) => s.classList.toggle('lit', i < score));
    $('count').textContent = $('message').value.length + '/1200';
  }
  function packet() {
    const k = report.elements.kind.value;
    const text = $('message').value.normalize('NFKC').trim();
    const version = $('version').value.trim(), os = $('os').value.trim();
    if (version && !versionFormat.test(version) || os && !/^\d{1,3}$/.test(os)) {
      $('technical').open = true;
      throw Error('请核对栖台版本和系统主版本，也可以留空。');
    }
    if (!text && k !== 'rating') throw Error('请简单写下这次使用的情况。');
    if (k === 'rating' && !report.elements.rating.value) throw Error('请选择星级。');
    // A local guard for common accidental disclosures, also used before copying.
    if (/(?:https?|qitai|file):|www\.|[\w.+-]+@[\w.-]+|(?:\d{1,3}\.){3}\d{1,3}|[a-z]:[\\/]|(?:^|\s)\/(?:home|users|storage|data|tmp|var)\/|(?:\d[ -]?){8}|[A-Za-z0-9_-]{32,}|(?:token|secret|password|密钥|密码|配对码)\s*[:=：]\s*\S/i.test(text))
      throw Error('内容可能含有地址、凭据或个人信息，请移除后重试。');
    const body = {
      category:k === 'problem' ? $('category').value : k,
      result:k === 'experience' ? 'ok' : k === 'problem' ? $('result').value : 'unknown',
      stage:$('stage').value, platform:$('platform').value, version, os, text,
      rating:k === 'rating' ? Number(report.elements.rating.value) : 0
    };
    if ($('include').checked && diagnostic) body.diagnostic = diagnostic;
    return body;
  }
  async function post(path, body) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch('/v1/' + path, {
        method:'POST', credentials:'omit', cache:'no-store', referrerPolicy:'no-referrer',
        redirect:'error', signal:controller.signal, headers:{'Content-Type':'application/json'},
        body:JSON.stringify(body)
      });
      if (!response.ok) {
        const hints = {
          400:'请检查字段，并移除链接、日志、凭据、个人信息和文件路径。',
          404:'回执无效、已撤回或已过期，请核对回执。',
          413:'内容过长，请精简后重试。',
          429:'操作频繁，请稍后再试。'
        };
        throw Error(hints[response.status] || '服务暂时不可用，请稍后重试。');
      }
      const data = await response.json();
      if (data?.ok !== true) throw Error();
      return data;
    } catch (e) {
      if (e.name === 'Error' && e.message) throw e;
      throw Error('未收到服务确认，请检查网络。');
    } finally { clearTimeout(timer); }
  }
  async function copy(text, field, target) {
    try {
      await navigator.clipboard.writeText(text);
      tell(target, '已复制，请妥善保存。');
    } catch {
      field.hidden = false;
      field.value = text;
      field.focus();
      field.select();
      tell(target, '请长按或手动复制选中的内容。');
    }
  }
  function lock(value) {
    busy = value;
    for (const id of ['fields','search','receipt','write','lookup','erase','cancel']) $(id).disabled = value;
  }
  $('remove').onclick = detach;
  $('write').onclick = () => view(false);
  $('lookup').onclick = () => view(true);
  $('stage').onchange = () => {
    $('category').value = ({launch:'install', pair:'connection'})[$('stage').value] || 'problem';
  };
  report.oninput = () => {
    $('manual').hidden = true;
    $('manual').value = '';
    tell('notice', '');
    render();
  };
  report.onchange = render;
  $('copy').onclick = () => {
    try {
      const p = packet();
      const label = id => $(id).selectedOptions[0].textContent;
      const summary = [p.category === 'rating' ? '评分 ' + p.rating + ' 星' :
        p.category === 'experience' ? '顺利用上了' : p.category === 'suggestion' ? '建议' :
          label('category') + ' · ' + label('result'), label('stage'), label('platform'),
        p.version && '栖台 ' + p.version, p.os && '系统 ' + p.os, p.text,
        p.diagnostic && $('snapshot').textContent].filter(Boolean).join('\n');
      copy(summary, $('manual'), 'notice');
    } catch (e) { tell('notice', e.message, true); }
  };
  report.onsubmit = async event => {
    event.preventDefault();
    if (busy) return;
    let body;
    try { body = packet(); } catch (e) { tell('notice', e.message, true); return; }
    lock(true);
    $('fallback').hidden = true;
    tell('notice', '正在提交…');
    try {
      const data = await post('feedback', body);
      if (typeof data.receipt !== 'string' || !receiptFormat.test(data.receipt)) throw Error('未收到有效回执。');
      report.reset();
      detach();
      report.hidden = true;
      $('saved').hidden = false;
      $('secret').value = data.receipt;
      $('saved').querySelector('h2').focus();
    } catch (e) {
      tell('notice', e.message, true);
      $('fallback').hidden = false;
    } finally { lock(false); }
  };
  $('copy-key').onclick = () => copy($('secret').value, $('secret'), 'copy-status');
  function clearStatus() {
    verified = '';
    $('progress').hidden = true;
    $('confirm').hidden = true;
    $('withdraw').hidden = false;
    $('reply').textContent = '';
    tell('answer', '');
  }
  $('again').onclick = () => {
    clearStatus();
    $('receipt').value = $('secret').value = '';
    $('saved').hidden = true;
    report.hidden = false;
    tell('copy-status','');
    tell('notice','');
    render();
    $('message').focus();
  };
  $('receipt').oninput = clearStatus;
  async function search() {
    if (busy) return;
    clearStatus();
    const receipt = $('receipt').value.trim();
    if (!receiptFormat.test(receipt)) return tell('answer','请粘贴完整的 43 位私人回执。',true);
    lock(true);
    tell('answer','正在查询…');
    try {
      const data = await post('status', {receipt});
      if (!Object.prototype.hasOwnProperty.call(statuses, data.status)) throw Error('暂时无法读取处理状态。');
      verified = receipt;
      $('status').textContent = statuses[data.status];
      $('date').textContent = Number.isFinite(data.created) ? '提交于 ' + new Date(data.created*1000).toLocaleString('zh-CN') : '';
      $('reply').textContent = data.reply || '暂无回复，可稍后凭回执再次查询。';
      $('progress').hidden = false;
      tell('answer','');
    } catch (e) { tell('answer',e.message,true); }
    finally { lock(false); }
  }
  $('check').onsubmit = event => { event.preventDefault(); search(); };
  $('follow').onclick = () => {
    view(true);
    $('receipt').value = $('secret').value;
    search();
  };
  $('withdraw').onclick = () => {
    $('withdraw').hidden = true;
    $('confirm').hidden = false;
    $('cancel').focus();
  };
  $('cancel').onclick = () => {
    $('withdraw').hidden = false;
    $('confirm').hidden = true;
    $('withdraw').focus();
  };
  $('erase').onclick = async () => {
    if (busy || !verified || verified !== $('receipt').value.trim()) return;
    lock(true);
    try {
      await post('delete', {receipt:verified});
      if (verified === $('secret').value) {
        $('secret').value = '';
        $('saved').hidden = true;
        report.hidden = false;
        tell('notice','');
        render();
      }
      $('receipt').value = '';
      clearStatus();
      tell('answer','已撤回，反馈已删除，回执已失效。');
    } catch (e) { tell('answer',e.message,true); }
    finally { lock(false); }
  };
  context();
  render();
})();
