"use strict";
const $ = (query, root = document) => root.querySelector(query);
const $$ = (query, root = document) => [...root.querySelectorAll(query)];
const dialog = $('#dialog');
const shell = $('#shell');
const android = window.QitaiAndroid;
const supportsOffline = android?.offline===true;
const downloads = new Map();
let syncWindowEnd=-1, checkingAfterSync=false;
const validCopyId = id => typeof id==='string' && /^[a-f0-9]{16}$/.test(id);
const icons = {
  clock:"M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2",
  spark:"M10 3Q10 11 2 12Q10 13 10 21Q11 13 18 12Q11 11 10 3ZM19 2v6M16 5h6M19 16v4M17 18h4",
  wallet:"M19 7V3L5 5a2 2 0 0 0-2 2v11q0 2 2 2h15V8H5M21 12h-5a2 2 0 0 0 0 4h5Z",
  fitness:"M2 9v6M5 6v12M19 6v12M22 9v6M5 12h14",
  leaf:"M20 3C14 6 3 3 4 14a6 6 0 0 0 6 6C21 20 20 9 20 3ZM3 21l11-11",
  coffee:"M3 9h14v5a6 6 0 0 1-6 6H9a6 6 0 0 1-6-6ZM17 10h2a3 3 0 0 1 0 6h-2M6 3v2M10 3v2M14 3v2",
  shares:'M9 11 16 7M9 13l7 4 M9 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0 M22 6a3 3 0 1 1-6 0 3 3 0 1 1 6 0 M22 18a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
  inbox:'M3 5h18v14H3z M3 6l9 7 9-7',
  home:'M3 10 12 3l9 7v9a2 2 0 0 1-2 2h-4v-7H9v7H5a2 2 0 0 1-2-2Z',
  grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  list:'M8 5h13M8 12h13M8 19h13M3 5h.4M3 12h.4M3 19h.4',
  pin:'m12 2.7 2.9 5.9 6.5.9-4.7 4.6 1.1 6.5-5.8-3.1-5.8 3.1 1.1-6.5-4.7-4.6 6.5-.9Z',
  recent:'M3 11a9 9 0 1 1 2.5 7.3M3 5v6h6m3-4v5l3.5 2',
  folder:'M3 6q0-2 2-2h5l2 3h7q2 0 2 2v9q0 2-2 2H5q-2 0-2-2ZM3 10h18',
  settings:'M9.3 3.8 10 2h4l.7 1.8 2.6 1.5 2-.3 2 3.5-1.3 1.6v3.8l1.3 1.6-2 3.5-2-.3-2.6 1.5L14 22h-4l-.7-1.8-2.6-1.5-2 .3-2-3.5L4 14v-4L2.7 8.5l2-3.5 2 .3ZM15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0',
  scan:'M3 9V5q0-2 2-2h4m6 0h4q2 0 2 2v4M3 15v4q0 2 2 2h4m6 0h4q2 0 2-2v-4M3 12h18',
  qr:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h2v3h3v4m-5-1v1m7-7v1m0 5v1',
  phone:'M8 2h8q2 0 2 2v16q0 2-2 2H8q-2 0-2-2V4q0-2 2-2Zm3 16h2',
  monitor:'M4 3h16q2 0 2 2v11H2V5q0-2 2-2ZM12 16v5m-5 0h10',
  add:'M5 12h14M12 5v14', more:'M5 12h.01M12 12h.01M19 12h.01',
  search:'M17.5 10.5a7 7 0 1 1-14 0 7 7 0 1 1 14 0zm-1.8 5.2 5 5',
  chev:'m9 6 6 6-6 6', down:'m6 9 6 6 6-6',
  arrow:'M4 12h16m-6-6 6 6-6 6', open:'M6 18 18 6H7m11 0v11',
  back:'M20 12H4m6-6-6 6 6 6', close:'M5 5l14 14M19 5 5 19',
  check:'m4 12 5 5L20 6', trash:'M3 6h18m-15 0 1 15h10l1-15m-9 0V3h6v3m-5 5v5m4-5v5',
  pen:'M4 16 16.5 3.5a2.1 2.1 0 0 1 3 0l1 1a2.1 2.1 0 0 1 0 3L8 20l-5 1Zm10-10 4 4',
  sound:'M3 10v4m4-8v12m5-15v18m5-15v12m4-8v4',
  music:'M9 17V6l11-3v12M9 17c0 4-7 5-7 1s7-5 7-1Zm11-2c0 4-7 5-7 1s7-5 7-1ZM9 10l11-3',
  book:'M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1Zm0 0v14',
  person:'M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4 21a8 7 0 0 1 16 0',
  globe:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM3 12h18M12 3q-8 9 0 18 8-9 0-18',
  code:'m7 6-5 6 5 6m10-12 5 6-5 6M14 3l-4 18',
  chart:'M4 3v17h17M8 15v-4m5 4V5m5 10V8',
  photo:'M3 5q0-2 2-2h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2ZM3 18l6-6 4 4 4-6 4 5M9 8a1 1 0 1 1-2 0 1 1 0 1 1 2 0',
  box:'m12 2 9 5v10l-9 5-9-5V7zm0 20V12l9-5M3 7l9 5m-4.5-7.5 9 5',
  play:'m6 4 14 8-14 8Z',heart:'M12 21C7 16 2 13 2 8a5.4 5.4 0 0 1 10-2 5.4 5.4 0 0 1 10 2c0 5-5 8-10 13Z',
  link:'M10 6l2-2a5.7 5.7 0 0 1 8 8l-3 3q-4 3-7-1m4 4-2 2a5.7 5.7 0 0 1-8-8l3-3q4-3 7 1',
  file:'M5 2h9l5 5v15H5ZM14 2v6h5M9 13h6m-6 4h4',
  discover:'M3 8V5q0-2 2-2h3m8 0h3q2 0 2 2v3M3 16v3q0 2 2 2h3m6-5a4 4 0 1 1 0-8 4 4 0 0 1 0 8Zm3-1 4.5 5',
  stop:'M6 6h12v12H6z',power:'M12 2v10m-6-6a9 9 0 1 0 12 0',
  downloads:'M12 3v12m-5-5 5 5 5-5M4 15v4q0 2 2 2h12q2 0 2-2v-4',
  sync:'M4 11a8 8 0 0 1 13.7-4.7L21 10M21 4v6h-6M20 13a8 8 0 0 1-13.7 4.7L3 14m0 6v-6h6',
  copy:'M9 9h12v12H9zM5 15H3V3h12v2',
  filter:'M3 5h18m-15 7h12m-9 7h6',
  sort:'M7 3v18m-4-4 4 4 4-4m6 4V3m-4 4 4-4 4 4'
};
const icon = (name, size=20, fill=false) => `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="${fill?'currentColor':'none'}" stroke="currentColor" stroke-width="${name==='more'?3.6:1.8}" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[name]||icons.box}"/></svg>`;
const esc = str => String(str??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const btn = (action, glyph, label, cls="", extra="") => `<button type="button" class="${cls}" data-do="${action}" ${extra}>${glyph?icon(glyph):''}${label}</button>`;
const ib = (action,glyph,label,cls='',extra='') => btn(action,glyph,'','icon '+cls,`title="${esc(label)}" aria-label="${esc(label)}" ${extra}`);
const emblem = it => `<span class="emblem ${esc(it.color||'teal')}">${icon(it.icon,23)}</span>`;
const brand = `<button class="brand" data-do="home"><img src="/icon.svg" alt="" width="35" height="35">栖台</button>`;
const labels = {home:"全部项目",pin:"我的收藏",recent:"最近使用"};
if(supportsOffline) labels.downloads='离线项目';
const kinds = {static:"本地文件",service:"本地服务",link:"网站链接"};
const preferences = {
  get(key) {try { return localStorage.getItem('qitai.'+key)||''; } catch {return '';} },
  set(key,value) {try{localStorage.setItem('qitai.'+key,value);}catch{}}
};
let state, page='home', group='', filter='', layout=preferences.get('layout')||'list', sort=preferences.get('sort')||'default';
let toastTimer, inviteTimer, modalSource, loading=false, guestKey=android?.token||preferences.get('device'), seen='', suggestions=[];
const groups = () => [...new Set(state.items.map(i=>i.group))];
const roots = () => state.roots || [];
const byId = id => state.items.find(i=>i.id===id);
const suffix = (it) => it.kind==='static'? (it.scope==='single'? it.format+' 文件':'静态网页') : kinds[it.kind];
const reason = it => it.missing?'入口已移动':it.owned?'运行中':it.managed?'按需启动':suffix(it);
const now = when => {
  const age = Math.floor((Date.now()-when)/60000);
  if(age<1) return "刚刚";
  if(age<60) return age+" 分钟前";
  if(age<1440) return Math.floor(age/60)+" 小时前";
  return new Date(when).toLocaleDateString("zh-CN",{month:"short",day:"numeric"});
};
function notice(message) {
  const el=$('#toast');
  clearTimeout(toastTimer);
  el.textContent=message;
  el.hidden=false;
  if(dialog.open) dialog.append(el); else document.body.append(el);
  toastTimer=setTimeout(()=>{el.hidden=true;},3000);
}
function fail(e) {
  if(e.message==='PAIR'){ dialog.close(); pairScreen(); return; }
  const field=$('#error');
  if(dialog.open && field) {field.textContent=e.message;field.hidden=false;field.scrollIntoView({block:"nearest"});}
  else notice(e.message||'操作失败');
}
async function api(action, data={}, timeout){
  const control=new AbortController();
  const timer=setTimeout(()=>control.abort(),timeout??(action==='pick'?310000:action.startsWith('visitor/')?75000:40000));
  try {
    const res=await fetch('/api/'+action,{method:'POST',signal:control.signal,redirect:'error',keepalive:action==='experience/event',headers:{'Content-Type':'application/json','X-Qitai':'1','X-Device':guestKey},body:JSON.stringify(data)})
      .catch(()=>{throw Object.assign(new Error("无法连接栖台，请确认电脑在线后再试。"),{offline:true});});
    if(res.status===401) throw new Error('PAIR');
    if(android?.routing&&res.status===503)throw Object.assign(new Error('正在重新连接电脑，请稍后重试。'),{offline:true});
    const value=await res.json().catch(()=>null);
    if(!res.ok) throw new Error(value?.error||'请求失败，请刷新重试。');
    if(value===null||typeof value!=='object'){
      throw Object.assign(new Error('电脑响应不完整，请重试。'),{incomplete:true});
    }
    return value;
  } finally {clearTimeout(timer);}
}
async function projectUrl(item){
  // A truncated success response is not a usable URL. Only a static page can
  // safely request another short-lived ticket without starting a service.
  // A downloaded static project should stay usable even while a route is
  // changing. Bound both attempts together and cancel the HTTP request so a
  // late ticket cannot navigate away from the user's offline session.
  const canOpenCopy=android&&supportsOffline&&item.kind==='static'&&downloads.get(item.id)?.updated;
  const deadline=canOpenCopy?performance.now()+4000:0;
  for(let attempt=0;attempt<2;attempt++){
    try{
      const timeout=deadline?Math.max(1,deadline-performance.now()):undefined;
      const {url}=await api('open',{id:item.id},timeout);
      if(typeof url==='string'&&/^https?:\/\//i.test(url)){
        try{if(new URL(url).hostname)return url;}catch{}
      }
      throw Object.assign(new Error('电脑没有返回有效的项目地址，请重试。'),{incomplete:true});
    }catch(error){
      if(attempt||!android||item.kind!=='static'||!error.incomplete||
         (deadline&&performance.now()+300>=deadline))throw error;
      await new Promise(resolve=>setTimeout(resolve,300));
    }
  }
}
function present(title,html,back="",cls="") {
  clearInterval(inviteTimer);
  const toast=$('#toast');
  toast.hidden=true;
  document.body.append(toast);
  dialog.className=cls;
  dialog.innerHTML=`<header>${back?ib(back,'back','返回'):''}<h2 id="title">${esc(title)}</h2>${ib('close','close','关闭')}</header>
    <div class="dialog-body">${html}<p id="error" role="alert" hidden></p></div>`;
  if(!dialog.open) {
    modalSource=document.activeElement;
    dialog.showModal();
    dialog.scrollTop=0;
  } else {dialog.scrollTop=0;$('#dialog header button').focus();}
}
dialog.addEventListener('close',()=>{
  if(!dialog.open) {
    clearInterval(inviteTimer);
    document.body.append($('#toast'));
    dialog.innerHTML='';
    modalSource?.focus?.({preventScroll:true});
  }
});
dialog.addEventListener('click',e=>{
  if(e.target===dialog&&!dialog.dataset.submitting) {
    const r=dialog.getBoundingClientRect();
    if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom) dialog.close();
  }
});
// Received copies never enter the paired computer's editable projects array.
let mobileImports=[];
if(android?.shareImport)window.qitaiCanSuggestImport=()=>!dialog.open&&(state?.disconnected||page==='home'||page==='downloads')&&page!=='inbox'
  &&!document.activeElement?.matches('input,textarea,select,[contenteditable]');
