/* Local management UI. The server never serves this module to paired devices. */
;(() => {
  'use strict';
  let schedules=[], feeds=[], sources=[];
  const op=(key,title,id='',cls='soft')=>`<button type="button" class="${cls}" data-manage="${key}" data-id="${esc(id)}">${esc(title)}</button>`;
  const fmt={text:'文字',markdown:'Markdown',html:'HTML 图文',task:'待办',json:'JSON',table:'表格',chart:'图表',code:'代码',image:'图片',gallery:'图集',video:'视频',audio:'音频',pdf:'PDF',link:'网页'};
  const statuses={idle:'等待发送',ok:'已发送',duplicate:'重复内容已忽略',retry:'等待重试',error:'失败'};
  const select=(key,label,options,value)=>`<label class="field"><span>${label}</span><select name="${key}">${Object.entries(options).map(([k,name])=>`<option value="${esc(k)}" ${value===k?'selected':''}>${esc(name)}</option>`).join('')}</select></label>`;
  const projects=value=>select('project','发送来源',{'':'栖台 · 所有配对设备',...Object.fromEntries(state.items.map(i=>[i.id,i.name+(i.shared?'':' · 仅电脑')]))},value);
  const footer=label=>`<div class="footer">${btn('inbox-admin',null,'返回','soft')}<button class="primary">${label}</button></div>`;
  const days=['一','二','三','四','五','六','日'];
  const row=(title,hint,actions)=>`<div class="im-record"><strong>${esc(title)}</strong><p class="hint">${esc(hint)}</p><div>${actions}</div></div>`;
  async function admin(){
    if(!state.local)return;
    const data=await Promise.all([api('inbox/schedules'),api('center/sources'),api('inbox/settings')]);
    schedules=data[0].schedules; feeds=data[1].feeds;sources=data[2].sources;
    present('推送管理',`<div class="im-tools">${op('send','发送消息','','primary')}${op('plan','新建计划')}${op('tokens','项目接入')}</div>
      <h3>自动推送</h3>
      ${schedules.map(s=>row(s.name,(s.enabled?'':'已暂停 · ')+(s.days.length===7?'每天':'周'+s.days.map(i=>days[i-1]).join('、'))+' '+s.times.join(' / ')+' · '+(statuses[s.lastStatus]||'')+
        (s.lastRun?' · '+new Date(s.lastRun*1000).toLocaleString():'')+(s.lastError?' · '+s.lastError:''),
        op('run','立即运行',s.id)+op('plan','编辑',s.id)+op('toggle',s.enabled?'暂停':'启用',s.id)+op('remove','移除',s.id,'quiet'))).join('')||
        '<p class="hint">定时发送一条消息，或自动读取本机 JSON 文件、HTTPS 数据源。需要电脑端运行。</p>'}
      <h3>日报数据库</h3>
      ${feeds.map(f=>row(f.name,(f.enabled?f.error||((f.count||0)+' 期 · 最近同步 '+(f.last?new Date(f.last*1000).toLocaleTimeString():'等待同步')):'已暂停')+(f.writeFavorites?' · 同步单篇收藏':' · 只读'),
        (f.enabled?op('sync','同步',f.id):'')+op('pause',f.enabled?'暂停':'启用',f.id)+op('unlink','断开',f.id,'quiet'))).join('')}
      ${op('attach','接入兼容的 SQLite 日报库')}
      <p class="hint">其他项目可在「项目接入」使用 Python 或 HTTP 主动发送。提醒偏好和订阅可在消息设置中调整。</p>`);
  }
  function compose(schedule,s={}){
    const m=s.message||{}, format=m.format||'text';
    const content=typeof m.content==='string'?m.content:JSON.stringify(m.content??{},null,2);
    present(schedule?s.id?'编辑计划':'新建计划':'发送消息',`<form id="im-form" data-mode="${schedule?'plan':'send'}" data-id="${esc(s.id)}">
      ${projects(s.project)}
      <p class="hint" id="im-audience"></p>
      ${schedule?field('name','计划名称',s.name,'例如 每日简报',100,'required')+
        select('kind','内容来源',{message:'固定消息',file:'本地 JSON 文件',http:'HTTPS 接口'},s.kind)+
        field('target','读取地址',s.target,'使用绝对路径，或 HTTPS 网址',2048):''}
      <div id="im-message">
        ${field('title','标题',m.title,'给这条消息起个名字',200)}
        ${select('format','格式',fmt,format)}
        <label class="field"><span>正文</span><textarea name="body" rows="5">${esc(m.content==null?'':content)}</textarea></label>
        <p class="hint" id="im-help"></p>
        <details><summary>摘要和附件</summary>
        ${field('summary','摘要',m.summary,'用于消息列表预览',2000)}
        <label class="field">本机附件路径，每行一个<textarea name="media" rows="2">${esc((m.attachments||[]).map(a=>a.path).filter(Boolean).join('\n'))}</textarea></label>
        </details>
      </div>
      ${schedule?field('times','每天的时间，用逗号分隔',(s.times||['08:30']).join(', '),'08:30, 18:00',360,'required')+
        `<fieldset><legend>重复日期</legend><div class="im-tools">${days.map((d,i)=>`<label><input type="checkbox" name="days" value="${i+1}" ${checked(!s.days||s.days.includes(i+1))}>${d}</label>`).join('')}</div></fieldset>`:''}
      ${footer(schedule?'保存计划':'立即发送')}</form>`,'inbox-admin');
    const f=$('#im-form');
    const project=f.elements.project;
    if(s.project&&!state.items.some(item=>item.id===s.project)){
      const missing=new Option('原项目已移除，请重新选择','',true,true);
      missing.disabled=true;project.add(missing,0);project.selectedIndex=0;
    }
    f.onchange=()=>{
      const invalid=project.selectedOptions[0]?.disabled;
      project.setCustomValidity(invalid?'请重新选择发送来源。':'');
      const selected=state.items.find(item=>item.id===project.value);
      $('#im-audience').textContent=invalid?'原项目已移除。请确认新的发送范围。':
        selected?(selected.shared?'仅有权查看此项目的设备可见。':'仅在电脑上可见。')+'消息中会自动显示「打开项目」。':
        '所有已配对设备均可查看。选择具体项目后可限定发送范围。';
      const fixed=(f.elements.kind?.value||'message')==='message';
      $('#im-message').hidden=!fixed;
      const path=f.elements.target;
      if(path){path.required=!fixed;path.closest('label').hidden=fixed;}
      f.elements.title.required=fixed;
      $('#im-help').textContent=({table:'填写 JSON 数据，如 [{"项目":"示例","数量":6}]',chart:'填写标签和数值的 JSON 对象，如 {"周一":12,"周二":20}',json:'输入合法的 JSON 对象或数组。',link:'填写完整的 HTTPS 网址。'})[f.elements.format.value]||
        (/^(image|gallery|video|audio|pdf)$/.test(f.elements.format.value)?'展开下方附件，在本机选择文件后复制其完整路径。':'');
    };f.onchange();
  }
  function tokens(){
    const rows=sources.filter(s=>s.project);
    present('项目接入',`<p>每个项目使用独立的发送令牌。只允许在电脑本机调用，不能读取消息或管理项目。</p>
      <p class="hint">POST ${esc(location.origin)}/api/inbox/push<br>请求头 X-Qitai 为 1，Authorization 使用 Bearer 令牌。请求体为 JSON，至少包含 title 和 content。</p>
      ${rows.map(s=>row(s.name,s.hasToken?'已授权':'未接入',op('issue',s.hasToken?'更换令牌':'生成令牌',s.project)+(s.hasToken?op('revoke','撤销',s.project,'quiet'):''))).join('')||'<p>请先添加一个项目。</p>'}`,'inbox-admin');
  }
  function attach(){
    present('接入日报库',`<form id="im-form" data-mode="attach">
      ${field('name','来源名称','我的日报','',80,'required')}
      ${field('path','本机 SQLite 数据库','', '例如已适配的 reports.sqlite3 完整路径',1024,'required')}
      <p class="hint">每分钟检查最近 31 期，历史消息静默导入。日报对所有已配对设备可见。不会读取个人笔记或推送密钥。</p>
      ${check('write','允许同步单篇收藏',false,'配对设备主动点收藏时会修改本机知识卡的收藏状态。')}
      ${footer('连接并导入')}</form>`,'inbox-admin');
  }
  async function submit(f){
    const data=new FormData(f), read=k=>String(data.get(k)??'').trim(), mode=f.dataset.mode;
    if(mode==='attach'){
      await api('center/source',{kind:'strategy',name:read('name'),path:read('path'),writeFavorites:data.has('write')});
      return admin();
    }
    const project=read('project'), kind=read('kind')||'message';
    const message={title:read('title'),summary:read('summary'),format:read('format'),content:read('body')};
    if(kind==='message'){
      if(['json','table','chart'].includes(message.format)){
        try{message.content=JSON.parse(read('body'));}catch{throw new Error('请检查 JSON 正文。');}
      }
      if(read('media'))message.attachments=read('media').split(/\r?\n/).filter(p=>p.trim()).map(path=>({path:path.trim().replace(/^"|"$/g,'')}));
      if(project)message.actions=[{action:'open_project',label:'打开项目'}];
    }
    if(mode==='send'){
      await api('inbox/send',{project,...message});
      window.QitaiInbox.showLatest();notice('已发送，可在「全部」查看');return;
    }
    const old=schedules.find(s=>s.id===f.dataset.id);
    await api('inbox/schedule',{id:old?.id,name:read('name'),kind,project,target:read('target'),message,
      times:read('times').split(/[\s,，]+/),days:data.getAll('days').map(Number),enabled:old?.enabled??true});
    await admin();notice(old?'已更新计划':'已保存计划');
  }
  async function act(b){
    const {manage:k,id}=b.dataset;
    if(k==='send'||k==='plan')return compose(k==='plan',schedules.find(s=>s.id===id));
    if(k==='attach')return attach();
    if(k==='tokens')return tokens();
    if(k==='issue'||k==='revoke'){
      if(sources.find(s=>s.project===id)?.hasToken&&!confirm('原令牌会立即失效，继续操作？'))return;
      const {token}=await api('inbox/token',{project:id,revoke:k==='revoke'});
      if(!token){await admin();notice('已撤销发送令牌');return;}
      present('请保存发送令牌',`<p class="hint">只展示一次。请存放在此项目的私密环境变量 QITAI_TOKEN 中。</p><input id="im-token" readonly value="${esc(token)}">${op('copy','复制令牌')}`,'inbox-admin');return;
    }
    if(k==='copy'){
      const input=$('#im-token');input.select();
      try{await navigator.clipboard.writeText(input.value);b.textContent='已复制';}catch{b.textContent='已选中，请手动复制';}
      return;
    }
    if(k==='remove'&&!confirm('删除此计划并停止定时发送？已收到的消息仍保留。'))return;
    if(k==='unlink'&&!confirm('断开日报库并停止同步？已收到的消息仍保留。'))return;
    const route={run:'inbox/schedule-run',toggle:'inbox/schedule-toggle',remove:'inbox/schedule-remove',sync:'center/refresh',pause:'center/toggle',unlink:'center/remove'}[k];
    await api(route,k==='toggle'?{id,enabled:!schedules.find(s=>s.id===id)?.enabled}:{id});
    await admin();window.qitaiInboxChanged();
  }
  dialog.addEventListener('click',e=>{
    const b=e.target.closest('[data-manage]');
    if(b&&state.local)run(b,()=>act(b));
  });
  dialog.addEventListener('submit',e=>{
    if(e.target.id!=='im-form'||!state.local)return;
    e.preventDefault();e.stopPropagation();run(e.submitter,()=>submit(e.target));
  });
  window.QitaiInboxAdmin=admin;
})();