function importedProjects(term=''){
  const list=state?.local&&window.QitaiShares?state.imports:android?.shareImport?mobileImports:[];
  return (Array.isArray(list)?list:[]).filter(r=>validCopyId(r?.id)&&/^[a-f0-9]{16}(?:[a-f0-9]{16})?$/.test(r.copy)
    &&typeof r.title==='string'&&Number.isSafeInteger(r.revision)
    &&(!term||[r.title,r.author,'已导入的项目'].some(s=>String(s).toLowerCase().includes(term))));
}
function importedSection(rows){
  if(!rows.length)return '';
  return `<section class="import-shelf">
    <div class="section-head"><h2>已导入的项目</h2>
      ${btn('import-library','shares','我收到的','quiet')}</div>
    <div class="projects list">${rows.map(r=>{
      const data=`data-ref="${r.id}" data-version="${r.copy}"`;
      return `<article class="project">
        <button class="open" data-do="import-open" ${data} aria-label="离线打开 ${esc(r.title)}">
          <span class="emblem teal">${icon('shares',23)}</span>
          <span class="info"><strong>${esc(r.title)}</strong><span>v${r.revision} · ${r.newer?'有更新':'已保存'} · ${esc(r.author)}</span></span>
          <span class="group">仅本机</span><span class="type">${fileSize(r.size)}</span>
          <span class="arrow">${icon('open',18)}</span>
        </button>
        ${ib('import-detail','more',r.title+' 的分享详情','more',data)}
      </article>`;
    }).join('')}</div></section>`;
}
if(android?.shareImport)window.qitaiImportsChanged=rows=>{
  if(!Array.isArray(rows)||JSON.stringify(mobileImports)===JSON.stringify(rows))return;
  mobileImports=rows;
  if(state&&$('#content')&&(page==='home'||page==='downloads'||state.disconnected&&page!=='inbox')){
    nav();draw();
  }
};
function nav() {
  const imported=importedProjects().length;
  const counts = {home:state.items.length+imported,pin:state.items.filter(i=>i.pin).length,downloads:installed().length+(android?imported:0)};
  const current=state.disconnected&&page!=='inbox'?'downloads':page;
  const pages=state.disconnected?['downloads']:Object.keys(labels);
  if(window.QitaiInbox&&(state.inbox||android?.inbox)){
    if(!pages.includes('inbox'))pages.push('inbox');
    counts.inbox=window.inboxCount||0;
  }

  const tabs = pages.map(k=>`<button data-do="${k}" ${k===current?'aria-current="page"':''}>${icon(k==='home'?'grid':k)}<span>${k==='inbox'?'消息中心':labels[k]}</span>${counts[k]!=null?`<small>${counts[k]}</small>`:''}</button>`).join('');
  $('aside').innerHTML=`${brand}
    <nav aria-label="项目">${tabs}</nav>
    <div class="folders" ${state.disconnected?'hidden':''}><h3>项目分类</h3><nav aria-label="分类">${groups().map((name,i)=>`<button data-do="group" data-i="${i}" ${page==='group'&&group===name?'aria-current="page"':''}>${icon("folder",18)}<span>${esc(name)}</span><small>${state.items.filter(it=>it.group===name).length}</small></button>`).join('')||'<p class="hint">添加项目时可创建分类</p>'}</nav></div>
    <div class="bottom">${state.local&&window.QitaiSmart?btn('smart-scan','scan','扫描与批量添加'):''}${state.local&&window.QitaiDesktop?btn('health','check','系统健康'):''}${state.local&&window.QitaiQuality?btn('quality','chart','测试中心'):''}${state.local&&!window.QitaiSmart?btn('discover','discover','发现本机项目'):''}
    ${btn('settings','settings','设置')}
    <div class="host ${state.disconnected?'offline':''}">${icon(state.local?'monitor':'phone',19)}<div><strong>${state.local?'这台电脑':state.disconnected?'这台手机':'已连接电脑'}</strong><small>${state.local?(state.address?'已开启手机访问':'仅本机访问'):state.disconnected?'离线项目':'项目库已连接'}</small></div><i></i></div></div>`;
  const short={shares:'分享',inbox:'消息',home:'项目',pin:'收藏',recent:'最近',downloads:'离线',settings:'设置'};
  $('.mobile-nav').innerHTML=[...pages.filter(k=>pages.length<=4||k!=='recent'),'settings'].map(k=>`<button data-do="${k}" ${k===current?'aria-current="page"':''}>${icon(k==='home'?'grid':k,21)}${short[k]}${k==='inbox'?`<small class="unread-count" ${counts.inbox?'':'hidden'}>${counts.inbox>99?'99+':counts.inbox}</small>`:''}</button>`).join('');
}
function buildShell() {
  shell.innerHTML=`<aside></aside><main>
    <div class="toolbar">${brand}<label class="search">${icon('search',19)}<input type="search" id="search" placeholder="搜索项目、分类…" aria-label="搜索项目或分类" value="${esc(filter)}"><kbd>Ctrl K</kbd></label>
      ${android?.directTransfer?btn('direct','phone','<span>直传</span>','soft connect import-link','aria-label="附近直传" title="附近直传"'):''}
      ${android?.shareImport?btn('import-link','shares','<span>导入<span class="long-label">分享</span></span>','soft connect import-link','aria-label="导入分享" title="导入分享"'):''}
      ${state.local?btn('connect','qr','<span>连接<span class="long-label">手机</span></span>','soft connect','aria-label="连接手机"'):''}
      ${state.disconnected?'':btn('add','add','<span>添加<span class="long-label">项目</span></span>','primary add','aria-label="添加项目"')}
    </div>
    <div id="content"></div>
    </main><nav class="mobile-nav" aria-label="快捷导航"></nav>`;
  $('#search').oninput=e=>{filter=e.target.value;draw();};
  nav();draw();
}
const coverNames={auto:'随图标',hills:'山野',orbit:'星轨',harbor:'海港',music:'旋律',plain:'纯色'};
function sceneFor(it){
  if(it.cover!=='auto'&&Object.prototype.hasOwnProperty.call(coverNames,it.cover))return it.cover;
  return it.icon==='sound'?'harbor':it.icon==='music'?'music':'auto';
}
function illustration(it){
  const scene=sceneFor(it);
  if(scene==='plain')return '';
  if(scene==='harbor'||scene==='music')return `<img src="/${scene}.svg" alt="">`;
  if(scene==='auto')return `<span class="art">${icon(it.icon,100)}</span>`;
  const drawing=scene==='hills'?
    '<circle cx="158" cy="51" r="24" fill="#ffbd62"/><path fill="currentColor" opacity=".19" d="M0 159 83 84l22 15 33-25 33 22 32-47 47 42v69H0Z"/><path fill="currentColor" opacity=".35" d="M21 160Q80 105 121 117T240 68v92Z"/><path fill="currentColor" opacity=".7" d="M55 160Q155 105 175 115T250 84v76Z"/><path d="m81 46 7 4 8-6m4-10 6 4 7-5" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round"/>':
    '<g transform="rotate(-28 157 84)"><ellipse rx="102" ry="45" cx="157" cy="84" stroke="currentColor" fill="none" opacity=".35"/><circle cx="157" cy="84" r="48" fill="currentColor" opacity=".22"/><path fill="currentColor" opacity=".45" d="M109 84a48 48 0 0 0 96 0Z"/><ellipse rx="75" ry="14" cx="157" cy="84" stroke="currentColor" stroke-width="3" fill="none"/><circle cx="86" cy="52" r="8" fill="#ffad49"/></g><path fill="currentColor" d="m111 22 3 7 7 3-7 3-3 7-3-7-7-3 7-3Z"/>';
  return `<svg class="scenery" viewBox="0 0 240 160" aria-hidden="true">${drawing}</svg>`;
}
function favorite(it) {
  const scene=sceneFor(it);
  return `<button class="feature ${esc(it.color)} ${scene}" data-do="open" data-id="${it.id}" aria-label="打开收藏 ${esc(it.name)}">
   ${illustration(it)}
   <span class="ficon">${icon(it.icon,20)}</span>
   <strong>${esc(it.name)}</strong>
   <span class="go">${it.missing?(downloads.get(it.id)?.updated?'离线打开':state.local&&!it.imported?'修复入口':'查看详情'):'打开项目'} ${icon("arrow",16)}</span>
   </button>`;
}
function itemCard(it) {
  const copy=downloads.get(it.id);
  const info=copy?downloadStatus(copy):it.desc||suffix(it);
  const attribute=`data-id="${it.id}"`;
  return `<article class="project">
    <button class="open" data-do="open" ${attribute} aria-label="打开 ${esc(it.name)}">${it.cover&&!['auto','plain'].includes(it.cover)?`<span aria-hidden="true" class="grid-art ${esc(it.color)}">${illustration(it)}</span>`:'' }${emblem(it)}
      <span class="info"><strong>${esc(it.name)}${it.pin?icon('pin',14,true):''}</strong><span title="${esc(info)}">${copy?icon('downloads',14):''}${esc(info)}</span></span>
      <span class="group">${esc(it.group)}</span>
      <span class="type ${it.missing?'bad':it.owned?'ok':''}">${page==='recent'?now(it.last):reason(it)}</span>
      <span class="arrow">${icon('open',18)}</span>
    </button>
    ${ib("more","more",it.name+" 的操作","more",attribute)}
  </article>`;
}
function welcome() {
  const local=state.local;
  const intro=local?'输入展示端口或网址，选择网页文件或发布目录。确认后才会添加。':
    '在电脑上编辑项目，勾选「允许已配对的手机访问」并保存。也可以在这里添加网址或导入文件，保存到电脑项目库。';
  return `<div class="empty welcome first-project">
    <span class="welcome-icon">${icon(local?'box':'check',32)}</span>
    <h3>${local?'添加你的第一个项目':'已连接电脑，等待共享项目'}</h3>
    <p class="hint">${intro}</p>
    <div class="welcome-actions">
      ${local?btn('add','add','添加第一个项目','primary'):btn('new-link','link','添加网址','primary')}
      ${local?btn('discover','discover','发现本机项目','soft'):btn('import','file','导入文件','soft')}
    </div>
    ${local&&window.QitaiGuide?window.QitaiGuide.start():''}
  </div>`;
}
// This list comes from the signed Android app. Never store project files or credentials in browser storage.
function installed(){
  return [...downloads.values()].filter(row=>row.updated);
}
function fileSize(bytes){
  const n=Number(bytes)||0;
  if(n<1024)return n+' B';
  const i=Math.min(3,Math.floor(Math.log2(n)/10));
  return Number((n/(1024**i)).toFixed(1))+' '+['B','KiB','MiB','GiB'][i];
}
function downloadStatus(row){
  if(row.busy){
    const task=row.updated?'更新中':'下载中';
    return row.total>0?`${task} · ${fileSize(row.received)} / ${fileSize(row.total)}`:'正在检查项目文件…';
  }
  if(row.error)return row.updated?'更新失败 · 仍可离线打开':'下载未完成';
  return row.updated?'已下载 · '+fileSize(row.size):'等待下载';
}
function offlineActions(it,id){
  if(!supportsOffline||it.kind!=='static'||it.format==='PDF')return '';
  const copy=downloads.get(it.id);
  if(copy?.updated&&copy.project!==false&&!copy.busy&&android?.unified)return actionRow('share-copy','shares','分享项目副本','附近直传。对方导入后可独立使用，不含你的进度',id)+actionRow('download-menu','downloads','管理手机副本',downloadStatus(copy),id);
  if(copy)return actionRow('download-menu' ,'downloads','管理手机副本',downloadStatus(copy),id);
  if(it.missing)return '';
  return actionRow('download','downloads','下载到手机','从「离线」打开，重连后更新。在线接口仍需联网',id)+
    (android?.unified&&['HTML','HTM'].includes(it.format)?actionRow('download-share','shares','分享项目副本','先下载，再直传给附近的朋友。对方可保存副本',id):'');
}
function downloadCard(row){
  const it=byId(row.id);
  const name=it?.name||row.name;
  const status=downloadStatus(row);
  const id=`data-id="${row.id}"`;
  const progress=row.busy?`<progress aria-label="${esc(status)}" ${row.total>0?`max="${row.total}" value="${row.received}"`:''}></progress>`:'';
  const error=row.error?`<small class="bad">${esc(row.error)}</small>`:'';
  const details=!row.busy&&!row.error&&row.updated?' · '+now(row.updated)+'更新':'';
  return `<article class="project">
    <button class="open" data-do="${row.updated?'open-copy':'download-menu'}" ${id} aria-label="${row.updated?'离线打开':'查看下载'} ${esc(name)}">
      ${emblem(it||{icon:'downloads'})}
      <span class="info"><strong>${esc(name)}</strong>
        <span>${esc(status+details)}</span>${progress}${error}
      </span>
    </button>
    ${ib('download-menu','more',name+' 的离线操作','more',id)}
  </article>`;
}
function drawDownloads(){
  const term=filter.trim().toLowerCase();
  const rows=[...downloads.values()].filter(row=>[row.name,byId(row.id)?.name,byId(row.id)?.group].some(s=>s?.toLowerCase().includes(term)));
  const imported=importedProjects(term);
  const saved=installed();
  const size=saved.reduce((sum,item)=>sum+item.size,0);
  const message={checking:'正在连接电脑，本机副本可直接打开。',offline:'电脑未连接，恢复连接后会自动更新。',pair:'需要重新配对才能继续更新。'}[state.disconnected];
  const empty=state.disconnected?'连接电脑后，在项目的更多操作里选择「下载到手机」。':'点开静态网页或文件右侧的更多操作，选择「下载到手机」。';
  const control=state.disconnected==='pair'?btn('native-connect','phone','重新配对','soft'):state.disconnected?ib('recheck','sync','重新连接电脑'):'';
  $('#content').innerHTML=`<section class="download-shelf">
    <div class="section-head"><h1>离线项目<small>${saved.length+importedProjects().length}</small></h1>${saved.length?`<span class="hint">文件共 ${fileSize(size)}</span>`:''}</div>
    <div class="download-status">${icon('phone')}<span>${message||(checkingAfterSync?'正在复查电脑连接，手机副本可继续使用。':'电脑已连接，自动同步有变化的文件。')}</span>${control}</div>
    ${state.disconnected==='offline'?addressChoice():''}
    ${android?.diagnostics&&state.disconnected==='offline'?btn('native-diagnose','monitor','连接诊断与查找电脑','soft full'):''}
    ${['offline','pair'].includes(state.disconnected)?feedbackEntry():''}
    ${rows.length?`<div class="projects list">${rows.map(downloadCard).join('')}</div>`:imported.length?'':
    `<div class="empty welcome">
     <span class="welcome-icon">${icon(term?'search':'downloads',32)}</span>
     <h3>${term?'没有匹配的项目':'还没有离线项目'}</h3>
     ${term?btn('reset',null,'清除搜索','soft'):`<p class="hint">${empty}</p>${state.disconnected?'':btn('home','grid','浏览全部项目','soft')}`}
    </div>`}
  </section>${importedSection(imported)}`;
}
function downloadMenu(row){
  const id=`data-id="${row.id}"`;
  const it=byId(row.id);
  present(it?.name||row.name,`<div class="summary">${emblem(it||{icon:'downloads'})}
    <div data-copy="${row.id}"><b>${esc(downloadStatus(row))}</b>
    ${row.updated?`<small>上次更新于 ${esc(new Date(row.updated).toLocaleString('zh-CN'))}</small>`:''}
    ${row.error?`<small class="bad">${esc(row.error)}</small>`:''}</div></div>
    ${row.updated?actionRow('open-copy','phone','离线打开','使用这台手机上的文件',id):''}
    ${row.updated&&row.project!==false&&!row.busy&&android?.unified?actionRow('share-copy','shares','分享项目副本','附近直传。对方导入后可独立使用，进度各自保存',id):''}
    ${!row.busy&&it&&!it.missing?actionRow(row.updated?'sync-copy':'download','sync',row.updated?'立即检查更新':'重新下载','只下载有变化的文件',id):''}
    ${!it?`<p class="hint">${state.disconnected?'恢复连接后会自动检查更新。':'电脑未共享此项目，目前无法更新。'}</p>`:''}
    ${row.busy?actionRow('cancel-copy','stop',row.updated?'取消更新':'取消下载',row.updated?'继续使用原来的副本':'',id):actionRow('remove-copy','trash',row.updated?'移除手机副本':'清除下载记录','保留电脑上的项目',id)}`);
}
function offlineRequest(op,id){
  if(!supportsOffline||!validCopyId(id))return;
  dialog.close();
  // Navigating to the native handler can cancel a pending WebView request.
  if(op==='sync'&&!checkingAfterSync)syncWindowEnd=performance.now()+15000;
  location.href='qitai://offline?op='+op+'&id='+encodeURIComponent(id);
}
function updateDownloads(rows){
  const selected=$('[data-copy]',dialog)?.dataset.copy;
  const previous=downloads.get(selected);
  const previousRows=new Map(downloads);
  downloads.clear();
  for(const row of rows){
    if(!validCopyId(row.id))continue;
    const name=row.name||state?.items.find(item=>item.id===row.id)?.name||previousRows.get(row.id)?.name||'项目文件';
    downloads.set(row.id,{...row,name,size:Number(row.size)||0,total:Number(row.total)||0,received:Number(row.received)||0});
  }
  if(!state||!$('#content'))return;
  if(selected&&dialog.open){
    const row=downloads.get(selected);
    if(previous?.busy&&row?.busy)$('[data-copy] b',dialog).textContent=downloadStatus(row);
    else if(!row)dialog.close();
    else if(JSON.stringify(row)!==JSON.stringify(previous))downloadMenu(row);
  }
  // Keep buttons stable under a user's finger as native progress callbacks arrive.
  if(previousRows.size===downloads.size){
    let structuralChange=false;
    for(const [id,row] of downloads){
      const prior=previousRows.get(id);
      if(!prior||row.updated!==prior.updated||row.busy!==prior.busy||row.error!==prior.error||
         row.size!==prior.size||row.name!==prior.name){
        structuralChange=true;
        break;
      }
      if(row.busy){
        const card=$(`.project .open[data-id="${id}"]`);
        if(!card)continue;
        const status=downloadStatus(row);
        const label=$('.info>span',card);
        if($('svg',label))label.lastChild.textContent=status;
        else label.textContent=status;
        if(label.title)label.title=status;
        const progress=$('progress',card);
        if(progress){
          progress.setAttribute('aria-label',status);
          if(row.total){progress.max=row.total;progress.value=row.received;}
          else progress.removeAttribute('value');
        }
      }
    }
    if(!structuralChange)return;
  }
  nav();draw();
}
if(supportsOffline){
  updateDownloads(android.downloads||[]);
  window.qitaiDownloadsChanged=updateDownloads;
}
function personalUpgrade(){
  return !!(android&&!android.universal&&!android.unified&&state?.personalApk);
}
function routeName(){
  return android?.routeTail?'远程':'局域网';
}
window.qitaiRouteStatus=(mode,tail)=>{
  if(!android?.routing || (mode===android.routeMode&&tail===android.routeTail))return;
  android.routeMode=mode;android.routeTail=tail;
  if(dialog.open&&$('#settings-summary'))settings();
  if(state?.disconnected==='offline'&&page!=='inbox')drawDownloads();
};
function addressChoice(){
  if(android?.routing){
    const mode={manual:'仅当前地址',auto:'自动选择 · 局域网优先',tail:'远程优先'}[android.routeMode]||'自动选择';
    const status=state.disconnected?'正在重连':'当前使用'+routeName();
    return actionRow('route-settings','monitor','连接方式 · '+status,mode);
  }
  if(!android?.addressSwitch)return '';
  const alt=state.alternate;
  const address=alt?.address||(state.disconnected==='offline'&&(preferences.get('alternate')||android.previousAddress));
  if(!address||address===location.host)return '';
  return actionRow('switch-address','monitor',alt?(alt.tail?'切到 Tailscale 远程访问':'切回局域网'):'验证备用电脑地址',
    address+' · 确认电脑身份后再切换',`data-address="${esc(address)}"`);
}
function draw() {
  if(page==='shares'&&state.local&&window.QitaiShares){
    $('#search').placeholder='搜索分享、作者或站点…';
    $('#search').setAttribute('aria-label','搜索分享');
    return window.QitaiShares.draw();
  }
  const isInbox=page==='inbox'&&window.QitaiInbox;
  $('#search').placeholder=isInbox?'搜索消息、来源…':'搜索项目、分类…';
  $('#search').setAttribute('aria-label',isInbox?'搜索消息':'搜索项目或分类');
  if(isInbox)return window.QitaiInbox.draw();
  if(state.disconnected||page==='downloads'){drawDownloads();return;}
  const term=filter.trim().toLowerCase();
  const pins=state.items.filter(i=>i.pin).sort((a,b)=>b.priority-a.priority);
  const items=state.items.filter(i=>
    (page==='home'|| (page==='recent'&&i.last) || (page==='pin'&&i.pin) || (page==='group'&&i.group===group)) &&
    [i.name,i.group,i.desc,suffix(i)].some(s=>s.toLowerCase().includes(term)));
  if(page==='pin'&&sort==='default') items.sort((a,b)=>b.priority-a.priority);
  else if(page==='recent'||sort==='recent') items.sort((a,b)=>b.last-a.last);
  else if(sort==='name') items.sort((a,b)=>a.name.localeCompare(b.name,"zh-CN"));
  else if(sort==='new') items.reverse();
  const imported=page==='home'?importedProjects(term):[];
  const feature=page==='home'&&!term&&pins.length;
  const title=page==='group'?group:labels[page];
  const empty=term?"没有匹配的项目":page==="recent"?"还没有打开过项目":"还没有收藏的项目";
  $('#content').innerHTML=`${state.local&&page==='home'&&!term&&window.QitaiGuide?window.QitaiGuide.nextStep():''}${page==='home'&&!term&&personalUpgrade()?actionRow('personal-upgrade','phone','迁移到新栖台','保留项目和进度，与朋友使用同一个 App'):''}${feature?`<section class="featured">
    <div class="section-head"><h2>${icon("pin",19,true)}快捷打开</h2>${pins.length>2?btn("pin",null,"全部收藏 "+icon("chev",16),"quiet"):''}</div>
    <div class="features">${pins.slice(0,2).map(favorite).join('')}</div></section>`:''}
    <section>
      <div class="section-head"><h1>${esc(title)}<small>${items.length+imported.length}</small></h1>
        <div class="tools">
          ${groups().length?ib("groups","filter","筛选分类","small-only"):''}
          ${page!=='recent'&&items.length>1?btn('sort','sort',`<span>${({default:"默认排序",name:"按名称",recent:"最近使用",new:"最近添加"})[sort]}</span>`,'quiet','aria-label="排序"'):''}
          <div class="segment" ${items.length?'':'hidden'}>${['list','grid'].map((mode,i)=>ib(mode,mode,['列表视图','网格视图'][i],'',`aria-pressed="${layout===mode}"`)).join('')}</div>
        </div>
      </div>
      ${items.length?`<div class="projects ${layout}">${items.map(itemCard).join('')}</div>`:
      imported.length?'':!term&&page==='home'?welcome():
      `<div class="empty">${icon(term?"search":page==="pin"?"pin":"box",34)}<h3>${empty}</h3>
       ${term?btn("reset",null,"清除搜索","soft"):btn("home","grid","浏览全部项目","soft")}</div>`}
    </section>${importedSection(imported)}`;
}
async function readState(timeout=5500){
  const next=await api('state',{},timeout);
  if(!Array.isArray(next?.items)||typeof next.local!=='boolean')throw new Error('项目库状态不完整，请重试。');
  return next;
}
async function refresh(force=false){
  applyState(await readState(),force);
}
function applyState(next,force=false){
  const hash=JSON.stringify(next);
  const changed=hash!==seen||checkingAfterSync;
  checkingAfterSync=false;
  const restored=state?.disconnected;
  if(restored&&!downloads.size&&page!=='inbox')page='home';
  if(supportsOffline&&restored==='offline'&&installed().length){
    location.href='qitai://offline?op=reconnect';
  }
  if(restored==='offline'&&beforeDisconnect){
    ({page,group,filter}=beforeDisconnect);
    beforeDisconnect=null;
  }
  if(next.local)window.QitaiGuide?.observe(state,next);
  const previous=state;
  state=next;seen=hash;
  if(next.local&&changed)experience.observe(previous,next);
  if(android?.addressSwitch&&changed)preferences.set('alternate',next.alternate?.address||'');
  if(page==='group'&&!groups().includes(group)) page='home';
  if(!$('#content')||force||restored) buildShell();
  else if(changed) {nav();draw();}
  if(restored)refreshCopyMenu();
  if(restored&&dialog.open&&$('#settings-summary'))settings();
  if(next.local){
    window.QitaiDesktop?.ready();
    if(force)window.QitaiShares?.checkClipboard();
  }
  window.qitaiCheckInbox?.();
}
function navigate(next, name='') {
  beforeDisconnect=null;
  dialog.close();page=next;group=name;filter='';$('#search').value='';nav();draw();
  window.scrollTo(0,0);
}
function actionRow(key,glyph,title,desc='',extra='',right=icon('chev',17)){
  return `<button type="button" class="action" data-do="${key}" ${extra}>${typeof glyph==='string'&&glyph.startsWith('<')?glyph:icon(glyph)}<span>${esc(title)}${desc?`<small>${esc(desc)}</small>`:''}</span>${right}</button>`;
}
function projectEntry(it,id){
  if(!it.missing)return actionRow('open','open','打开项目','',id);
  if(!state.local)return '<p class="hint">电脑上的入口已失效，请在电脑上重新定位项目。</p>';
  if(it.imported)return '<p class="hint">导入的副本已找不到，请用原始文件重新导入。</p>';
  return window.QitaiSmart?actionRow('repair','folder','重新定位项目','查找已移动的入口',id):
    actionRow('edit','pen','检查项目入口','原入口已失效，请核对电脑上的项目',id);
}
function options(it) {
  const id=`data-id="${it.id}"`;
  present(it.name,`<div class="summary">${emblem(it)}<div>${esc(it.desc||(state.local&&it.kind==='service'&&!it.managed?it.source:suffix(it)))}<small>${esc(it.group)} · ${suffix(it)}${state.local&&!it.shared?' · 仅电脑可见':''}</small></div></div>
  ${projectEntry(it,id)}
  ${(state.local||state.phoneVisitors)&&['static','service'].includes(it.kind)&&!it.missing&&(state.local||!it.imported)?actionRow('visitor-share','link',state.local?'临时体验':'分享体验链接',state.local?'分享体验链接，朋友用浏览器打开。电脑需在线':'朋友用浏览器打开，可随时撤销。电脑需在线',id):''}
  ${offlineActions(it,id)}
  ${state.local&&!it.missing&&window.QitaiGuide&&it.kind==='static'&&['HTML','HTM'].includes(it.format)?actionRow('progress','sync','跨设备进度','仅针对已接入同步接口的网页',id):''}
  ${actionRow('pinItem','pin',it.pin?'取消收藏':'加入收藏',it.pin?'':'首页显示排在最前的两个收藏',id)}
  ${it.pin&&state.items.some(x=>x.pin&&x.priority>it.priority)?actionRow('promote','home','移到首页首位','',id):''}
  ${it.missing&&state.local&&(!window.QitaiSmart||it.imported)?'':actionRow('edit','pen','编辑项目',state.local?'名称、图标与封面、手机可见范围':'图标与封面等改动会同步到电脑和其他已配对设备',id)}
  ${state.local&&it.kind==='service'&&window.QitaiOps?actionRow("ops","monitor","运行与诊断",it.managed?"环境、依赖和启停策略":"检查端口状态，服务由作者启动",id):""}
  ${it.owned?actionRow('stop','stop','停止服务','已连接的设备将断开，相关体验链接将暂停',id):''}
  ${state.local&&it.kind==='static'&&!it.missing&&window.QitaiShares?`<details id="copy-tools">
    <summary>副本与发布 ${icon('down',16)}</summary>
    ${['HTML','HTM'].includes(it.format)?actionRow('publish-import','shares','分享项目副本','允许对方导入并独立使用',id):''}
    ${actionRow('publish-snapshot','shares','高级发布','自定义内容、保存权限和版本策略',id)}
  </details>`:''}
  ${actionRow('remove','trash','从项目库移除',it.imported?'同时删除电脑导入的文件副本':state.local?'原文件保留，已创建的体验链接失效':'同步移除电脑和其他设备上的项目入口',id)}`);
}
function addMenu(){
  if(state.local&&window.QitaiSmart)return window.QitaiSmart.open();
  present("添加项目",`${state.local?actionRow("discover","discover","发现本机项目","在指定目录中查找网页和项目清单"):''}
    ${state.local?actionRow("manifest","code","从 qitai.json 添加","预览项目清单，确认入口和访问范围"):''}
    ${state.local?actionRow("new-static","folder","本地文件或文件夹","直接使用电脑上的文件，修改后刷新即可"):''}
    ${actionRow("import","file","导入单个文件","复制到电脑项目库，所有已配对设备都能打开")}
    ${actionRow("new-link","link","网站链接",state.local?"用自定义名称收藏网址":"保存到电脑项目库，其他已配对设备也能打开")}
    ${state.local?actionRow("new-service","monitor","本地服务","接入 localhost，支持按需启动"):''}`);
}
function importMenu(){
  present('导入单个文件',`<p class="explain">把文件副本保存到电脑上的栖台，所有已配对的设备都能打开。</p>
    <form id="import"><label class="field">选择文件<input type="file" name="file" required></label>
    <p class="hint">支持独立 HTML、PDF、TXT、常见图片和音视频，每个文件最多 32 MB。请只导入可信的网页。含独立脚本或样式的网页，请在电脑上选择整个发布目录。</p>
    <div class="footer"><button type="submit" class="primary">导入并共享</button></div></form>`,'add');
}
async function importFile(form){
  const file=form.elements.file.files[0];
  if(!file||!file.size||file.size>32*1024*1024) throw new Error('请选择 32 MB 以内的非空文件。');
  const button=$('button',form);
  button.textContent='正在导入…';
  try{
    const response=await fetch('/api/import?name='+encodeURIComponent(file.name),{
      method:'POST',redirect:'error',headers:{'X-Qitai':'1','X-Device':guestKey,'Content-Type':'application/octet-stream'},body:file});
    if(response.status===401)throw new Error('PAIR');
    const data=await response.json();
    if(!response.ok)throw new Error(data.error||'导入失败，请重试。');
    dialog.close();page='home';filter='';await refresh(true);
    notice('已导入「'+data.item.name+'」');
  }finally{button.textContent='导入并共享';}
}
function rootAction(back) {
  const count=roots().length;
  return actionRow('roots','folder',count?'管理扫描目录':'添加扫描目录',
    count?`已设置 ${count} 个目录`:'选择存放项目的文件夹，支持多个目录',`data-back="${back}"`);
}
function manageRoots(back){
  const paths=roots();
  present('扫描目录',`<form id="roots" data-back="${back}">
    <p class="hint">可添加最多 12 个项目目录。移除目录只会改变扫描范围，原文件和已添加的项目都会保留。</p>
    ${field('path','新目录','', '粘贴文件夹的完整路径',4096,'required')}
    <div class="file-actions">${btn('pick-root','folder','选择目录','soft')}
      <button type="submit" class="primary">${icon('add')}添加目录</button></div>
    ${paths.length?`<ul class="root-list">${paths.map(path=>`<li>${icon('folder',18)}<span>${esc(path)}</span>
      ${ib('remove-root','close','移除目录 '+path,'',`data-path="${esc(path)}"`)}</li>`).join('')}</ul>
      ${back==='smart-scan'?btn('smart-scan','discover','扫描与批量添加','soft full'):btn('discover','discover','发现本机项目','soft full')}`:''}
  </form>`,back);
}
async function updateRoots(form,remove){
  if(form.hasAttribute('aria-busy'))return;
  const path=form.elements.path.value.trim();
  if(!remove&&!path)throw new Error('请先选择或填写文件夹的完整路径。');
  if(!remove&&roots().includes(path))throw new Error('这个目录已在列表中。');
  const next=remove?roots().filter(item=>item!==remove):[...roots(),path];
  form.setAttribute('aria-busy','true');
  try{
    await api('roots',{roots:next});
    await refresh();
    if(form.isConnected)manageRoots(form.dataset.back);
  }finally{form.removeAttribute('aria-busy');}
}
async function discover(){
  const configured=roots().length>0;
  present('发现本机项目',`${rootAction('discover')}
    <div id="discover-results" aria-live="polite">
      <p class="hint">${configured?'正在查找项目入口…':'先添加扫描目录，或直接从项目清单添加。'}</p>
    </div>
    ${actionRow('manifest','code','从 qitai.json 添加')}
    ${actionRow('add','add',window.QitaiSmart?'返回添加项目':'手动添加')}`,'add');
  if(!configured)return;
  const results=$('#discover-results');
  let found;
  try{found=await api('discover');}
  catch(e){
    if(!results.isConnected)return;
    results.innerHTML=btn('discover','discover','重新扫描','soft full');
    throw e;
  }
  if(!results.isConnected)return;
  suggestions=found.items;
  const message=suggestions.length?`发现 ${suggestions.length} 个新入口。选择后可预览，扫描不会运行脚本。`:'没有发现新入口。可以更换目录或手动添加项目。';
  results.innerHTML=`<p class="hint">${message}</p>`+suggestions.map((it,n)=>
    actionRow('suggest',emblem(it),it.name,[kinds[it.kind],it.manifest||it.path||it.url||it.desc].filter(Boolean).join(' · '),`data-i="${n}"`)).join('');
}
function manifestMenu(){
  present('从 qitai.json 添加',`<form id="manifest">
    <p class="hint">选择电脑上的项目清单。预览时只读取配置，确认后才会添加。</p>
    ${field('path','清单路径','','粘贴 qitai.json 的完整路径',4096,'required')}
    <div class="file-actions">${btn('pick-manifest','file','选择清单','soft')}
      <button type="submit" class="primary">预览项目</button></div>
  </form>`,'add');
}
async function previewManifest(form){
  const path=form.elements.path.value.trim();
  if(!path)throw new Error('请选择或填写 qitai.json 的完整路径。');
  const {item}=await api('manifest',{path});
  if(form.isConnected)edit(item,'manifest');
}
const palette={teal:'青绿',blue:'蓝色',orange:'橙色',rose:'珊瑚',violet:'紫色',green:'草绿'};
const choices={sound:'声音',music:'音乐',book:'书本',person:'个人',globe:'网站',code:'代码',chart:'图表',photo:'图片',box:'项目',play:'视频',pen:'写作',heart:'生活',clock:'计时',spark:'智能助手',wallet:'记账',fitness:'运动',leaf:'自然',coffee:'休闲'};
const checked=on=>on?'checked':'';
function field(name,label,value='',placeholder='',max=60,extra=''){
  return `<label class="field"><span>${label}</span><input name="${name}" value="${esc(value)}" placeholder="${esc(placeholder)}" maxlength="${max}" ${extra}></label>`;
}
function check(name,label,on,hint=''){
  return `<label class="check"><input type="checkbox" name="${name}" ${checked(on)}><span>${esc(label)}${hint?`<small>${esc(hint)}</small>`:''}</span></label>`;
}
function folderSettings(it){
  const types=it.assetTypes||[],excluded=it.exclude||[];
  const custom=it.startPage||types.length||excluded.length;
  return `<details class="folder-options" ${custom?'open':''}>
    <summary>目录首页与资源范围${icon('down',16)}</summary>
    ${field('startPage','首页文件名',it.startPage||'','默认 index.html，也可填 home.htm',255)}
    <p class="hint">选择发布文件夹后，可指定该目录中的网页作为首页。选择单个文件时请留空。</p>
    <fieldset class="extra-types"><legend>额外资源类型</legend>
      <p class="hint">只勾选网页需要的类型。目录及子目录内符合条件的同类文件也会提供给已授权的设备。</p>
      <div>${(state.assetTypes||[]).map(ext=>`<label><input type="checkbox" name="assetTypes" value="${esc(ext)}" ${checked(types.includes(ext))}><span>.${esc(ext)}</span></label>`).join('')}</div>
    </fieldset>
    <label class="field"><span>排除文件或目录</span><textarea rows="3" name="exclude" placeholder="drafts&#10;data/internal.csv" spellcheck="false">${esc(excluded.join('\n'))}</textarea></label>
    <p class="hint">每行一个相对路径，用 / 分隔层级。排除项同时适用于在线、离线下载和访客分享，不支持通配符。</p>
  </details>`;
}
function edit(item,back='add'){
  const it={...item.config,...item};
  const local=state.local,creating=!it.id,kind=it.kind,service=kind==='service';
  const preview=creating&&(back==='manifest'||back==='discover');
  const iconValue=Object.keys(choices).includes(it.icon)?it.icon:(kind==='link'?'globe':'box');
  const color=Object.keys(palette).includes(it.color)?it.color:'teal';
  const file=local&&kind==='static'&&!it.imported;
  const script=service&&local;
  const target=kind==='link'||script;
  const title=creating?`添加${kinds[kind]}`:'编辑项目';
  present(title,`<form id="editor" data-kind="${kind}" data-id="${it.id||''}">
    ${!local?`<p class="hint">${creating?'网址会保存到电脑项目库，所有已配对设备都能打开。':'修改会同步到电脑和其他已配对设备。'}</p>`:''}
    ${local&&it.manifest?`<input type="hidden" name="manifest" value="${esc(it.manifest)}">`:''}
    ${local&&it.version?`<input type="hidden" name="version" value="${esc(it.version)}">`:''}
    ${preview||local&&it.manifest?`<div class="summary">${emblem({icon:iconValue,color})}<div>${esc(it.name||kinds[kind])}
      ${it.version?` · 版本 ${esc(it.version)}`:''}<small>${esc(it.manifest||it.path||it.url)}</small></div></div>`:''}
    ${file?`<div class="file-actions">${btn('pick-folder','folder','选文件夹','soft')}${btn('pick-file','file','选单个文件','soft')}</div>
    ${field('path','电脑路径',it.source||it.path,'也可以粘贴完整路径',4096,'required')}
    <p class="hint">网页依赖脚本或样式时，请选择整个发布目录。单个文件只开放它本身。</p>
    ${folderSettings(it)}`:''}
    ${target?field('url',service?'本机 HTTP 端口或根地址':'网址',it.url||it.source,service?'5173 或 http://127.0.0.1:5173':'https://…',4096,service?'required spellcheck="false"':'type="url" required'):''}
    ${script?`<label class="field">启动方式<select name="runtime">${Object.entries({'':'使用已运行的服务',node:'按需启动 · Node.js',python:'按需启动 · Python',streamlit:'按需启动 · Streamlit',flask:'按需启动 · Flask',fastapi:'按需启动 · FastAPI',vite:'按需启动 · Vite（选 package.json）'}).map(([v,l])=>`<option value="${v}" ${v===it.runtime?'selected':''}>${l}</option>`).join('')}</select></label>
    <div id="script" ${it.runtime?'':'hidden'}><div class="file-actions">${btn('pick-script','file','选择启动脚本','soft')}</div>
    ${field("script","入口脚本",it.script,'本机脚本的完整路径',4096)}
    ${it.nodeRoot?`<div id="node-root"><input type="hidden" name="nodeRoot" value="${esc(it.nodeRoot)}"><p class="hint">启动目录 · ${esc(it.nodeRoot)}<br>直接运行上方 Node.js 入口，传入 HOST 和 PORT。请确认服务只监听本机回环地址。</p></div>`:''}
    <p class="hint" id="script-default" ${it.nodeRoot?'hidden':''}>栖台会在脚本目录运行。请让程序监听上面的回环端口，优先使用同目录 .venv 或 venv，Node.js 使用系统环境。</p>
    ${check("trusted","我信任此脚本、项目目录和运行环境，允许打开时运行",!creating&&!!it.script)}</div>`:''}
    ${local&&kind!=='link'?`<details class="port-options"><summary>项目端口 · ${it.projectPort||'自动分配'}${icon('down',16)}</summary>
    ${field('projectPort',service?'栖台转发端口':'栖台项目端口','',it.projectPort?'当前 '+it.projectPort+'，留空保留':'留空自动分配',5,'type="number" min="1024" max="65535" step="1"')}
    <p class="hint">${service?'请与上方服务地址中的端口分开。':''}更换端口会改变访问地址，原地址下的网页本地数据不会自动迁移。</p></details>`:''}
    ${field('name','项目名称',it.name,'留空将自动命名')}
    <div class="field-pair">${field('group','分类',it.group,'未分类',20,'list="categories"')}${field('desc','备注',it.desc,'一句话说明用途',150)}</div>
    <datalist id="categories">${groups().map(g=>`<option value="${esc(g)}"></option>`).join('')}</datalist>
    <details ${creating?'':'open'}><summary>图标与封面 <span id="preview">${emblem({icon:iconValue,color})}</span>${icon('down',16)}</summary>
    <div class="swatches">${Object.entries(choices).map(([v,k])=>`<label title="${k}"><input name="icon" type="radio" value="${v}" aria-label="${k}" ${checked(iconValue===v)}><span>${icon(v,21)}</span></label>`).join('')}</div>
    <div class="swatches colors">${Object.entries(palette).map(([v,k])=>`<label class="${v}" title="${k}"><input name="color" type="radio" value="${v}" aria-label="${k}" ${checked(color===v)}><span>${icon("check",15)}</span></label>`).join('')}</div>
    <label class="field">项目封面<select name="cover">${Object.entries(coverNames).map(([v,k])=>`<option value="${v}" ${it.cover===v?'selected':''}>${k}</option>`).join('')}</select></label>
    <div id="cover-preview"></div><p class="hint">封面显示在首页收藏区和网格视图。只使用内置图案。</p></details>
    ${check('pin','加入收藏',it.pin)}
    ${local?check('shared','允许已配对的手机访问',preview?false:it.shared??false,service?'配对手机可访问整个端口的接口，包括写入操作。配置了脚本时还可触发启动。请使用专用端口。':file?'支持离线的网页和文件可保存到安卓设备，PDF 仅在线打开。关闭共享会撤销手机分享权限和手机创建的链接，已保存的副本会保留。':''):''}
    ${file&&!it.restricted?check("spa","单页应用路由回退",it.spa,"仅用于需要前端路由的文件夹"):''}
    <div class="footer">${btn('close',null,'取消','soft')}<button type="submit" class="primary">${creating?'添加项目':'保存修改'}</button></div>
  </form>`,creating?back:'','editor');
  const form=$('#editor');
  form.onchange=()=>{
    if(script){
      $('#script').hidden=!form.elements.runtime.value;
      form.elements.script.required=!$('#script').hidden;
      form.elements.trusted.required=!$('#script').hidden;
    }
    const repaint=()=>{
      const item={icon:form.elements.icon.value,color:form.elements.color.value,cover:form.elements.cover.value};
      $('#preview').innerHTML=emblem(item);
      $('#cover-preview').innerHTML=`<div class="feature ${item.color} ${sceneFor(item)}">${illustration(item)}<span class="ficon">${icon(item.icon,20)}</span><strong>${esc(form.elements.name.value||'我的项目')}</strong></div>`;
    };
    repaint();
    form.elements.name.oninput=repaint;
  };
  if(script) {
    for(const name of ['script','runtime','url']){
      form.elements[name].addEventListener('input',()=>{
        form.elements.trusted.checked=false;
        if(form.elements.nodeRoot){
          const keep=form.elements.runtime.value==='node'&&form.elements.script.value===it.script;
          form.elements.nodeRoot.value=keep?it.nodeRoot:'';
          $('#node-root').hidden=!keep;
          $('#script-default').hidden=keep;
        }
      });
    }
  }
  form.onchange();
}
async function save(form){
  const data=Object.fromEntries(new FormData(form));
  for(const inp of $$('input[type=checkbox]:not([name=assetTypes])',form)) data[inp.name]=inp.checked;
  if(form.elements.exclude){
    data.assetTypes=new FormData(form).getAll('assetTypes');
    data.exclude=form.elements.exclude.value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
    data.startPage=data.startPage.trim();
  }
  if(data.projectPort)data.projectPort=Number(data.projectPort);
  else delete data.projectPort;
  data.kind=form.dataset.kind;
  data.id=form.dataset.id;
  if(data.kind==='service'&&state.local){
    if(!data.runtime)data.script='';
    const url=data.url.trim();
    if(/^[1-9][0-9]{3,4}$/.test(url)&&+url>=1024&&+url<=65535)data.url='http://127.0.0.1:'+url;
  }
  const prior=byId(data.id);
  if(prior&&data.projectPort&&prior.projectPort!==data.projectPort&&
     !window.confirm('确认更换项目端口？网页原地址下的本地存储不会自动迁移，请先备份项目数据。'))return;
  const saved=await api('save',data);
  if(!data.id&&data.kind==='link'&&android?.feedbackAdd===true)location.href='qitai://feedback-add';
  dialog.close();
  if(!data.id){page='home';filter='';}
  await refresh(true);
  notice(data.id?'已保存修改':'已添加「'+saved.item.name+'」'+(state.local&&!saved.item.shared?'，仅电脑可见':'，已配对设备可见'));
}
async function selectFile(kind,form){
  const {path}=await api('pick',{kind});
  if(!path||!form.isConnected) return;
  form.elements[kind==='script'?'script':'path'].value=path;
  if(kind==='script') form.elements.script.dispatchEvent(new Event('input'));
}
function confirmAction(title,detail,label,command,id=''){
  present(title,`<p class="explain">${esc(detail)}</p><div class="footer">${btn('close',null,'取消','soft')}${btn(command,null,esc(label),'primary destructive',`data-id="${id}"`)}</div>`);
}

// Visits are independent from phone pairing. Never put visitor URLs in browser storage.
const visitorTime=seconds=>new Date(seconds*1000).toLocaleString('zh-CN',{hour12:false});
const visitorUntil=seconds=>seconds?visitorTime(seconds)+' 到期':'长期有效';
const visitorAttr=id=>`data-visitor="${esc(id)}"`;
const lifetimeOptions=[
  [900,'15 分钟'],[3600,'1 小时'],[7200,'2 小时'],[86400,'1 天'],[604800,'7 天'],['custom','自定义时间'],[0,'长期有效']
];
function lifetimeFields(){
  return `<label class="field"><span>有效期</span><select name="lifetime">
    ${lifetimeOptions.map(([seconds,title])=>`<option value="${seconds}" ${seconds===3600?'selected':''}>${title}</option>`).join('')}
    </select></label>
    <label class="field" hidden><span>到期时间（电脑当地时间）</span><input name="deadline" type="datetime-local" disabled></label>`;
}
function bindLifetime(form){
  const {lifetime,deadline}=form.elements;
  lifetime.onchange=()=>{
    const custom=lifetime.value==='custom';
    deadline.closest('label').hidden=deadline.disabled=!custom;
    deadline.required=custom;
  };
}
function lifetime(form){
  const {lifetime,deadline}=form.elements;
  if(lifetime.value!=='custom')return Number(lifetime.value);
  const seconds=Math.ceil((new Date(deadline.value).getTime()-Date.now())/1000);
  if(!Number.isFinite(seconds)||seconds<60)throw new Error('请选择至少 1 分钟后的到期时间。');
  return seconds;
}
async function copyVisitor(){
  const input=$('#visitor-url');
  const copied=input.dataset.preview?'本机预览链接已复制，仅这台电脑可用':'体验链接已复制';
  try{
    await navigator.clipboard.writeText(input.value);
    notice(copied);
  }catch{
    input.focus();input.select();
    try{if(document.execCommand('copy')){notice(copied);return;}}catch{}
    notice('链接已选中，请手动复制');
  }
}

const temporaryAccess=value=>value==='quick'||value==='official';
function visitorMode(mode,ip,provider){
  if(mode==='quick'&&provider==='official')return '栖台官方 HTTPS · 内测';
  return mode==='quick'?'临时公网链接':mode==='fixed'?'专用 HTTPS 域名':
    ip==='127.0.0.1'?'仅本机预览':ip?.startsWith('100.')?'私有组网':'局域网';
}
function visitorLifetime(form,quick,single=false){
  const seconds=lifetime(form);
  if(single&&(seconds<60||seconds>900))throw new Error('单人链接有效期为 1 至 15 分钟。');
  if(form.elements.access?.value==='official'&&(!seconds||seconds>7200))throw new Error('官方内测链接最长有效期为 2 小时。');
  if(seconds>31536000)throw new Error('自定义时间最多 365 天，或选择长期有效。');
  if(quick&&(!seconds||seconds>86400))throw new Error('临时公网链接最长有效期为 24 小时。');
  return seconds;
}
function bindVisitorLifetime(form,quick,single=false){
  const choice=form.elements.lifetime;
  const max=single?900:form.elements.access?.value==='official'?7200:86400;
  for(const option of choice.options){
    const seconds=Number(option.value);
    option.disabled=quick&&(!seconds||seconds>max)&&option.value!=='custom';
  }
  if(choice.selectedOptions[0]?.disabled)choice.value=single?'900':'3600';
  choice.onchange();
}
function serviceConsent(target,managed){
  return `<div class="visitor-notice">
    <strong>访客可使用端口 ${esc(target)} 的全部接口</strong>
    <p class="hint">首页路径只决定打开哪一页。访客可能提交、修改或删除数据。请用低权限演示服务和测试数据，关闭调试、管理及文件浏览功能。</p>
    ${check('serviceConfirmed',managed?'我已核对端口，允许栖台启动或复用此服务并分享':'我已核对端口，允许分享该端口上运行的服务',false)}
  </div>`;
}
function publicServiceConsent(){
  return `<strong>确认允许公网访问</strong>
    <p class="hint">服务应只监听本机回环地址。Cloudflare 会转发网页和接口数据。撤销链接无法撤回已完成的操作。</p>
    ${check('publicConfirmed','我同意通过 Cloudflare 临时向公网开放此展示端口',false)}`;
}
function bindServiceAccess(form){
  const {access,serviceGate,password,limit,lifetime,publicConfirmed,serviceConfirmed}=form.elements;
  const gate=$('#service-gate');
  const passwordTools=$('#visitor-password-tools');
  window.QitaiDesktop?.servicePassword?.(form,passwordTools);
  function reset(){
    serviceConfirmed.checked=publicConfirmed.checked=false;
  }
  let wasOfficial=false;
  function configure(){
    const online=temporaryAccess(access.value),official=access.value==='official';
    const wasOnline=!gate.disabled;
    if(online!==wasOnline||wasOfficial!==official){
      password.value='';
      form.elements.deadline.value='';
      lifetime.value=online?'900':'3600';
      limit.value=online?'1':'';
    }
    wasOfficial=official;
    if(!online)serviceGate.value='single';
    const single=online&&serviceGate.value==='single';
    gate.hidden=gate.disabled=!online;
    password.closest('.field-pair').hidden=password.disabled=limit.disabled=single;
    password.required=!single;
    limit.required=online&&!single;
    limit.max=online?(official?'10':'20'):'1000';
    limit.placeholder=online?'1 至 '+limit.max:'不限';
    passwordTools.hidden=!online||single;
    $('#visitor-count-tip').hidden=single;
    $('#service-mode-info').textContent=single
      ?'无需密码。首个点「打开项目」的浏览器占用唯一名额，最长 15 分钟。请私发完整链接，勿自行打开测试。'
      :(official?'限 1 至 10 位访客，最长 2 小时。':'限 1 至 20 位访客，最长 24 小时。')+'请先记下密码，创建后无法查看。链接和密码请分开发送。';
    if(single){
      password.value='';
      limit.value='1';
      lifetime.value='900';
    }
    bindVisitorLifetime(form,online,single);
    reset();
  }
  gate.onchange=configure;
  form.addEventListener('input',event=>{
    if(temporaryAccess(access.value)&&['path','limit','lifetime','deadline','password'].includes(event.target.name))reset();
  });
  return configure;
}
function visitorCall(action,data={},timeout){
  return api('visitor/'+(state.local?'':'phone-')+action,data,timeout);
}
async function visitorPermissions(it,info){
  if(!state.local||!it)return;
  const frame=$('#dialog header');
  const opts=info||await api('visitor/permissions',{id:it.id});
  if(!frame?.isConnected)return;
  const noDevices='请先用手机配对，再为它开启分享。';
  const help=it.kind==='service'?'访客可以操作整个展示端口，请只授权低权限演示服务。':'访客可以保存已加载的内容。';
  present('授权手机',`<div id="visitor-access" data-project="${esc(it.id)}">
    <h3>${esc(it.name)}</h3>
    <p class="hint">仅对本项目生效。手机每次创建都要确认，链接最长 24 小时，最多 20 人。变更权限将撤销该手机为此项目创建的链接。</p>
    <p class="hint">${help}${opts.public?'公网体验会通过 Cloudflare 转发。':'栖台代启的服务仅可授权私网。'}</p>
    ${!opts.enabled?'<p class="hint">请先在项目编辑页允许手机访问。导入的副本不能转授权。</p>':
    opts.devices.map(d=>`<form class="visitor-form" data-device="${esc(d.id)}">
      <label class="field"><span>${esc(d.name)} · ${visitorTime(d.since)} 配对</span>
        <select name="scope">
          <option value="off">不允许分享</option>
          <option value="private" ${d.scope==='private'?'selected':''}>仅当前私网</option>
          ${opts.public?`<option value="public" ${d.scope==='public'?'selected':''}>私网和临时公网 HTTPS</option>`:''}
        </select></label>
      <button class="primary" type="button" data-do="visitor-grant" disabled>保存权限</button>
    </form>`).join('')||`<p class="hint">${noDevices}</p>`}
  </div>`,'visitor-permission-back','editor');
  for(const form of document.querySelectorAll('#visitor-access form')){
    const select=form.elements.scope,button=$('button',form);
    const device=opts.devices.find(d=>d.id===form.dataset.device);
    select.onchange=()=>{button.disabled=select.value===device.scope;};
    button.onclick=async event=>{
      event.stopPropagation();
      const scope=select.value;
      if(!confirm(`将「${device.name}」对「${it.name}」的分享权限改为「${select.selectedOptions[0].textContent}」？已有的手机体验链接会失效。`))return;
      select.disabled=button.disabled=true;
      try{
        const next=await api('visitor/authorize',{id:it.id,device:device.id,source:opts.source,scope,confirmed:true,publicConfirmed:scope==='public'});
        if(form.isConnected)await visitorPermissions(it,next);
        notice('分享权限已保存');
      }catch(error){notice(error.message);}
      finally{select.disabled=button.disabled=false;}
    };
  }
}
async function visitorForm(it){
  if((!state.local&&!state.phoneVisitors)||!it||!['static','service'].includes(it.kind))return;
  const service=it.kind==='service';
  present('临时体验',`<p class="hint" role="status" id="visitor-wait" data-project="${esc(it.id)}">正在检查分享范围…</p>`,'visitor-back','editor');
  const waiting=$('#visitor-wait');
  let preview;
  try{preview=await visitorCall('preview',{id:it.id});}
  catch(error){
    if(waiting.isConnected){
      waiting.textContent=error.message||'暂时无法预览这个项目。';
      waiting.insertAdjacentHTML('afterend',btn('visitor-share','sync','重新检查','soft full',`data-id="${esc(it.id)}"`));
    }
    return;
  }
  if(!waiting.isConnected)return;
  const direct=preview.addresses.filter(a=>a.ip!=='127.0.0.1');
  const quick=preview.quick&&!preview.managed&&!preview.quickReason;
  const official=preview.official===true&&!preview.managed;
  const chooseAccess=official&&!state.local&&!quick&&!direct.length;
  const files=preview.files.map(file=>`<li><span>${esc(file.path)}</span><small>${fileSize(file.size)}</small></li>`).join('');
  present('临时体验',`
    <form id="visitor-create" class="visitor-form" data-project="${esc(it.id)}" data-preview="${esc(preview.preview)}" autocomplete="off">
      <div class="summary">${emblem(it)}<div>${esc(it.name)}
        <small>访客用浏览器打开，无需配对或安装 App。</small>
      </div></div>
      ${state.local?actionRow('visitor-permissions','phone','授权手机','按设备设置此项目的私网或公网分享权限',`data-id="${esc(it.id)}"`):'<p class="hint">手机分享期间请保持电脑在线。有效期和人数以所选方式为准。</p>'}
      ${service?`<p class="hint">${preview.managed?'由栖台启动的服务仅支持本机和私网。公网体验请单独运行专用展示服务，再按端口接入。':
        '请保持电脑和服务在线。朋友不在同一网络时，可选公网 HTTPS。'}</p>
        ${field('path','访客进入后的首页',preview.path,'/demo/',512,'required autocapitalize="none" spellcheck="false"')}
        <p class="hint">以 / 开头，不含查询参数。服务项目不提供 ZIP 下载。</p>`:`<details class="visitor-files">
        <summary>查看可访问文件 · ${preview.files.length} 个 · ${fileSize(preview.size)} ${icon('down',17)}</summary>
        <ul tabindex="0" aria-label="可访问文件">${files}</ul>
      </details>
      <p class="hint">只分享清单内的路径，同名文件修改后访客可看到新内容。请先检查是否含有私密资料。</p>`}
      <label class="field"><span>访客如何访问</span>
        <select name="access" required aria-describedby="visitor-network">
          ${chooseAccess?'<option value="" selected disabled>请选择访问方式</option>':''}
          ${state.local?'<option value="127.0.0.1">仅本机预览 · 用于测试</option>':''}
          ${direct.map(a=>`<option value="${esc(a.ip)}">${esc(a.label)} · ${esc(a.ip)}</option>`).join('')}
          ${service&&preview.managed?'':`<option value="quick" ${quick?(state.local?'':'selected'):'disabled'}>临时公网 HTTPS · ${quick?'Cloudflare':service||preview.quickReason?'暂不可用':'未找到 cloudflared'}</option>`}
          ${official?'<option value="official">栖台官方 HTTPS · 内测</option>':''}
          ${service||!state.local?'':'<option value="fixed">专用 HTTPS 域名 · 已配置隧道</option>'}
        </select>
      </label>
      <p id="visitor-network" class="hint" role="status"></p>
      ${!official&&!preview.managed&&preview.officialReason?`<p class="hint" id="visitor-official-reason">${esc(preview.officialReason)}</p>`:''}
      ${!preview.managed&&!quick&&!official?`<p class="hint" id="service-quick-reason">${esc(preview.quickReason||'请在电脑上安装 cloudflared，确认系统能找到它，然后重启栖台。')}</p>`:''}
      ${service?`<fieldset id="service-gate" disabled hidden aria-describedby="service-mode-info">
        <legend>访客验证方式</legend>
        <div>
          <label><input type="radio" name="serviceGate" value="single" checked>单人链接</label>
          <label><input type="radio" name="serviceGate" value="password">独立密码</label>
        </div>
        <p id="service-mode-info" class="hint" role="status"></p>
      </fieldset>`:''}
      <label class="field" hidden><span>专用 HTTPS 地址</span>
        <input name="origin" type="url" disabled placeholder="https://demo.example.com" autocapitalize="none" maxlength="270">
      </label>
      ${lifetimeFields()}
      <div class="field-pair">
        ${service?field('password','访问密码（必填）','','8 至 64 个字符',64,'type="password" required minlength="8" autocomplete="new-password"'):
          field('password','访问密码（可选）','','4 至 64 个字符',64,'type="password" minlength="4" autocomplete="new-password"')}
        <label class="field"><span>最多访客数</span><input name="limit" type="number" inputmode="numeric" min="1" max="1000" placeholder="不限"></label>
      </div>
      ${service?'<div id="visitor-password-tools" hidden></div>':''}
      <p id="visitor-count-tip" class="hint">按浏览器计数，换设备或清除 Cookie 可能占用新名额。</p>
      ${service?serviceConsent(preview.target,preview.managed):!state.local?'':check('download','允许打包下载 ZIP',false,'即使关闭，访客仍可保存浏览器已加载的内容。')}
      <div id="visitor-confirm" class="visitor-notice" hidden>
        ${service?publicServiceConsent():`<strong>即将开放公网访问</strong>
        <p class="hint">链接可转发。建议设置密码并单独告知访客。撤销链接无法收回已保存的内容。</p>
        ${check('publicConfirmed','我已检查文件，同意通过公网分享此项目',false)}`}
      </div>
      <div class="footer">${btn('visitor-list','link','管理链接','soft')}
        <button type="submit" class="primary">生成体验链接</button></div>
    </form>`,'visitor-back','editor');
  const form=$('#visitor-create');
  const {access,origin,publicConfirmed,serviceConfirmed,download,limit,lifetime,deadline}=form.elements;
  if(serviceConfirmed)serviceConfirmed.required=true;
  bindLifetime(form);
  if(!state.local)form.elements.lifetime.value='900';
  const configureService=service?bindServiceAccess(form):null;
  let wasOfficial=false;
  access.onchange=()=>{
    const quick=temporaryAccess(access.value),fixed=access.value==='fixed',usingOfficial=access.value==='official';
    origin.closest('label').hidden=origin.disabled=!fixed;
    origin.required=fixed;
    $('#visitor-confirm').hidden=publicConfirmed.disabled=!(quick||fixed);
    publicConfirmed.required=quick||fixed;
    publicConfirmed.checked=false;
    if(service)configureService();
    else{
      if(usingOfficial!==wasOfficial){
        lifetime.value=usingOfficial||!state.local?'900':'3600';
        deadline.value='';
        limit.value=usingOfficial||!state.local?'1':'';
      }
      if(download){
        if(usingOfficial)download.checked=false;
        download.closest('label').hidden=download.disabled=usingOfficial;
      }
      bindVisitorLifetime(form,quick||!state.local);
      limit.max='1000';
      limit.required=false;
      limit.placeholder='不限';
    }
    wasOfficial=usingOfficial;
    if(!state.local||usingOfficial){
      limit.max=usingOfficial?'10':'20';
      limit.required=!limit.disabled;
      limit.placeholder='1 至 '+limit.max;
      if(!limit.value)limit.value='1';
      if(service&&!quick)bindVisitorLifetime(form,true);
      $('button[type="submit"]',form).disabled=!access.value;
    }
    $('button[type="submit"]',form).textContent=access.value==='127.0.0.1'?'生成本机预览链接':'生成体验链接';
    $('#visitor-network').textContent=!access.value?(chooseAccess?'请选择访问方式并确认公开范围。':'没有可用网络。请在电脑检查手机访问与分享授权。'):
      usingOfficial?'官方服务分配独立 HTTPS 地址，Cloudflare 转发访问请求。请保持电脑在线。内测最长 2 小时、最多 10 人，不提供打包下载。':
      quick&&service?'访客用浏览器打开，无需安装栖台或加入私网。隧道断开后需要恢复并重发链接。':
      quick?'电脑与 Cloudflare 隧道需要保持在线，最长 24 小时。重启后需要恢复链接并重新发送。':
      fixed?'请为这个项目单独使用一个域名。创建后将隧道指向专用端口，保持原始 Host。':
      access.value==='127.0.0.1'?'仅这台电脑可用。发给朋友请改选同一私网或可用的公网方式。':
      '仅限能访问所选网络的访客。HTTP 请仅用于可信网络，分享期间需要保持电脑在线。';
  };
  origin.oninput=()=>{publicConfirmed.checked=false;};
  access.onchange();
  if(!service)window.QitaiDesktop?.templates(form);
}
async function visitorSave(form){
  const {access,origin,password,limit,download,publicConfirmed,serviceConfirmed}=form.elements;
  const official=access.value==='official';
  const mode=temporaryAccess(access.value)?'quick':access.value==='fixed'?'fixed':'direct';
  if(mode!=='direct'&&!publicConfirmed.checked)throw new Error('请先确认公网分享。');
  const publicService=!!serviceConfirmed&&mode==='quick';
  const single=publicService&&form.elements.serviceGate.value==='single';
  const data={id:form.dataset.project,preview:form.dataset.preview,mode,
    ip:mode==='direct'?access.value:'127.0.0.1',origin:mode==='fixed'?origin.value.trim():'',
    publicConfirmed:mode!=='direct'&&publicConfirmed.checked,ttl:visitorLifetime(form,mode==='quick'||!state.local,single),
    password:single?'':password.value,limit:single?1:Number(limit.value),download:!official&&!!download?.checked};
  if(official){
    if(!Number.isInteger(data.limit)||data.limit<1||data.limit>10)throw new Error('官方内测链接请填写 1 至 10 位访客。');
    data.provider='official';
  }
  if(serviceConfirmed){
    if(!serviceConfirmed.checked)throw new Error('请确认端口上的服务适合分享。');
    if(!single&&password.value.trim().length<8)throw new Error('请设置至少 8 个字符的访问密码。');
    if(publicService){
      data.singleUse=single;
      if(!Number.isInteger(data.limit)||data.limit<1||data.limit>20)throw new Error('请填写 1 至 20 的访客人数。');
    }
    data.path=form.elements.path.value.trim();
    data.serviceConfirmed=true;
  }
  await visitorChange('create',data,form);
}

const visitorStates={pending:'等待公网生效',active:'分享中',offline:'未连接',expired:'已过期',revoked:'已撤销'};
function visitorStatus(item){
  return item.expires&&item.expires<=Date.now()/1000&&item.status!=='revoked'?'expired':item.status;
}
function visitorSummary(row){
  const status=row.status==='offline'&&row.phase==='failed'?'公网验证失败':visitorStates[visitorStatus(row)]||'未连接';
  const gate=row.kind==='service'&&row.mode==='quick'?(row.singleUse?' · 单人链接':' · 独立密码'):'';
  return `${status} · ${visitorMode(row.mode,row.ip,row.provider)}${gate} · ${row.count} 位访客`;
}
// Only poll the open view. Never retry a create request or request another device's links.
function watchVisitors(update){
  const frame=$('#dialog header'),local=state.local;
  const current=()=>dialog.open&&frame.isConnected&&state?.local===local&&
    (local||state.phoneVisitors)&&!dialog.dataset.submitting&&!$('[aria-busy=true]',dialog);
  let busy=false;
  inviteTimer=setInterval(async()=>{
    if(document.hidden||busy||!current())return;
    busy=true;
    let items;
    try{
      ({items}=await visitorCall('list',{},10000));
    }catch(error){
      if(current()){
        const message=$('#visitor-refresh-state');
        message.hidden=false;
        message.textContent=error.message==='PAIR'?'配对已失效，请重新连接电脑。':'暂时无法刷新，正在重试。请保持电脑在线。';
        if(error.message==='PAIR')clearInterval(inviteTimer);
      }
      return;
    }finally{busy=false;}
    if(!current())return;
    $('#visitor-refresh-state').hidden=true;
    update(items);
  },2500);
}
function visitorWaitingTime(seconds){
  const n=Math.max(0,Math.floor(seconds)||0);
  return n>=60?n%60?Math.floor(n/60)+' 分 '+n%60+' 秒':n/60+' 分钟':n+' 秒';
}
function visitorProgress(row){
  const panel=$('#visitor-pending');
  panel.dataset.phase=row.phase||'verify';
  $('#visitor-phase').textContent=({dns:'等待公网域名解析',verify:'正在验证公网入口',retry:'正在重试公网连接'})[row.phase]||'正在准备公网链接';
  $('#visitor-diagnostic').textContent=row.diagnostic||'公网验证通过后即可复制链接或扫码。';
  $('#visitor-waited').textContent='已等待 '+visitorWaitingTime(row.waited);
}
async function visitorList(selected=''){
  if(!state.local&&!state.phoneVisitors)return;
  if(!dialog.open)present('体验链接','<p class="hint" role="status">正在读取体验链接…</p>');
  const frame=$('#dialog header');
  let items;
  try{({items}=await visitorCall('list'));}
  catch(error){
    if(dialog.open&&frame?.isConnected)throw error;
    return;
  }
  if(!dialog.open||!frame?.isConnected||dialog.dataset.submitting)return;
  if(selected){
    const item=items.find(row=>row.id===selected);
    if(item){visitorDetail(item);return;}
  }
  renderVisitorList(items);
}
function renderVisitorList(items){
  const waiting=items.filter(row=>row.status==='pending');
  present('体验链接',`
    <div class="visitor-list-head"><h3>${state.local?'全部链接':'我发出的链接'} · ${items.length}</h3>${ib('visitor-list','sync','刷新链接列表')}</div>
    ${waiting.length?'<p id="visitor-refresh-state" class="hint" role="status" hidden></p>':''}
    ${items.length?items.map(row=>actionRow('visitor-detail',visitorStatus(row)==='active'?'link':'recent',row.name,
      visitorSummary(row)+' · '+visitorTime(row.created)+' 创建',visitorAttr(row.id))).join(''):
      `<div class="empty welcome"><span class="welcome-icon">${icon('link',32)}</span><h3>还没有体验链接</h3>
        <p class="hint">打开在线项目右侧的「⋯」，选择「${state.local?'临时体验':'分享体验链接'}」。${state.local?'网站链接不支持临时体验。':'首次使用请在电脑「临时体验 → 授权手机」开启权限。'}</p></div>`}
    ${btn('home','grid','浏览我的项目','soft full')}`,page==='shares'?'shares':'settings','editor');
  if(waiting.length)watchVisitors(next=>{
    if(waiting.some(row=>!next.some(item=>item.id===row.id&&item.status==='pending'))){
      const top=dialog.scrollTop;
      renderVisitorList(next);
      dialog.scrollTop=top;
    }
  });
}
function visitorDetail(row){
  const attr=visitorAttr(row.id);
  const status=visitorStatus(row),active=status==='active',offline=status==='offline';
  const it=byId(row.project),publicLink=row.mode!=='direct',service=row.kind==='service';
  const quickService=service&&row.mode==='quick',official=row.mode==='quick'&&row.provider==='official';
  const visits=row.count+(row.limit?' / '+row.limit:'')+' 位访客 · 共进入 '+row.visits+' 次';
  const events=(row.events||[]).slice().sort((a,b)=>b.at-a.at).map(event=>
    `<li><span>${esc(event.action)}</span><time>${visitorTime(event.at)}</time></li>`).join('');
  const pending=status==='pending',failed=offline&&row.phase==='failed';
  const expiry=pending&&!row.expires?'验证通过后开始计时'+(row.duration?' · '+visitorWaitingTime(row.duration):''):
    row.mode==='quick'&&!row.expires?'未生效':
    status==='expired'?'已于 '+visitorTime(row.expires)+' 到期':visitorUntil(row.expires);
  const hint=row.mode==='fixed'?`请将 ${row.origin} 的专用隧道转发到 http://127.0.0.1:${row.port}，保留原始 Host。禁止转发栖台管理端口。`:
    quickService&&row.singleUse?'请私发完整链接。首个点「打开项目」的浏览器可用，其他浏览器不能进入。请保持电脑和服务在线。':
    official?'请保持电脑在线。链接到期或连接中断后，请重新创建并私发新链接。':
    quickService?'请保持电脑、服务和隧道在线，恢复后请重新发送链接。':
    row.mode==='quick'?'临时公网链接需要保持电脑和隧道在线。重启或恢复后请重新复制。':
    row.ip==='127.0.0.1'?'仅限这台电脑预览，其他设备无法使用。':'访客需能访问所选网络。分享期间请保持电脑在线。';
  const onlyHere=!publicLink&&row.ip==='127.0.0.1';
  present(active?(onlyHere?'仅本机预览':'分享链接'):visitorStates[status]||'体验链接',`
    <div class="visitor-meta-wrap" data-status="${esc(status)}" data-mode="${esc(row.mode)}" data-target="${service?esc(row.target):''}" data-managed="${!!row.managed}">
      <div class="summary">${it?emblem(it):icon('link')}<div>${esc(row.name)}
        <small>${esc(visitorSummary(row))}</small></div>${ib('visitor-detail','sync','刷新访问记录','',attr)}</div>
      ${pending?`<div id="visitor-pending" class="visitor-notice">
        <strong id="visitor-phase" role="status"></strong>
        <p id="visitor-diagnostic" class="hint"></p>
        <small id="visitor-waited"></small>
        <p class="hint">请保持电脑在线，无需重新生成。最多等待 15 分钟，可以先关闭此页，稍后到「${state.local?'体验链接':'我发出的体验链接'}」查看。</p>
        <p id="visitor-refresh-state" class="hint" role="status" hidden></p>
      </div>${actionRow('visitor-revoke','stop','撤销链接','停止等待并关闭本次分享',attr)}`:''}
      ${active&&row.url?`<div class="visitor-qr">
        ${row.mode==='quick'?(row.verified?'<p class="hint" id="visitor-ready" role="status">创建时电脑已验证公网邀请页。访客手机能否打开，需在手机上确认。</p>':'<p class="hint">当前电脑端尚未验证公网入口，临时域名可能需要几分钟才生效。</p>'):''}
        ${row.ip==='127.0.0.1'&&!publicLink?'':`<canvas id="visitor-qr" aria-label="体验链接二维码"></canvas>`}
        <div class="visitor-url"><input aria-label="体验链接" id="visitor-url" ${onlyHere?'data-preview="true"':''} value="${esc(row.url)}" readonly>
          ${btn('visitor-copy','copy',onlyHere?'复制预览链接':'复制链接','primary')}</div>
        ${publicLink?`<details class="visitor-files" id="visitor-open-help">
          <summary>用微信打开${icon('down',17)}</summary>
          <p class="hint">让好友用微信扫码，或点「复制链接」私发给好友。好友在聊天中点开原链接，确认项目名后点「打开项目」。只查看邀请页不占名额。</p>
          <p class="hint">连接中断可在邀请页点「重新连接」。若链接不完整，请重新扫码或在邀请页粘贴原链接（含 # 后的内容）。</p>
          <p class="hint">遇到风险提示请停止并核实来源。若网页一直空白，可用手机系统浏览器检查原链接。请勿转发打开后地址栏里的网址。</p>
        </details>`:''}
        <p class="hint">${esc(hint)}${row.protected?' 请将密码单独告知访客。':''}</p>
      </div>`:''}
      ${offline&&row.diagnostic?`<p id="visitor-diagnostic" class="hint" role="status">${esc(row.diagnostic)}</p>`:''}
      ${offline?`<p class="hint visitor-notice">${failed?'公网验证失败。':'链接目前不可访问。'}${official||row.fromPhone||row.unpublished?'请重新创建并发送新链接。':service?'检查服务后恢复，并重新发送新链接。':row.mode==='quick'?'恢复后会生成新地址，请发给访客。':'请确认网络和访问地址可用后恢复。'}</p>`:''}
      ${row.mode==='fixed'&&['expired','revoked'].includes(status)?
        `<p class="hint visitor-notice">请在隧道服务中移除 ${esc(row.origin)} 对应的外部转发。</p>`:''}
      <dl class="visitor-meta">
        <dt>有效期</dt><dd>${expiry}</dd>
        <dt>访问范围</dt><dd>${service?`端口 ${esc(row.target)} 的全部接口`:`${row.files} 个文件 · ${fileSize(row.size)} · ${row.download?'可下载 ZIP':'在线体验'}`}</dd>
        ${service?`<dt>进入首页</dt><dd>${esc(row.path)}</dd>`:''}
        <dt>访问密码</dt><dd>${row.protected?'已设置':quickService&&row.singleUse?'凭单人链接进入':'未设置'}</dd>
        <dt>访问统计</dt><dd>${visits}</dd>
        <dt>最近访问</dt><dd>${row.last?visitorTime(row.last):'暂无'}</dd>
      </dl>
      <details><summary>访问记录 ${icon('down',17)}</summary>
        ${events?`<ul class="visitor-events">${events}</ul>`:'<p class="hint">暂无访问记录</p>'}
      </details>
      ${quickService&&active?'<p class="hint">到期自动关闭。如需继续体验，请重新创建链接。</p>':''}
      ${offline&&(official||row.unpublished)&&it?actionRow('visitor-share','add','创建新链接','',`data-id="${esc(it.id)}"`):''}
      ${offline&&!official&&!row.unpublished&&state.local&&!row.fromPhone?actionRow('visitor-resume','play','恢复分享','',attr):''}
      ${active&&!official&&state.local&&!row.fromPhone&&!quickService?actionRow('visitor-update','recent','修改有效期','',attr):''}
      ${active&&!official&&state.local&&!row.fromPhone?actionRow('visitor-rotate','sync','重新生成链接','原链接和旧访客会话将失效',attr):''}
      ${pending?'':active||offline?actionRow('visitor-revoke','stop','撤销链接','',attr):it?actionRow('visitor-share','add','创建新链接','',`data-id="${esc(it.id)}"`):''}
    </div>`,'visitor-list','editor');
  if(pending){
    visitorProgress(row);
    watchVisitors(items=>{
      const next=items.find(item=>item.id===row.id);
      if(!next)renderVisitorList(items);
      else if(next.status==='pending')visitorProgress(next);
      else visitorDetail(next);
    });
  }
  if(active&&row.expires){
    const card=$('.visitor-meta-wrap');
    inviteTimer=setInterval(()=>{
      if(card.isConnected&&visitorStatus(row)==='expired')visitorDetail(row);
    },1000);
  }
  const canvas=$('#visitor-qr');
  if(canvas){
    try{window.drawQR(canvas,row.url);}
    catch{canvas.hidden=true;notice('二维码暂不可用，请复制链接。');}
  }
}
function visitorBack(){
  const item=byId($('#visitor-create, #visitor-wait')?.dataset.project);
  if(item)options(item);else dialog.close();
}
function visitorConfirm(op,id){
  const {mode,target,managed}=$('.visitor-meta-wrap').dataset;
  const confirmService=target&&(op==='resume'||(mode==='quick'&&op==='rotate'));
  const quick=mode==='quick';
  const confirmPublic=quick&&(op==='resume'||op==='rotate');
  const [title,explain,action]={
    rotate:['重新生成体验链接？','旧链接和已进入的访客会话将立即失效，访客名额重新计算。','重新生成'],
    revoke:['撤销体验链接？','访客将无法继续访问，已保存的内容无法收回。'+
      (mode==='fixed'?'请同时在隧道服务中移除该域名的外部转发。':'电脑项目和手机配对不会改变。'),'撤销链接'],
    resume:['恢复分享？',confirmService?'恢复后将重新核验服务并更换链接，请重新发送给访客。':quick?'将重新启动临时隧道。访客需使用新地址。':'恢复所选地址和端口的访客访问。','恢复分享'],
    update:['修改有效期','选择新的剩余时长，保存后从现在开始计算。','保存修改']
  }[op];
  present(title,`<form class="visitor-form" id="visitor-change" ${visitorAttr(id)} data-op="${op}" data-quick="${quick}">
    <p class="explain">${explain}</p>
    ${op==='update'?lifetimeFields():''}
    ${confirmService?serviceConsent(target,managed==='true'):''}
    ${confirmPublic?`<div class="visitor-notice">${confirmService?publicServiceConsent():check('publicConfirmed','我同意通过公网继续分享此项目',false)}</div>`:''}
    <div class="footer">${btn('visitor-return',null,'取消','soft')}
      <button type="submit" class="primary ${op==='revoke'?'destructive':''}">${action}</button></div>
    </form>`,'visitor-return','editor');
  const form=$('#visitor-change');
  if(confirmPublic)form.elements.publicConfirmed.required=true;
  if(confirmService)form.elements.serviceConfirmed.required=true;
  if(op==='update'){bindLifetime(form);bindVisitorLifetime(form,quick);}
}
async function visitorEdit(form){
  const {op,visitor:id,quick}=form.dataset;
  const data={id};
  if(op==='update')data.ttl=visitorLifetime(form,quick==='true');
  if(form.elements.publicConfirmed)data.publicConfirmed=form.elements.publicConfirmed.checked;
  if(form.elements.serviceConfirmed)data.serviceConfirmed=form.elements.serviceConfirmed.checked;
  await visitorChange(op,data,form);
}
async function visitorChange(op,data,form){
  if(dialog.dataset.submitting||form.inert)return;
  const creating=op==='create'&&data.mode==='quick';
  const submit=$('[type=submit]',form);
  const label=submit.textContent;
  if(creating){
    // Establishing the tunnel is bounded separately from background verification.
    submit.textContent='正在建立公网隧道…';
    form.insertAdjacentHTML('afterend',`<p id="visitor-creating" role="status" class="hint">正在建立公网隧道，通常需要几秒。关闭此页不会取消申请，请稍后在「${state.local?'体验链接':'我发出的体验链接'}」查看。</p>`);
    $('#visitor-creating').scrollIntoView({block:'nearest'});
  }else{
    dialog.dataset.submitting='true';
    dialog.oncancel=event=>event.preventDefault();
    submit.textContent='正在处理…';
    $('header',dialog).inert=true;
  }
  form.inert=true;
  let result;
  try{
    result=await visitorCall(op,data);
  }catch(error){
    if(!dialog.open||!form.isConnected)return;
    if(creating&&(error.offline||error.incomplete)){
      throw new Error('未收到电脑的完整回复。请先点「管理链接」确认是否已创建，避免重复分享。');
    }
    throw error;
  }finally{
    if(!creating){
      delete dialog.dataset.submitting;
      dialog.oncancel=null;
    }
    if(form.isConnected){
      if(creating)$('#visitor-creating')?.remove();
      else $('header',dialog).inert=false;
      form.inert=false;
      submit.textContent=label;
    }
  }
  if(dialog.open&&form.isConnected)visitorDetail(result.item);
}

const feedbackURL='https://feedback.rehtd.top/';
function feedbackEntry(){
  return android?btn('feedback',null,'使用反馈与建议','quiet full'):
    '<a class="feedback-link" href="'+feedbackURL+'" rel="noopener noreferrer" target="_blank">使用反馈与建议 ↗</a>';
}
function feedbackPanel(back='settings'){
  if(android){
    location.href=android.feedback===true?'qitai://feedback':'qitai://browser?url='+encodeURIComponent(feedbackURL);
    return;
  }
  const local=state?.local===true;
  const diagnostic=local?{
    edition:state.bundled?'bundle':'source',access:state.address?'on':'off',
    paired:!!state.devices?.length,hasProjects:!!state.items?.length
  }:null;
  const hint=local?[diagnostic.edition==='bundle'?'电脑安装包':'电脑源码版',experience.platform()==='windows'?'Windows':'其他系统',
    experience.version()&&'v'+experience.version(),diagnostic.access==='on'?'手机访问已开启':'手机访问未开启',
    diagnostic.paired?'已有配对':'无配对',diagnostic.hasProjects?'已有项目':'暂无项目'].filter(Boolean).join(' · '):'';
  present('使用反馈与建议','<div class="help"><p>无需注册。可以告诉我们使用结果、提出建议或评分。提交后请保存私人回执，用它查询回复或撤回反馈。</p></div>'+
    (local?'<label class="check"><input id="include-context" type="checkbox"><span>在反馈页预填版本与脱敏诊断<small>'+esc(hint)+'</small></span></label>'+
    '<p class="hint">勾选后，上述信息会随网址片段交给反馈页，在那里可以移除。提交时需再次勾选才会附上诊断。不会附加日志、项目名、地址或配对码。</p>':'')+
    '<a id="open-feedback" class="feedback-link primary" href="'+feedbackURL+'" rel="noopener noreferrer" target="_blank">打开反馈页 ↗</a>'+
    '<p class="hint">由栖台官方维护，提交后最多保存 90 天。如果无法打开，可到 <a href="https://github.com/rehtd/Qitai/issues/new/choose" rel="noopener noreferrer" target="_blank">GitHub 公开反馈 ↗</a>。请先移除个人信息。</p>',back);
  if(local)$('#include-context').onchange=event=>{
    const context={platform:experience.platform(),version:experience.version(),diagnostic};
    $('#open-feedback').href=feedbackURL+(event.target.checked?'#context='+encodeURIComponent(JSON.stringify(context)):'');
  };
}
// Opt-in, per-browser milestones. No client storage or request is created by default.
// Android owns its separate consent, timers and identifier in native settings.
const experience=(()=>{
  const key='experience-v1',idPattern=/^[0-9a-f]{32}$/;
  const day=()=>Math.floor((Date.now()+28800000)/86400000);
  const platform=()=>/^Win/.test(navigator.platform)?'windows':'other';
  const version=()=>/^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(state?.version)?state.version:'';
  function read(){
    try{
      const s=JSON.parse(preferences.get(key));
      if(!s||typeof s.active!=='boolean'||!idPattern.test(s.client)||!Number.isSafeInteger(s.born))return null;
      if(!s.sent||typeof s.sent!=='object')return null;
      return s;
    }catch{return null;}
  }
  function save(value){
    const raw=value?JSON.stringify(value):'';
    preferences.set(key,raw);
    return preferences.get(key)===raw;
  }
  function fresh(){
    const client=Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,'0')).join('');
    return {client,born:day(),active:true,sent:{}};
  }
  let queue=Promise.resolve();
  function ordered(job){
    // Serialize writes across desktop tabs where available so an in-flight event
    // finishes before the corresponding delete, even on a slow connection.
    queue=queue.then(()=>navigator.locks?navigator.locks.request('qitai-experience',job):job()).catch(()=>false);
    return queue;
  }
  function record(event){
    if(android||!state?.local||!read()?.active)return;
    ordered(async()=>{
      let s=read();
      if(!s?.active)return;
      const today=day();
      if(today-s.born>=30||today<s.born){
        const old=s;
        s=fresh();
        // Keep the retired key locally only for deletion of unexpired events.
        if(today-old.born<60)s.retired=old.client;
        if(!save(s))return;
      }
      const kind=event==='launch'&&s.born<today?'return':event;
      if(s.sent[kind]===today)return;
      // Claim before navigation. The keepalive response may arrive after this document is gone.
      // Never replay a milestone automatically if delivery is uncertain.
      s.sent[kind]=today;
      if(save(s))await api('experience/event',{client:s.client,event:kind,platform:platform(),version:version(),os:''},14000);
    });
  }
  function observe(previous,next){
    if(android||!next.local||!read()?.active)return;
    if(!previous?.local){record('launch');return;}
    if(next.items.some(i=>!previous.items.some(p=>p.id===i.id)))record('add');
    if(next.devices?.some(d=>!previous.devices?.some(p=>p.id===d.id)))record('pair');
  }
  function panel(message=''){
    if(android?.feedbackStats===true){location.href='qitai://feedback-stats';return;}
    if(android||!state?.local)return;
    const s=read();
    const label=!s?'已关闭':s.active?'已开启':'已停止统计，待删除记录';
    present('匿名使用统计','<div id="stats-panel" class="help"><h3>'+label+'</h3>'+
      '<p>自愿参加，默认关闭。开启后帮助我们了解有多少人能顺利添加项目、配对和打开入口。是否参加都不影响使用或提交反馈。</p>'+
      '<p>仅在此浏览器生效。通过电脑端向 feedback.rehtd.top 发送启动、添加项目、配对成功、打开入口和再次使用等事件，以及平台、栖台版本和随机标识。每天每类最多一次，开启时计一次启动。</p>'+
      '<p>不发送项目名、文件、地址、配对凭据或操作内容。网络服务会收到连接 IP。随机标识每 30 天更换，事件保留 30 个自然日。撤回将停止发送并申请删除关联记录。清除浏览器数据后无法再关联删除。</p></div>'+
      (message?'<p class="hint" role="status">'+esc(message)+'</p>':'')+
      (s?btn('stats-off',null,s.active?'关闭并删除统计记录':'重试删除统计记录','soft full'):btn('stats-on',null,'自愿开启匿名统计','primary full')),'settings');
  }
  async function change(enabled){
    if(android||!state?.local)return;
    let s=read();
    if(enabled){
      if(s)return panel();
      if(!save(fresh()))return panel('浏览器无法保存选择，未开启统计。');
      record('launch');
      return panel('可随时回到这里关闭。');
    }
    if(!s)return panel();
    s.active=false;
    if(!save(s))return panel('无法保存关闭选择，请检查浏览器存储权限后重试。');
    const anchor=$('#stats-panel');
    const ok=await ordered(async()=>{
      for(const client of [s.client,s.retired].filter(id=>idPattern.test(id))){
        if((await api('experience/forget',{client},14000)).ok!==true)return false;
      }
      if(read()?.client===s.client)return save(null);
      return true;
    });
    if(anchor?.isConnected&&dialog.open)panel(ok?'统计记录已删除。':'已停止发送，删除未确认。网络恢复后请重试删除。');
  }
  return {platform,version,observe,record,panel,change,status:()=>read()?.active?'已开启':read()?'等待删除':'已关闭'};
})();

function settings(){
  const local=state.local;
  const inbox=window.QitaiInbox&&(state.inbox||android?.inbox);
  const common=[
    local&&actionRow('connect','qr','连接手机',state.address?'已开启 · '+state.address:'扫码配对，使用同一个项目库'),
    local&&window.QitaiOps&&actionRow('support','monitor','连接诊断与反馈','排查配对与手机访问，复制脱敏报告'),
    actionRow('feedback','heart','使用反馈与建议','免注册反馈、评分、查询回复或撤回'),
    local&&state.feedbackAdmin===true&&actionRow('feedback-admin','inbox','反馈管理','查看反馈、回复和使用统计'),
    (local&&!android||android?.feedbackStats===true)&&actionRow('stats','chart','匿名使用统计',android?'管理本机统计授权':'自愿参加 · '+experience.status()),
    local&&actionRow('visitor-list','link','体验链接','查看、复制或撤销给好友的临时分享链接'),
    !local&&state.phoneVisitors&&actionRow('visitor-list','link','我发出的体验链接','管理这台设备分享给好友的访问链接'),
    personalUpgrade()&&actionRow('personal-upgrade','downloads','迁移到新栖台','通过升级助手保留原配对与使用记录'),
    addressChoice(),
    android?.diagnostics&&actionRow('native-diagnose','monitor','连接诊断','检查电脑地址，查找同一局域网的栖台'),
    supportsOffline&&actionRow('downloads','downloads','离线项目','这台手机已保存 '+installed().length+' 个项目'),
    inbox&&actionRow('inbox-settings','inbox','消息与通知','订阅来源、免打扰和锁屏隐私'),
    android&&actionRow('native-update','phone',android.appVersion?'应用更新 · '+android.appVersion:'应用更新',android.unified?'界面来源、版本回退与原生升级':'检查更新与切换版本'),
    local&&window.QitaiGuide?.settingsRows(),
    local&&state.bundled&&actionRow('app-connect','phone','栖台安卓版','扫码安装与配对 · 升级电脑端后自动同步界面'),
    actionRow('privacy','check','数据与隐私','查看手机权限、联网、诊断与分享范围'),
    actionRow('help','book','使用说明','项目接入、手机使用、离线与数据保存')
  ];
  const advanced=[
    local&&window.QitaiGuide?.settingsRows(true),
    local&&window.QitaiDesktop&&actionRow('health','check','系统健康','连接、项目、端口和环境检查'),
    local&&window.QitaiDesktop&&actionRow('history','folder','配置备份','自动保存与恢复预览'),
    local&&window.QitaiMigration&&actionRow('migration','folder','整机备份与迁移','加密导出、检查路径、在新电脑恢复'),
    local&&window.QitaiSmart&&actionRow('smart-scan','scan','扫描与批量添加','选择新项目，按需开启监测'),
    local&&rootAction('settings'),
    local&&actionRow('discover','discover','发现本机项目','查看尚未添加的项目入口'),
    local&&window.QitaiShares&&actionRow('shares','shares','分享中心','管理已发布的项目、收到的副本和订阅'),
    local&&window.QitaiShares&&actionRow('import-link','shares','导入分享','粘贴链接并核对来源'),
    local&&window.QitaiShares&&actionRow('share-clipboard','shares','剪贴板识别','回到栖台时识别复制的分享链接'),
    local&&state.canAutostart&&actionRow('startup','power','登录 Windows 后自动运行','后台启动，不打开浏览器','',`<span role="switch" aria-checked="${state.startup}" aria-label="自动启动" class="switch"></span>`),
    android&&actionRow('native-connect','monitor','更换电脑地址',state.disconnected?'重新填写配对地址或连接另一台电脑':location.host),
    android?.directTransfer&&actionRow('direct','phone','附近直传','发给附近的朋友，导入到对方项目库'),
    android?.shareCenter&&actionRow('received-shares','shares','我收到的','接收分享链接、保存副本和检查更新'),
    !local&&inbox&&!state.disconnected&&actionRow('recent','recent','最近使用'),
    local?actionRow('quit','power','退出栖台','关闭后台服务，手机也会断开'):
      !state.disconnected&&actionRow('forget','phone','断开此设备','下次需重新配对')
  ];
  const developer=local?[
    window.QitaiQuality&&actionRow('quality','chart','自动化测试中心','检测变更、运行测试与查看录屏'),
    !state.bundled&&actionRow('releases','phone','安卓 App 更新','发布签名界面、回退版本、安装与配对'),
    inbox&&actionRow('inbox-admin','code','接入消息源','发送消息、配置定时任务与日报')
  ]:[];
  const group=(id,title,subtitle,rows)=>{
    const html=rows.filter(Boolean).join('');
    if(!html)return '';
    return `<details class="setting-group" id="settings-${id}">
      <summary><span>${title}<small>${subtitle}</small></span>${icon('down',18)}</summary>${html}</details>`;
  };
  const status=local?'本机运行中 · '+location.host:state.disconnected?'未连接电脑':
    '已连接至 '+location.host+(android?.routing?' · '+routeName():'');
  present('设置',`<div class="summary" id="settings-summary"><img src="/icon.svg" width="40" alt="">
      <div>栖台${state.version?' · 电脑端 v'+esc(state.version):''}<small>${esc(status)}</small></div></div>
    <label class="settings-find">${icon('search',18)}<input id="settings-search" type="search" placeholder="搜索所有设置" aria-label="搜索所有设置" autocomplete="off"></label>
    <section id="settings-common" class="setting-group"><h3>常用设置</h3>${common.filter(Boolean).join('')}</section>
    ${group('advanced','高级设置',local?'远程访问、备份、分享中心与项目目录':'设备连接与项目管理',advanced)}
    ${group('developer','开发者工具','运行测试、发布界面或接入消息源',developer)}
    <p id="settings-none" class="hint" role="status" hidden>没有找到匹配的设置，请换个关键词。</p>`);
  const keywords={
    'visitor-list':'访客 好友 朋友 分享体验链接 临时体验 公网 撤销 授权',
    support:'故障 诊断 报告 反馈 配对 帮助 连不上',
    feedback:'建议 问题 反馈 回执',stats:'隐私 撤回 统计 关闭 参加',
    connect:'二维码 扫码 安卓 手机 配对 连接 局域网 Wi-Fi',
    'remote-guide':'异地 外网 Tailscale 组网 远程',
    'native-update':'下载 新版 APK 升级 更新',
    'native-diagnose':'断线 连接失败 搜索电脑',
    'smart-scan':'发现项目 扫描目录',
    'inbox-settings':'推送 接收提醒',
    shares:'发送项目 复制项目 分享项目副本 订阅'
  };
  const search=$('#settings-search');
  const groups=$$('.setting-group',dialog);
  let expanded=null;
  search.oninput=()=>{
    const term=search.value.trim().toLowerCase();
    if(term&&!expanded)expanded=new Set(groups.filter(el=>el.open));
    for(const el of groups){
      const entries=$$('button.action',el);
      const match=$('summary span,h3',el)?.firstChild?.textContent.includes(term);
      for(const row of entries){
        const words=row.textContent+' '+(keywords[row.dataset.do]||'');
        row.hidden=!!term&&!match&&!words.toLowerCase().includes(term);
      }
      el.hidden=entries.every(row=>row.hidden);
      if(el.tagName==='DETAILS')el.open=term?!el.hidden:!!expanded?.has(el);
    }
    $('#settings-none').hidden=groups.some(el=>!el.hidden);
    if(!term)expanded=null;
  };
}
async function releasePanel(){
  const r=await api("mobile/status");
  const devices=state.devices.filter(d=>d.version||d.clientVersion);
  present('安卓 App 更新',`<div class="summary"><img src="/icon.svg" width="46" alt=""><div>已发布 v${r.version}<small>${new Date(r.created*1000).toLocaleString("zh-CN")} · ${Math.ceil(r.size/1024)} KB</small></div></div>
    <p class="hint">${esc(r.notes||"栖台移动端")}</p>
    <div class="release-state"><b>${r.changed?"检测到新版界面":"界面与已发布版本一致"}</b>
    <p class="hint">已信任这台电脑的手机会自动下载签名界面，可立即启用或下次启动时切换。添加项目和修改网页内容会自动同步，无需发布。</p></div>
    <div id="release-check"></div>
    ${r.changed?'':'<details><summary>重新发布相同界面</summary>'}
    <form id="publish">${field('notes','更新说明','','例如，优化收藏排序和手机布局',500)}
    <button class="primary full" type="submit">发布 v${r.version+1} 并通知手机</button></form>${r.changed?'':'</details>'}
    ${r.canRollback?btn('rollback',null,'重新发布上一版','quiet full'):''}
    ${devices.length?'<h3>最近报告的手机版本</h3>'+devices.map(d=>`<p class="hint">${esc(d.name)} · ${d.clientVersion?'Android '+esc(d.clientVersion)+' · ':''}${d.version?'界面 v'+d.version:'内置界面'} · ${new Date(d.seen*1000).toLocaleString('zh-CN')}</p>`).join(''):''}
    ${r.apk||r.fingerprint?actionRow('app-connect','qr','首次安装与配对',r.apk?'获取安卓 App 二维码':'已安装栖台可直接配对'):'<p class="hint">请先在电脑构建 Qitai-Universal.apk。</p>'}`,'settings');
  window.QitaiQuality?.badge($('#release-check'));
}
async function release(action,notes=''){
  const result=await api('mobile/'+action,{notes,...(action==='publish'?window.QitaiQuality?.marker():{})});
  await releasePanel();
  notice('已发布 v'+result.version+'，已通知在线 App');
}
function help(){
  present('使用说明',`<div class="help">
    ${!state.local?`<h3>分享给朋友</h3><p>请在在线项目库点「⋯ → 分享体验链接」。如需授权，请在电脑上为这个项目选择「临时体验 → 授权手机」。体验期间电脑要保持在线。已发出的链接可在「设置 → 我发出的体验链接」撤销。</p>${android?.unified?'<p>需要对方自己保存时，选择「分享项目副本」，用附近直传发送。已保存的副本不能远程收回。</p>':''}`:''}
    <h3>发现本机项目</h3><p>在电脑上进入「设置」，添加一个或多个扫描目录，再点「发现本机项目」。逐个检查识别到的入口，确认后再添加。移除扫描目录会保留文件和已添加的项目。</p>
    <h3>通过清单添加</h3><p>项目自带 qitai.json 时，在电脑上点「添加项目 → 手动添加与导入 → 从 qitai.json 添加」。检查名称、路径和网址，按需勾选手机访问。若要启动服务脚本，请先核对脚本内容和运行环境。</p>
    ${state.local?'<h3>接入展示端口</h3><p>先在电脑启动网页，再点「添加项目」填写端口，例如 5173。栖台只记录入口，无需选择源码。端口号指这台电脑，别人的网站请填手机也能打开的完整网址。</p><h3>临时体验</h3><p>在项目「更多 → 临时体验」创建浏览器链接。在「设置 → 体验链接」可撤销。服务项目会开放整个端口。已运行的专用展示服务可选「临时公网 HTTPS」，用单人链接或独立密码邀请朋友。由栖台启动的服务请使用私网，异地推荐 Tailscale。请保持电脑在线，勿将管理端口暴露到公网。原有项目副本可在「设置 → 分享中心」管理。</p>':''}
    <h3>安装安卓 App</h3><p>电脑与手机连入同一局域网，或选择两端都已连接的 Tailscale 地址。在电脑的「连接手机」中开启访问，选「安卓 App」，用系统相机扫码。安装后回到扫码页面，点「打开并配对」。也可以直接在 App 中输入地址和 8 位配对码。</p>
    <h3>自动切换网络</h3><p>安卓 V1.9.1 及以上可在「设置 → 连接方式」选择局域网优先、远程优先或仅当前地址。先在电脑的「远程访问与局域网发现」同时开启两个地址，用手机连一次。两端 Tailscale 在线时，离家后可自动切换。两条线路都不可用时仍可查看已下载项目和缓存消息，恢复后自动重试。</p>
    <h3>接收更新</h3><p>首次配对请核对电脑指纹。可在「应用更新」选择信任电脑发布的签名界面，或仅使用内置界面。项目独立同步。资源下载后可立即启用，或等下次启动。更新原生程序和系统权限仍需要安装新版 APK。</p>
    <h3>下载到手机</h3><p>在支持离线项目的安卓 App 中，点静态网页或单个文件右侧的更多操作，选择「下载到手机」。电脑关机时可从「离线」打开。重新连接后 App 会检查变化，只下载新增或修改的文件。PDF、网站链接和本地服务暂不支持下载。网页引用的外部资源和在线接口仍需联网。</p>
    <h3>本机副本</h3><p>离线更新只同步项目文件。网页的本地记录与设备、访问地址有关，换地址后可能看不到原来的记录。关闭共享或撤销设备授权无法收回已下载的文件。移除离线副本可在该手机的「离线」页面操作。</p>
    <h3>只需启动一次</h3><p>关闭电脑网页，栖台仍在后台运行。可在电脑的设置中开启登录自启。电脑休眠或关机时只能打开已下载的项目，局域网地址变化时需要重新连接。请仅在可信网络使用 HTTP，勿映射到公网。</p>
    <h3>添加项目</h3><p>手机可以收藏网址、改名、分类和整理收藏。文件夹请选网页发布目录，含相对资源的网页需要整个目录。本地服务使用独立端口，电脑上可配置 Node.js、Python 或 Streamlit 入口。服务端口需与项目实际配置一致。</p>
    <h3>数据与兼容性</h3><p>项目库和最近使用记录由电脑保存。网页的本地数据按浏览器和地址分别保存。项目的触摸布局和浏览器兼容性取决于网页本身，手机上的 HTTP 页面可能无法使用麦克风或摄像头。</p>
  </div>`,'settings');
}
async function connect(generate=false,app=(preferences.get('pair-mode')||(state.universalApk?'app':'web'))==='app') {
  const [{addresses},detail]=await Promise.all([api('network'),window.QitaiDesktop?api('health/devices'):{devices:state.devices,saved:state.address}]);
  const active=state.address, saved=detail.saved||preferences.get('pair-ip');
  const url=active?'http://'+active+':'+state.port+'/':'';
  const preferred=addresses.find(a=>a.ip===active)||addresses.find(a=>a.ip===saved)||addresses[0];
  const available=!!active&&preferred?.ip===active;
  const choices=addresses.map(a=>`<option value="${esc(a.ip)}" ${preferred===a?'selected':''}>${esc(a.label)} · ${esc(a.ip)}${saved===a.ip?'（上次使用）':''}</option>`).join('');
  const message=state.failure||(active&&!available?'上次的地址当前不可用，请检查网络并选择可用的连接。':
    active?'切换网络会关闭原地址的访问。':'让手机和电脑连接同一个可信 Wi-Fi，或选择双方已连接的 Tailscale 地址。');
  const shareCount=state.items.filter(it=>it.shared).length;
  present('连接手机',`<div class="pair-step">
    <strong>${available?(generate?'用手机扫码或输入配对码':'手机访问已开启'):'先确认连接网络'}</strong>
    <p class="hint">${esc(message)}</p></div>
    ${choices?`<label class="field"><span>连接地址</span><select id="ip">${choices}</select></label>
      <div id="before-pair" ${available?'hidden':''}>
        <div class="segment qr-mode" role="group" aria-label="选择配对方式">
          <button data-pair-mode="app" aria-pressed="${app}">安卓 App</button>
          <button data-pair-mode="web" aria-pressed="${!app}">浏览器</button>
        </div>
        <button type="button" class="primary full" data-do="share" data-app="${app}" ${available?'hidden':''}>${active?'切换地址并生成配对码':'开启手机访问并生成配对码'}</button>
      </div>`:`<p class="hint">未检测到可用地址，请检查 Wi-Fi 或 Tailscale。</p>${btn('connect','sync','重新检测网络','soft full')}`}
    ${available?`<div id="paired-access">
      ${!generate?btn('add-device','add','添加设备','primary full'):''}
      <section id="invite" ${generate?'':'hidden'}>
        <div class="segment qr-mode" role="group" aria-label="配对方式">
          <button data-do="app-qr" aria-pressed="${app}">安卓 App</button>
          <button data-do="web-qr" aria-pressed="${!app}">浏览器</button>
        </div>
        <p class="hint" id="qrHint" role="status">正在准备配对码…</p>
        <div class="paircode"><canvas id="qr" hidden aria-label="手机配对二维码"></canvas><div id="digits"></div></div>
        <div class="url"><span>${esc(url)}</span>${ib('copy','copy','复制入口地址', '',`data-url="${esc(url)}"`)}</div>
        <div id="key-check" class="release-state" hidden><b>核对电脑指纹</b><p id="key-code"></p><small>与 App 显示的四组字符逐一核对。不同请取消配对。</small></div>
        ${btn('invite','qr','生成新配对码','soft full')}
      </section>
      ${!generate?`<p class="hint" id="shared-count">${shareCount?'已配对设备可访问 '+shareCount+' 个项目。':state.items.length?'尚无手机可见的项目。请编辑项目并勾选「允许已配对的手机访问」。':'还没有项目。添加时可选择是否允许已配对的手机访问。'}</p>`:''}
      ${state.universalApk&&window.QitaiGuide?window.QitaiGuide.download(url):''}
    </div>`:''}
    ${detail.devices.length?'<h3>已配对设备</h3>'+detail.devices.map(d=>{
      const last=d.last?now(d.last*1000)+'有请求':'配对于 '+new Date(d.since*1000).toLocaleDateString('zh-CN');
      const checked=d.project?' · '+now(d.checked*1000)+'收到「'+d.project+'」清单请求':'';
      return actionRow("revoke","phone",d.name,last+(d.version?' · 界面 v'+d.version:'')+checked,`data-id="${esc(d.id)}"`,"移除");
    }).join(''):''}
    ${window.QitaiGuide?actionRow('remote-guide','monitor','远程访问与局域网发现',state.extraAddress?'已同时开启 Tailscale · '+state.extraAddress:'出门使用推荐 Tailscale'):''}
    ${window.QitaiOps?btn('support',null,'连不上手机？诊断与反馈','soft full','data-back="connect"'):''}
    ${active||detail.saved?btn('disable',null,'关闭手机访问','quiet bad full'):''}`);
  for(const button of $$('[data-pair-mode]',dialog))button.onclick=()=>{
    for(const mode of $$('[data-pair-mode]',dialog))mode.setAttribute('aria-pressed',mode===button);
    $('[data-do=share]',dialog).dataset.app=String(button.dataset.pairMode==='app');
  };
  if($('#stable-qr'))window.drawQR($('#stable-qr'),url+'android/Qitai-Universal.apk');
  if($('#ip')) $('#ip').onchange=()=>{
    $('#before-pair').hidden=$('#ip').value===active;
    $('[data-do=share]',dialog).hidden=$('#ip').value===active;
    if($('#paired-access'))$('#paired-access').hidden=$('#ip').value!==active;
  };
  if(available&&generate){
    await generateInvite(app,true);
  }
}
async function generateInvite(app=$('[data-do=app-qr]')?.getAttribute('aria-pressed')==='true',reuse=true){
  const qr=$('#qr');
  const status=app?await api('mobile/status'):null;
  if(!qr?.isConnected)return;
  if(app&&!status.apk&&!status.fingerprint)throw new Error('未找到安装包，请先构建 Qitai-Universal.apk。');
  const universal=!!status?.fingerprint;
  const data=await api("invite",{reuse});
  if(!qr?.isConnected)return;
  preferences.set("pair-mode",app?"app":"web");
  $('#key-check').hidden=!universal;
  $('#key-code').textContent=universal?status.fingerprint:'';

  $('[data-do=app-qr]').setAttribute('aria-pressed',app);
  $('[data-do=web-qr]').setAttribute('aria-pressed',!app);
  $('#qrHint').textContent=app?'请用手机相机扫码，按页面提示安装并配对。':'用手机相机扫码，或在浏览器打开下方地址，输入 8 位配对码。';
  if(universal) $('#qrHint').textContent=(status.universal?'扫码安装后返回安装页，点「打开并配对」。已安装可直接配对。':'在已安装的栖台中输入地址和配对码，或直接扫码。')+'核对指纹后确认。旧专属版请先在原应用迁移。';
  const url=`http://${state.address}:${state.port}/${app?'android/':'#pair='}${data.token}${universal?'/universal':''}`;
  window.drawQR($('#qr'),url);
  $('#qr').hidden=false;
  requestAnimationFrame(()=>{if(qr.isConnected&&!qr.hidden)qr.scrollIntoView({block:'nearest'});});
  const deadline=data.expires*1000, count=state.devices.length;
  clearInterval(inviteTimer);
  function tick(){
    const node=$('#digits');
    if(!node) return;
    const remaining=Math.max(0,Math.ceil((deadline-Date.now())/1000));
    if(remaining===0||state.devices.length>count){
      clearInterval(inviteTimer);$('#qr').hidden=true;$('#key-check').hidden=true;
      node.textContent=remaining?"设备已配对":"已过期，请重新生成";
      $('#qrHint').textContent=remaining?'正在更新设备列表…':'原配对码已失效，请点「生成新配对码」。';
      if(remaining) connect(false).then(()=>notice('已连接新设备')).catch(fail);
      return;
    }
    node.innerHTML=`<strong>${data.code.slice(0,4)} ${data.code.slice(4)}</strong><small>一次有效 · ${Math.floor(remaining/60)}:${String(remaining%60).padStart(2,'0')} 后过期</small>`;
  }
  tick();inviteTimer=setInterval(tick,1000);
}
let lastRecovery=0;
let beforeDisconnect=null;
function localLibrary(reason){
  checkingAfterSync=false;
  syncWindowEnd=-1;
  if(state?.disconnected===reason)return;
  if(reason==='offline'&&android?.routing&&!state?.disconnected)beforeDisconnect={page,group,filter};
  if(reason!=='checking'&&downloads.size&&page!=='inbox')page='downloads';
  if(!state?.disconnected)filter='';
  state={local:false,items:[],disconnected:reason};
  if(reason==='offline'&&android?.diagnostics&&Date.now()-lastRecovery>60000){
    lastRecovery=Date.now();location.href='qitai://recover';
  }
  seen='';
  buildShell();
  refreshCopyMenu();
  if(dialog.open&&$('#settings-summary'))settings();
}
function refreshCopyMenu(){
  const selected=$('[data-copy]',dialog)?.dataset.copy;
  if(dialog.open&&downloads.has(selected))downloadMenu(downloads.get(selected));
}
function pairScreen(message=''){
  if(supportsOffline){localLibrary('pair');return;}
  state=null;seen='';
  if(android){
    shell.innerHTML=`<div class="gate"><div><img src="/icon.svg" width="55" alt=""><h1>需要重新配对</h1><p>请在电脑上生成新的配对码。</p>${btn('native-connect','phone','重新连接电脑','primary full')}${feedbackEntry()}</div></div>`;
    return;
  }
  shell.innerHTML=`<div class="gate"><div><img src="/icon.svg" width="55" height="55" alt=""><h1>连接栖台</h1>
    <p>电脑端点「连接手机」，选择「浏览器」。扫码即可配对，也可以填入 8 位配对码。</p>
    <p class="pair-host">当前地址 · ${esc(location.host)}</p>
    <form id="pair-form"><input aria-label="配对码" aria-describedby="pair-msg" inputmode="numeric" maxlength="24" required placeholder="0000 0000" autocomplete="one-time-code">
      <button class="primary full">连接此设备</button></form>
    <p id="pair-msg" role="alert">${esc(message)}</p>${feedbackEntry()}</div></div>`;
  const field=$('#pair-form input');
  field.oninput=()=>{
    field.removeAttribute('aria-invalid');
    $('#pair-msg').textContent='';
  };
}
function manualPair(form){
  const field=$('input',form);
  const value=field.value.normalize('NFKC').replace(/[\s-]/g,'');
  if(!/^[0-9]{8}$/.test(value)){
    field.setAttribute('aria-invalid','true');
    field.focus();
    throw new Error('请填写电脑上显示的 8 位数字配对码。');
  }
  return pair(value);
}
async function pair(code){
  const data=await api('pair',{code:code.replace(/\s/g,'')});
  guestKey=data.token;
  preferences.set('device',guestKey);
  await refresh(true);
  notice('配对成功，可以将栖台添加到主屏幕了');
}
async function handle(button){
  const {do:key,id,i}=button.dataset;
  const it=id&&state?byId(id):null;
  if(!it&&id&&['visitor-share','more','remove','edit','promote','pinItem','stop','yes-stop','yes-remove'].includes(key)){
    dialog.close();notice('项目暂时不可用，请检查电脑连接。');return;
  }
  switch(key){
    case 'shares':if(state.local&&window.QitaiShares)navigate('shares');break;
    case 'publish-snapshot':if(it&&state.local)return window.QitaiShares.publish(it);break;
    case 'publish-import':if(it&&state.local&&window.QitaiShares)return window.QitaiShares.publish(it,true);break;
    case 'share-clipboard':if(state.local)window.QitaiShares?.clipSettings();break;
    case 'import-link':if(android?.shareImport)location.href='qitai://received?op=paste';
      else if(state.local){dialog.close();return window.QitaiShares?.pasteLink();}break;
    case 'import-library':if(android?.shareImport)location.href='qitai://received';
      else if(state.local)window.QitaiShares?.library();break;
    case 'import-open':case 'import-detail':{
      const {ref,version}=button.dataset;
      if(!importedProjects().some(r=>r.id===ref&&r.copy===version))return;
      const manage=key==='import-detail';
      if(android?.shareImport)location.href='qitai://received?op='+(manage?'detail':'open')+'&id='+ref+'&copy='+version;
      else if(state.local)return window.QitaiShares?.homeAction(ref,version,manage);
      break;
    }
    case 'share-copy':if(android?.unified&&validCopyId(button.dataset.id)){
      dialog.close();location.href='qitai://received?op=share&id='+encodeURIComponent(button.dataset.id);
    }break;
    case 'direct':if(android?.directTransfer)location.href='qitai://received?op=direct';break;
    case 'received-shares':if(android?.shareCenter)location.href='qitai://received';break;
    case 'inbox-settings':return window.QitaiInbox.settings();
    case 'inbox-native':if(android?.inbox){location.href='qitai://inbox?op=settings';}break;
    case 'inbox-admin':if(state.local)return window.QitaiInboxAdmin();
      break;
    case 'inbox':case 'home':case 'pin':case 'recent':case 'downloads': navigate(key);break;
    case 'download-menu':{
      const row=downloads.get(id);
      if(row) downloadMenu(row);else dialog.close();
      break;
    }
    case 'download-share':offlineRequest('download-share',id);break;
    case 'download':offlineRequest('download',id);break;
    case 'open-copy':offlineRequest('open',id);break;
    case 'sync-copy':offlineRequest('sync',id);break;
    case 'cancel-copy':offlineRequest('cancel',id);break;
    case 'remove-copy':{
      const row=downloads.get(id);
      if(!row){dialog.close();break;}
      if(!row.updated){offlineRequest('remove',id);break;}
      confirmAction('移除「'+row.name+'」的手机副本？','只删除这台手机上的离线文件并停止自动更新。电脑上的项目和网页的本地记录会保留。','移除副本','yes-remove-copy',id);
      break;
    }
    case 'yes-remove-copy':offlineRequest('remove',id);break;
    case 'recheck':
      notice('正在尝试连接电脑…');
      await poll();
      if(state?.disconnected==='offline')notice(polling?'正在检查电脑连接，请稍候':'暂时未连上电脑，请检查网络或打开连接诊断');
      else if(state&&!state.disconnected)notice('已重新连接电脑');
      break;
    case 'group': navigate('group',groups()[i]);break;
    case 'groups': present('筛选分类',actionRow("home","grid","全部项目")+groups().map((g,n)=>actionRow("group","folder",g,'',`data-i="${n}"`)).join(''));break;
    case 'reset':navigate(page,group);break;
    case 'list':case 'grid':layout=key;preferences.set('layout',key);draw();break;
    case 'sort':present('项目排序',Object.entries({default:'默认排序',new:'最近添加',recent:'最近使用',name:'按名称'}).map(([s,title])=>actionRow("order",s===sort?"check":"sort",title,"",`data-sort="${s}"`,"")).join(''));break;
    case 'order':sort=button.dataset.sort;preferences.set('sort',sort);dialog.close();draw();break;
    case 'add':addMenu();break;
    case 'import':importMenu();break;
    case 'roots':manageRoots(button.dataset.back);break;
    case 'remove-root':await updateRoots(button.form,button.dataset.path);break;
    case 'manifest':manifestMenu();break;
    case 'discover':await discover();break;
    case 'suggest':edit(suggestions[i],'discover');break;
    case 'new-static':case 'new-link':case 'new-service':edit({kind:key.slice(4)});break;
    case 'pick-root':case 'pick-manifest':case 'pick-file':case 'pick-folder':case 'pick-script':
      await selectFile(key.slice(5),button.form);break;
    case 'more':options(it);break;
    case 'edit':edit(it);break;
    case 'open':{
      if(loading)return;
      if(!it&&downloads.get(id)?.updated){offlineRequest('open',id);return;}
      if(!it)throw new Error('请重新连接电脑后再试。');
      if(it.missing){
        if(downloads.get(id)?.updated)return offlineRequest('open',id);
        if(state.local&&window.QitaiSmart&&!it.imported)return window.QitaiSmart.repair(it.id);
        return options(it);
      }
      loading=true;
      button.classList.add('busy');
      const message=setTimeout(()=>notice("正在打开「"+it.name+"」…"),400);
      try{
        const url=await projectUrl(it);
        experience.record('open');
        dialog.close();
        location.assign(android&&(it.format==='PDF'||it.kind==='link')?'qitai://browser?url='+encodeURIComponent(url):url);
      }catch(e){
        if(state.local&&it.kind==='service'&&window.QitaiOps&&!e.offline&&e.message!=='PAIR')return window.QitaiOps.open(id,e.message);
        if(!downloads.get(id)?.updated)throw e;
        notice('暂时无法在线打开，正在使用手机副本');
        offlineRequest('open',id);
      }finally{clearTimeout(message);button.classList.remove('busy');loading=false;}
      break;
    }
    case 'remove':confirmAction('移除「'+it.name+'」？',it.imported?`将删除电脑上导入的文件副本，所有设备的入口和体验链接都会失效。操作不可撤销，原设备的源文件保留。`:`会从电脑和所有已配对设备的项目库中移除，原始文件保留。${it.kind==='link'?'':'相关体验链接和手机分享授权将失效。'}${it.owned?'栖台启动的服务也会停止。':''}`,'移除','yes-remove',id);break;
    case 'promote':await api('pin',{id,pin:true});dialog.close();await refresh();notice('已移到首页首位');break;
    case 'stop':confirmAction('停止「'+it.name+'」？','正在使用这个服务的设备会断开，相关体验链接会暂停。下次打开项目会重新启动服务。','停止','yes-stop',id);break;
    case 'yes-remove':case 'pinItem':case 'yes-stop':
      await api(key==='pinItem'?'pin':key.slice(4),{id,pin:!it.pin});dialog.close();await refresh();
      notice(key==='pinItem'?(it.pin?'已取消收藏':'已加入收藏'):key==='yes-stop'?'服务已停止':'已从项目库移除');break;
    case 'visitor-back':visitorBack();break;
    case 'visitor-list':await visitorList();break;
    case 'visitor-permissions':await visitorPermissions(it);break;
    case 'visitor-permission-back':await visitorForm(byId($('#visitor-access')?.dataset.project));break;
    case 'visitor-share':await visitorForm(it);break;
    case 'visitor-detail':await visitorList(button.dataset.visitor);break;
    case 'visitor-return':await visitorList($('#visitor-change').dataset.visitor);break;
    case 'visitor-copy':await copyVisitor();break;
    case 'visitor-rotate':case 'visitor-revoke':case 'visitor-update':case 'visitor-resume':
      visitorConfirm(key.slice(8),button.dataset.visitor);break;
    case 'ops':await window.QitaiOps.open(id);break;
    case 'repair':await window.QitaiSmart.repair(id);break;
    case 'native-drop':await window.QitaiDesktop.drop();break;
    case 'health':await window.QitaiDesktop.health();break;
    case 'history':await window.QitaiDesktop.history(button.dataset.back||'settings');break;
    case 'quality':await window.QitaiQuality.open();break;
    case 'smart-scan':await window.QitaiSmart.scan();break;
    case 'settings':settings();break;
    case 'native-update':location.href='qitai://updates';break;
    case 'native-connect':location.href='qitai://connect';break;
    case 'releases':await releasePanel();break;
    case 'rollback':confirmAction('重新发布上一版？','之前的界面会以新版本号通知手机。项目数据和配对不会改变。','发布上一版','yes-rollback');break;
    case 'yes-rollback':await release('rollback');break;
    case 'app-qr':case 'web-qr':await generateInvite(key==='app-qr');break;
    case 'help':help();break;
    case 'migration':await window.QitaiMigration.open();break;
    case 'native-diagnose':if(android?.diagnostics)location.href='qitai://diagnose';break;
    case 'route-settings':if(android?.routing)location.href='qitai://routes?op=settings';break;
    case 'switch-address':
      if(android?.addressSwitch&&button.dataset.address)location.href='qitai://diagnose?address='+encodeURIComponent(button.dataset.address);
      break;
    case 'personal-upgrade':
      if(personalUpgrade())present('迁移到新栖台',`<p>先覆盖安装升级助手，打开后按提示下载新栖台。首次打开新应用时，先点「从旧版迁移」，不用重新配对。</p>
        <p class="hint">请保留原应用和数据。新栖台已有项目或配对时不会覆盖。若系统提示签名不一致，请停止安装。</p>
        ${btn('download-personal','downloads','下载升级助手','primary full')}
        <p class="hint">下载链接 5 分钟有效，过期后点击即可重新获取。仅供本机使用。</p>`);
      break;
    case 'download-personal':{
      if(!personalUpgrade())break;
      const {path}=await api('mobile/personal-update');
      if(!/^\/android\/update\/[a-zA-Z0-9_-]+\/Qitai\.apk$/.test(path))throw new Error('升级地址无效。');
      location.href='qitai://browser?url='+encodeURIComponent(location.origin+path);break;
    }
    case 'privacy':
      present('数据与隐私',`<div class="help">
        <h3>项目保存在你的设备上</h3><p>登记本机端口只保存入口和设置。电脑添加页可读取本机开发端口候选和你选择的目录。候选不会自动接入或公开。</p>
        <h3>让手机访问</h3><p>配对手机可以使用允许访问的项目。请在可信网络配对并核对电脑指纹。局域网 HTTP 流量可能被同网其他人看到。电脑「连接手机」可移除设备。</p>
        <h3>链接能打开什么</h3><p>静态体验会提供预览清单中的资源。后端体验会开放整个服务端口，包括可能修改数据的接口。公网临时链接经 Cloudflare 转发，请只使用演示数据，勿分享管理后台。</p>
        <p>到设置里的体验链接列表撤销。已保存的副本、下载和已发生的操作无法收回。</p>
        <h3>诊断和更新</h3><p>诊断报告在本机生成，确认后自行复制和发送。选择外部网站、联网更新或第三方服务时，对应服务会收到请求。关闭手机访问不会删除原项目和离线副本。</p><h3>使用反馈</h3><p>反馈自愿提交，可凭回执撤回。匿名使用统计独立授权，默认关闭，可在当前设备设置中撤回。</p></div>`,'settings');break;
    case 'feedback':feedbackPanel(button.dataset.back);break;
    case 'feedback-admin':if(state.local&&state.feedbackAdmin===true)window.open('/feedback-admin/','_blank','noopener,noreferrer');break;
    case 'stats':experience.panel();break;
    case 'stats-on':case 'stats-off':await experience.change(key==='stats-on');break;
    case 'support-connect':if(state.local)await connect(false);break;
    case 'support':if(state.local&&window.QitaiOps)await window.QitaiOps.support(button.dataset.back);break;
    case 'guide-demo':case 'guide-hide':case 'guide-edit':case 'guide-pair':
    case 'progress':case 'progress-toggle':case 'first-run':case 'remote-guide':
    case 'dual-on':case 'dual-off':case 'tail-select':case 'versions':case 'version-save':case 'version-check':
      if(state.local&&window.QitaiGuide)await window.QitaiGuide.handle(key,button,it);
      break;
    case 'universal-connect':await connect(true,true);break;
    case 'app-connect':await connect(true,true);break;
    case 'connect':await connect(!state.devices?.length);break;
    case 'add-device':await connect(true);break;
    case 'share':{
      const ip=$('#ip').value;
      await api("share",{ip});preferences.set("pair-ip",ip);
      await refresh();await connect(true,button.dataset.app==='true');break;
    }
    case 'invite':await generateInvite(undefined,false);break;
    case 'disable':confirmAction('关闭所有手机访问？','已连接的设备会断开，配对和离线副本保留。访客链接需在「设置 → 体验链接」单独撤销。','关闭手机访问','yes-disable');break;
    case 'yes-disable':await api("share",{ip:""});await refresh();await connect();notice('手机访问已关闭');break;
    case 'revoke':confirmAction("移除此设备？","这台设备需要重新配对。它的分享权限和发出的体验链接将失效，已下载的副本会保留。其他设备可能需要重新打开项目。","移除","yes-revoke",id);break;
    case 'yes-revoke':await api("revoke",{id});await refresh();await connect(false);break;
    case 'copy':{
      try{await navigator.clipboard.writeText(button.dataset.url);notice("已复制入口地址");}
      catch{const r=document.createRange();r.selectNodeContents($('span',button.closest('.url')));getSelection().removeAllRanges();getSelection().addRange(r);notice("地址已选中，请手动复制");}
      break;
    }
    case 'forget':confirmAction("断开这台设备？","再次使用需要重新配对。本设备的分享权限和发出的体验链接将失效，已下载的副本会保留。其他设备可能需要重新打开项目。","断开","yes-forget");break;
    case 'yes-forget':await api('forget');guestKey='';preferences.set("device","");dialog.close();if(android) location.href='qitai://forget';else pairScreen();break;
    case 'startup':await api('startup',{enabled:!state.startup});await refresh();settings();notice(state.startup?"已开启登录自启":"已关闭登录自启");break;
    case 'quit':confirmAction("退出栖台？","电脑和手机将无法访问项目库，栖台启动的服务也会停止。双击「启动栖台」即可恢复。","退出","yes-quit");break;
    case 'yes-quit':await api('quit');dialog.close();state=null;shell.innerHTML='<div class="loading">栖台已退出。请在电脑上重新启动栖台。</div>';break;
    case 'retry':location.reload();break;
    case 'close':dialog.close();break;
  }
}
async function run(button,job){
  if(button?.disabled) return;
  if(button){button.disabled=true;button.setAttribute('aria-busy','true');}
  const error=$('#error');
  if(error)error.hidden=true;
  try{await job();}
  catch(e){if($('#pair-msg'))$('#pair-msg').textContent=e.message;else fail(e);}
  finally{if(button){button.disabled=false;button.removeAttribute('aria-busy');}}
}
document.addEventListener('click',e=>{
  const b=e.target.closest('[data-do]');
  if(b) run(b,()=>handle(b));
});
document.addEventListener('submit',e=>{
  e.preventDefault();
  const form=e.target;
  run(e.submitter,()=>{
    switch(form.id){
      case 'visitor-create':return visitorSave(form);
      case 'visitor-change':return visitorEdit(form);
      case 'publish':return release('publish',form.elements.notes.value);
      case 'editor':return save(form);
      case 'import':return importFile(form);
      case 'manifest':return previewManifest(form);
      case 'roots':return updateRoots(form);
      case 'pair-form':return manualPair(form);
    }
  });
});
document.addEventListener('keydown',e=>{
  if(!state||dialog.open)return;
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();$('#search').focus();$('#search').select();}
});
// WebView's state request can fail independently of the native project transfer.
// A cancelled fetch can leave the next WebView connection stale or slow. Retry only
// this read, never a sync or a mutation. Cold starts and revoked devices fail fast.
async function pollState(previous){
  const delays=supportsOffline&&!previous.disconnected?[0,300,850]:[0];
  for(let attempt=0;attempt<delays.length;attempt++){
    if(attempt){
      await new Promise(resolve=>setTimeout(resolve,delays[attempt]));
      if(state!==previous||document.hidden)return;
    }
    try{return await readState(attempt?4000:5500);}
    catch(e){
      if(e.message==='PAIR'||attempt===delays.length-1)throw e;
    }
  }
}
let polling=false;
async function poll(){
  if(!state||document.hidden||loading||polling)return;
  const previous=state;
  let next;
  polling=true;
  try{next=await pollState(previous);}
  catch(e){
    if(state!==previous||document.hidden)return;
    if(supportsOffline){
      // Let the next independent poll settle a failed burst around native sync.
      // Keep the shelf usable without advertising either connectivity or an outage.
      if(e.message!=='PAIR'&&!previous.disconnected&&!checkingAfterSync&&performance.now()<syncWindowEnd){
        checkingAfterSync=true;
        syncWindowEnd=-1;
        if(page==='downloads')drawDownloads();
        return;
      }
      localLibrary(e.message==='PAIR'?'pair':'offline');
      return;
    }
    if(e.message==='PAIR'){fail(e);return;}
    $('.host')?.classList.add('offline');
    if(!$('.offline-banner')) $('main')?.insertAdjacentHTML('afterbegin','<div class="offline-banner">无法连接电脑，正在重试…'+feedbackEntry()+'</div>');
    return;
  }finally{polling=false;}
  // Never overwrite a newer refresh or report a rendering error as a network outage.
  if(!next||state!==previous)return;
  applyState(next);
  $('.host')?.classList.remove('offline');
  $('.offline-banner')?.remove();
}
if(supportsOffline)window.addEventListener('online',poll);
window.addEventListener('pageshow',e=>{if(e.persisted)poll();});
document.addEventListener('visibilitychange',poll);
setInterval(poll,5000);
async function init(){
  if(supportsOffline){
    localLibrary('checking');
    // Local resources are usable before the first network request completes.
    window.qitaiReady=true;
    await poll();
    return;
  }
  const token=new URLSearchParams(location.hash.slice(1)).get('pair');
  if(token){
    history.replaceState({},'',location.pathname);
    try{await pair(token);}
    catch(e){pairScreen(e.message);}
    return;
  }
  try{
    await refresh(true);
    if(state.local&&['#connect','#settings','#health','#inbox'].includes(location.hash)){
      const action=location.hash.slice(1);
      history.replaceState({},'',location.pathname);
      await handle({dataset:{do:action}});
    }
  }
  catch(e){
    if(e.message==='PAIR'){pairScreen();return;}
    shell.innerHTML=`<div class="loading"><img src="/icon.svg" width="52" alt="">${esc(e.message)}${btn('retry',null,'重试','primary')}${android?btn('native-connect','monitor','更换电脑地址','soft')+btn('native-update','phone',android.appVersion?'应用更新 · '+android.appVersion:'应用更新 · v'+android.version,'quiet'):''}${feedbackEntry()}</div>`;
  }
}
// Keep navigation in memory only. Never carry pairing keys, HTML or a pending write across origins.
window.qitaiCaptureRoute=()=>({
  ...(beforeDisconnect||{page,group,filter}),layout,sort,scroll:window.scrollY,
  readerDark:preferences.get('readerDark'),readerSize:preferences.get('readerSize'),
  settings:dialog.open&&!!$('#settings-summary'),top:dialog.scrollTop,
  message:window.QitaiInbox?.reading?.()||''
});
async function restoreRoute(saved){
  if(!saved||!$('#content')||!android?.routing)return;
  if(['list','grid'].includes(saved.layout)){layout=saved.layout;preferences.set('layout',layout);}
  if(['default','name','new','recent'].includes(saved.sort)){sort=saved.sort;preferences.set('sort',sort);}
  for(const key of ['readerDark','readerSize'])if(/^-?\d?$/.test(saved[key]))preferences.set(key,saved[key]);
  if(['home','inbox','group','pin','recent','downloads'].includes(saved.page)){
    page=saved.page;
    group=String(saved.group||'');
    if(page==='group'&&!groups().includes(group))page='home';
    filter=String(saved.filter||'');
    $('#search').value=filter;
    nav();draw();
  }
  if(saved.settings)settings();
  else if(saved.message)await window.qitaiOpenMessage?.(saved.message);
  requestAnimationFrame(()=>{
    window.scrollTo(0,Number(saved.scroll)||0);
    if(dialog.open)dialog.scrollTop=Number(saved.top)||0;
  });
}
const bootQitai=()=>init().then(async()=>{
  window.qitaiReady=true;
  if(android?.pendingMessage){
    await window.qitaiOpenMessage?.(android.pendingMessage);
    if(android.routing)location.href='qitai://opened';
  }else if(android?.resumeRoute)await restoreRoute(android.resumeRoute);
  window.qitaiCheckInbox?.();
});
if(document.readyState==='loading'||document.readyState==='interactive') {
  document.addEventListener('DOMContentLoaded',bootQitai,{once:true});
} else bootQitai();
