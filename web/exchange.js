"use strict";
// This module is served only by the loopback manager. No credentials in localStorage.
window.QitaiShares=(()=>{
  const request=(action,body={})=>api('sharing/'+action,body,120000);
  const date=n=>n?new Date(n*1000).toLocaleString('zh-CN',{hour12:false}):'长期有效';
  const until=n=>n?date(n)+' 到期':'长期有效';
  const tabs={sent:'我发出的',received:'我收到的',sites:'分享站'};
  const statuses={active:'分享中',expired:'已过期',revoked:'已撤销',missing:'站点已移除'};
  const option=(key,label,on=false)=>`<option value="${esc(key)}" ${on?'selected':''}>${esc(label)}</option>`;
  const control=(key,label,cls='soft',glyph='',id='')=>`<button type="button" data-x="${key}" data-key="${esc(id)}" class="${cls}">${glyph?icon(glyph,18):''}${esc(label)}</button>`;
  const submit=label=>`<div class="footer"><button class="primary" type="submit">${esc(label)}</button></div>`;
  const info=text=>`<p class="hint">${esc(text)}</p>`;
  const warning=text=>`<p class="x-warn">${esc(text)}</p>`;
  const tile=(x,label,desc,id,glyph='folder',badge='')=>`<button type="button" class="x-row" data-x="${x}" data-key="${esc(id)}">
    <span class="x-symbol">${icon(glyph,22)}</span><span><strong>${esc(label)}</strong><small>${esc(desc)}</small></span>
    ${badge?`<span class="x-tag">${esc(badge)}</span>`:''}${icon('chev',17)}</button>`;
  const description=m=>[m.kind==='web'?'静态网页':'文件', 'v'+m.revision,m.count+' 个文件',fileSize(m.size)].join(' · ');
  const details=rows=>`<dl class="x-detail">${rows.filter(([,v])=>v!==''&&v!=null).map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>`;
  const site=id=>cache.sites.find(s=>s.id===id);
  let section='sent',cache,serial=0,locked=false,draft='',appendFiles;
  const active=()=>page==='shares'&&state.local;
  function bind(root,handlers){
    for(const button of $$('[data-x]',root)){
      const fn=handlers[button.dataset.x];
      if(fn)button.onclick=()=>run(button,()=>fn(button.dataset.key,button));
    }
  }
  function modal(title,html,handlers={},onSubmit){
    appendFiles=null;
    present(title,`<section class="x-body">${html}<div id="x-progress" role="status" hidden></div></section>`,'','editor x-modal');
    bind(dialog,handlers);
    const form=$('form',dialog);
    if(onSubmit&&form)form.onsubmit=e=>{
      e.preventDefault();e.stopPropagation();
      if(locked)return;
      run(e.submitter,async()=>{
        locked=true;
        dialog.dataset.submitting='1';
        const close=$('header [data-do=close]',dialog);
        const buttons=[close,...$$('button:enabled',form)];
        buttons.forEach(b=>b.disabled=true);
        try{await onSubmit(form,new FormData(form),e.submitter);}
        finally{
          locked=false;delete dialog.dataset.submitting;
          buttons.forEach(b=>b.disabled=false);
        }
      });
    };
    return form;
  }
  dialog.addEventListener('cancel',e=>{if(locked)e.preventDefault();});
  dialog.addEventListener('close',()=>{
    if(dialog.open)return;
    appendFiles=null;
    if(draft){request('discard',{draft}).catch(()=>{});draft='';}
  });
  function progress(text,done,total,job=''){
    const box=$('#x-progress');
    if(!box)return;
    if(box.hidden){
      box.hidden=false;
      box.innerHTML='<span></span><progress></progress>';
      box.scrollIntoView({block:'nearest'});
    }
    $('span',box).textContent=text+(done?' · '+fileSize(done)+(total?' / '+fileSize(total):''):'');
    const bar=$('progress',box);
    if(total){bar.max=total;bar.value=done;}else bar.removeAttribute('value');
    if(job&&!$('button',box)){
      box.insertAdjacentHTML('beforeend',control('cancel','停止'));
      const stop=$('button',box);
      stop.onclick=async()=>{
        if(stop.disabled)return;
        stop.disabled=true;stop.textContent='正在停止…';
        try{await request('job',{id:job,cancel:true});}
        catch(e){stop.disabled=false;stop.textContent='停止';fail(e);}
      };
    }
  }
  async function job(action,data={}){
    try{
      progress('正在准备…');
      const {job:id}=await request(action,{...data,background:true});
      for(;;){
        const res=await request('job',{id});
        if(res.finished){
          if(res.error)throw new Error(res.error);
          return res.result;
        }
        progress(res.stage,res.done,res.total,id);
        await new Promise(resolve=>setTimeout(resolve,350));
      }
    }finally{const box=$('#x-progress');if(box)box.hidden=true;}
  }
  async function reload(refresh=false){
    const ticket=++serial;
    if(refresh)await job('refresh');
    const status=await request('status');
    if(ticket===serial){cache=status;if(active())render();}
  }
  function draw(){
    if(cache)render();
    else $('#content').innerHTML='<p role="status">正在读取分享记录…</p>';
    reload().catch(e=>{
      if(!active())return;
      if(!cache)$('#content').innerHTML=warning(e.message)+btn('shares','sync','重新加载','soft');
      else fail(e);
    });
  }
  const label=s=>s?s.local?'电脑直连':s.label:'未知站点';
  const matches=(...args)=>args.join(' ').toLowerCase().includes(filter.trim().toLowerCase());
  const currentCopy=r=>r.copies.find(c=>c.id===r.current);
  function render(){
    const {sites,items,received}=cache;
    const status=it=>site(it.site)?.error?'待连接':statuses[it.state];
    const sent=items.filter(w=>matches(w.title,w.author,w.description,label(site(w.site)),status(w)));
    const rec=received.filter(r=>matches(r.latest.title,r.latest.author,r.base,r.remark));
    const hosts=sites.filter(s=>matches(s.base,s.label));
    const rows={
      sent:()=>sent.map(w=>tile('manage',w.title,`${label(site(w.site))} · ${description(w)} · ${until(w.expires)}`,
        w.work,w.kind==='web'?'globe':'folder',status(w))).join(''),
      received:()=>rec.map(r=>{
        const c=currentCopy(r);
        const badge=r.localOnly?'仅本机':r.stopped?'来源失效':r.error?'待连接':c&&c.revision<r.latest.revision?'有更新':c?'已保存 v'+c.revision:r.subscribed?'已订阅':'已收藏';
        return tile('record',r.latest.title,[r.latest.author,description(r.latest),r.remark||r.base].join(' · '),r.id,c?'downloads':'link',badge);
      }).join(''),
      sites:()=>hosts.map(s=>{
        const u=s.usage,busy=u&&(u.storage>=.85*u.quota||u.outbound>=.85*u.dailyLimit);
        return tile('station',s.label,s.base+' · '+(u?`存储 ${fileSize(u.storage)} / ${fileSize(u.quota)}`:(s.web?'文件与网页':'仅文件')),
          s.id,'monitor',s.error?'连接失败':busy?'接近限额':s.local?'直连':'已绑定');
      }).join('')
    }[section]();
    const empty={sent:['还没有发出的版本','选择静态网页或文件，核对内容后再生成分享链接。'],
      received:['收藏别人发来的分享','粘贴完整的栖台链接。获得授权后可保存副本，离线时仍能使用。'],
      sites:['可以先用电脑直连','如需关机后继续访问，请绑定一台保持在线的独立分享站。']}[section];
    const content=$('#content');
    content.innerHTML=`<section class="x-home">
      <div class="x-head"><h1>分享中心</h1><div class="x-actions">
      ${control('near','查找附近','soft','search')}${control('receive','接收链接','soft','link')}${control('create','分享项目副本','primary','add')}</div></div>
      <div class="x-tabs">${Object.entries(tabs).map(([id,title],n)=>`<button type="button" data-x="tab" data-key="${id}" aria-pressed="${section===id}">${title}<small>${[items,received,sites][n].length}</small></button>`).join('')}
      ${control('reload','刷新','quiet','sync')}</div>
      ${cache.warning?warning(cache.warning):''}
      ${section==='sites'?`<div class="x-intro"><span>仅向你选择的可信站点发布</span>${control('bind','绑定分享站','soft','add')}</div>`:''}
      ${section==='sent'&&sites.some(s=>s.error)?warning('部分站点连接失败，列表显示上次记录。请检查网络后刷新。'):''}
      <div class="x-list">${rows||`<div class="x-empty">${icon(section==='received'?'downloads':section==='sites'?'monitor':'shares',35)}
        <h2>${filter?'没有匹配的分享':empty[0]}</h2>${info(filter?'试试其他名称或作者。':empty[1])}</div>`}</div>
      ${section==='sent'?`<div class="x-intro"><span>要让朋友用浏览器临时试用，请在项目菜单选「临时体验」。</span>${btn('visitor-list','link','管理体验链接','soft')}</div>`:''}
      ${section==='received'?info('订阅只发提醒。每次保存、更新和打开项目都由你确认。'):''}
      </section>`;
    bind(content,{tab:key=>{section=key;render();},create:()=>compose(null,null,{},[],true),near:nearby,receive:()=>receive(),bind:bindSite,
      reload:async()=>{await reload(true);notice('已刷新本机记录与分享站状态');},
      station:id=>station(site(id)),manage:id=>manage(items.find(w=>w.work===id)),record:id=>record(received.find(r=>r.id===id))});
  }
  function bindSite(){
    modal('绑定独立分享站',`<form autocomplete="off">
      ${info('管理员启动 share_station.py 服务后，可通过 invite 命令生成一次性绑定码。公网部署需使用 HTTPS。')}
      ${field('url','站点根地址','','https://share.example.org',512,'required type="url"')}
      ${field('code','一次性绑定码','','由管理员私下发送',100,'required type="password"')}
      ${check('trust','我信任此站点的运营者',false,'站点能读取所发布的内容，可能收取存储和流量费用。').replace('type="checkbox"','type="checkbox" required')}
      ${submit('确认绑定')}</form>`,{},async(form,data)=>{
      await request('bind',{url:data.get('url').trim(),code:data.get('code').trim(),confirm:true});
      form.reset();dialog.close();section='sites';await reload(true);notice('绑定成功');
    });
  }
  function station(s){
    const u=s.usage;
    modal(s.label,details([['服务地址',s.base],['支持内容',s.web?'文件与静态网页':'仅文件'],['可用条件',s.local?'电脑和当前私网保持在线':'分享站保持在线'],
      ['存储占用',u?fileSize(u.storage)+' / '+fileSize(u.quota):'等待刷新'],['今日流量',u?fileSize(u.outbound)+' / '+fileSize(u.dailyLimit):'等待刷新']])+
      (s.error?warning(s.error):'')+(s.local?info('发布的快照保存在本机。删除链接不会改动原项目。'):control('unbind','解除绑定','x-danger')),
      {unbind:async()=>{
        if(!confirm('解除绑定会移除本机发布凭据。再次连接需要新的绑定码。'))return;
        await request('unbind',{site:s.id,confirm:true});dialog.close();await reload();
      }});
  }

  // Stage ordinary files on this computer first. Nothing is sent to a station until confirmation.
  async function stage(entries){
    const {accepted}=await request('filter',{paths:entries.map(e=>e.path)});
    const sum=accepted.reduce((s,i)=>s+entries[i].file.size,0);
    if(!accepted.length)throw new Error('所选文件均被排除，请检查敏感名称和目录。');
    if(accepted.length>6000||sum>4294967296)throw new Error('请缩小范围，每份分享最多 6000 个文件，共 4 GiB。');
    const {id}=await request('upload-start');
    try{
      let done=0;
      for(const n of accepted){
        const {path,file}=entries[n];
        progress('暂存到本机',done,sum);
        const res=await fetch('/api/sharing/upload?id='+id+'&path='+encodeURIComponent(path),{
          method:'POST',redirect:'error',headers:{'X-Qitai':'1','Content-Type':'application/octet-stream'},body:file});
        if(!res.ok)throw new Error((await res.json().catch(()=>null))?.error||'暂存失败，请重新选择文件。');
        done+=file.size;
      }
      return {id,skipped:entries.length-accepted.length};
    }catch(e){
      await request('upload-clear',{id}).catch(()=>{});
      throw e;
    }finally{const box=$('#x-progress');if(box)box.hidden=true;}
  }
  async function enumerate(entries){
    const list=[];
    let seen=0;
    async function walk(entry,base=''){
      if(++seen>12000||base.length>768)throw new Error('拖入的目录太大，请分批选择。');
      if(entry.isFile){
        const file=await new Promise((yes,no)=>entry.file(yes,no));
        list.push({path:base+file.name,file});
      }else if(entry.isDirectory){
        const reader=entry.createReader();
        for(;;){
          const part=await new Promise((yes,no)=>reader.readEntries(yes,no));
          if(!part.length)break;
          for(const item of part)await walk(item,base+entry.name+'/');
        }
      }
    }
    for(const entry of entries)await walk(entry);
    return list;
  }
  function drop(transfer){
    if(!transfer.files.length||!(appendFiles&&dialog.open||active()&&!dialog.open))return false;
    if(locked)return true;
    if(!dialog.open)compose();
    const target=appendFiles;
    const items=Array.from(transfer.items||[],it=>it.webkitGetAsEntry?.()).filter(Boolean);
    const list=items.length?enumerate(items):Promise.resolve(Array.from(transfer.files,file=>({file,path:file.name})));
    list.then(rows=>{if(target===appendFiles)target(rows);}).catch(fail);
    return true;
  }
  async function publish(item,forImport=false){
    if(!cache)await reload();
    compose(item,null,{},[],forImport);
  }
  function compose(project,original,defaults={},initial=[],forImport=false){
    const kind=project||original?.source?.project||forImport&&state.items.some(it=>it.kind==='static'&&!it.missing&&['HTML','HTM'].includes(it.format))?'project':original?.source?.paths?'paths':'files';
    const entries=[...initial];
    const chosen=defaults.project||project?.id||original?.source?.project;
    const source=defaults.source||kind;
    const projects=state.items.filter(it=>it.kind==='static'&&!it.missing&&(!forImport||['HTML','HTM'].includes(it.format)));
    const form=modal(original?'发布新版本':forImport?'分享项目副本':'高级发布',`<form id="x-compose" autocomplete="off">
      <p class="x-step">1 / 3　选择内容</p>
      ${forImport?info('好友可在栖台导入副本。撤销链接后，已保存的副本仍可使用。只想临时试用，请在项目菜单选择「临时体验」。'):''}
      ${!projects.length?info('项目库暂无可分享的静态网页。可先添加 HTML 项目，或在这里选择文件。'):''}
      <label class="field">内容来源<select name="source">
        ${projects.length?option('project','项目库中的网页项目',source==='project'):''}
        ${option('files','其他 · 文件或文件夹',source==='files')}
        ${option('paths','本机路径 · 可重复发布',source==='paths')}</select></label>
      <div data-source="files" class="x-drop">
        <strong id="x-chosen">将文件或文件夹拖到这里</strong>
        <div class="x-actions">${control('files','选取文件','soft','file')}${control('folder','选取文件夹','soft','folder')}${control('clear','清空','quiet')}</div>
        <input type="file" multiple id="x-files" hidden><input type="file" webkitdirectory multiple id="x-folders" hidden>
        ${info('可多选。单个文件最多 1 GiB，合计最多 4 GiB。网页如需在线体验，请选择静态项目。')}
      </div>
      <div data-source="project">
        <label class="field">静态项目<select name="project">${option('','请选择一个可用项目')+projects.map(it=>option(it.id,it.name,it.id===chosen)).join('')}</select></label>
        ${info('按项目的公开资源范围生成快照。后端服务可在项目菜单里选择临时体验。')}
      </div>
      <div data-source="paths">
        <label class="field">文件或文件夹路径 · 每行一项<textarea name="paths" rows="3" spellcheck="false">${esc(defaults.paths??original?.source?.paths?.join('\n'))}</textarea></label>
        ${control('choose','选取本机目录','soft','folder')}
        ${info('路径仅保存在本机，发布新版时会自动填入。新增内容仍需核对。')}
      </div>
      <div class="x-pair">${field('title','分享名称',defaults.title??original?.title??project?.name,'例如 旅行手记',80,'required')}
        ${field('author','作者署名',defaults.author??original?.author??preferences.get('share-author'),'公开的名字',80,'required')}</div>
      <label class="field">内容说明<textarea rows="2" name="description" maxlength="800" placeholder="需要的环境、使用方法等">${esc(defaults.description??original?.description??project?.desc)}</textarea></label>
      ${field('license','使用许可',defaults.license??original?.license,'可选，例如 仅供个人体验',120)}
      <label class="field">版本说明<textarea rows="2" name="note" maxlength="600" placeholder="可选，说明这次改动">${esc(defaults.note)}</textarea></label>
      ${submit('检查文件范围')}</form>`,{
        files:()=>$('#x-files').click(),folder:()=>$('#x-folders').click(),clear:()=>{entries.length=0;display();},
        choose:async()=>{
          const {path}=await api('pick',{kind:'folder'});
          if(path&&form.isConnected){const input=form.elements.paths;input.value=[input.value.trim(),path].filter(Boolean).join('\n');}
        }
      },async(form,values)=>{
        const settings=Object.fromEntries(values);
        const {source,paths,project,...meta}=settings;
        if(original)meta.work=original.work;
        let skipped=0;
        if(source==='project'){
          if(!project)throw new Error('请先选择静态项目。');
          meta.project=project;
        }else if(source==='paths'){
          meta.paths=paths.split('\n').map(s=>s.trim()).filter(Boolean);
        }else{
          if(!entries.length)throw new Error('请先选择文件或文件夹。');
          const batch=await stage(entries);
          meta.upload=batch.id;skipped=batch.skipped;
        }
        const result=await job('review',meta);
        draft=result.draft;
        if(skipped)result.excluded['敏感名称或不合规路径']=skipped;
        review(result,original,()=>compose(null,original,settings,entries,forImport),forImport&&result.manifest.kind==='web');
      });
    const fields=form.elements;
    function display(){
      $$('[data-source]',form).forEach(b=>b.hidden=b.dataset.source!==fields.source.value);
      const clear=$('[data-x=clear]',form);
      clear.hidden=clear.disabled=!entries.length;
      $('#x-chosen').textContent=entries.length?`已选择 ${entries.length} 个文件 · ${fileSize(entries.reduce((s,f)=>s+f.file.size,0))}`:'将文件或文件夹拖到这里';
    }
    appendFiles=rows=>{
      if(!rows.length)throw new Error('没有可用文件。');
      if(entries.length+rows.length>12000)throw new Error('一次最多检查 12000 个路径。');
      entries.push(...rows);
      fields.source.value='files';
      if(!fields.title.value)fields.title.value=rows[0].path.split('/')[0].slice(0,80);
      display();
    };
    for(const input of $$('input[type=file]',form))input.onchange=()=>{
      try{appendFiles(Array.from(input.files,file=>({file,path:file.webkitRelativePath||file.name})));}
      catch(e){fail(e);}
      finally{input.value='';}
    };
    fields.source.onchange=display;
    fields.project.onchange=()=>{
      const it=byId(fields.project.value);
      if(it&&!original){fields.title.value=it.name;fields.description.value=it.desc||'';}
    };
    display();
  }

  function filesTable(files,selectable=false,entry=''){
    return `<div class="x-files" tabindex="0">${files.map((r,i)=>selectable?
      `<label class="check"><input name="included" type="checkbox" checked value="${i}" ${r.path===entry?'disabled':''}>
      <span>${esc(r.path)}${r.path===entry?' · 入口':''}</span><small>${fileSize(r.size)}</small></label>`:
      `<div><span>${esc(r.path)}</span><small>${fileSize(r.size)}</small></div>`).join('')}</div>`;
  }
  const ttlField=()=>`<label class="field">有效期<select name="ttl">${[[3600,'1 小时'],[86400,'1 天'],[604800,'7 天'],[2592000,'30 天'],[0,'长期有效'],[-1,'自定分钟数']].map(([n,t])=>option(n,t,n===604800)).join('')}</select></label>
    <label class="field" id="x-time" hidden>分钟数<input type="number" name="minutes" value="60" min="1" max="525600"></label>`;
  function wireTime(form){
    const e=form.elements;
    e.ttl.onchange=()=>{e.minutes.disabled=$('#x-time').hidden=e.ttl.value!=='-1';};
    e.ttl.onchange();
  }
  const ttl=f=>Number(f.ttl.value)<0?Number(f.minutes.value)*60:Number(f.ttl.value);
  function review(result,original,back,forImport=false){
    const m=result.manifest;
    const excluded=Object.entries(result.excluded).map(([k,v])=>k+' × '+v).join('，');
    const hosts=cache.sites.filter(s=>!s.local&&(s.web||m.kind!=='web'));
    const targets=cache.network.filter(n=>n.ip!=='127.0.0.1');
    const form=modal('核对范围和权限',`<form id="x-review" autocomplete="off">
      <p class="x-step">2 / 3　核对将要发送的内容</p>
      <h3>${esc(m.title)} · v${m.revision}</h3>
      ${excluded?warning('已自动排除　'+excluded):''}
      ${result.external?warning('发现网络引用。静态体验限制外部请求，部分功能可能不可用。'):''}
      ${info('请逐项核对。自动检查可能漏掉隐私信息、压缩包内容和需要单独授权的素材。')}
      <label class="field">按文件名或目录筛选<input type="search" id="x-filter" placeholder="输入目录名和 /，可批量勾选或排除"></label>
      <div class="x-intro"><strong id="x-total"></strong>${control('all','全选','quiet')}${control('none','清空','quiet')}</div>
      ${original?info('沿用上次范围。新文件默认不选，入口始终保留。'+(result.removed?.length?'上次有 '+result.removed.length+' 项已不在本次范围。':'')):''}
      ${filesTable(m.files,true,m.entry)}
      ${m.kind==='web'?'<div class="x-intro"><span>只在本机打开已勾选的内容，不占访客名额。</span>'+control('preview','预览所选网页','soft','open')+'</div>':''}
      ${original?details([['发布位置',site(original.site).base],['原链接','保留有效期和访问密码，订阅者可见新版'],['下载权限',original.download?'允许':'关闭']]):
      `<label class="field">发布位置<select name="target">
          ${forImport?'<option value="" selected disabled>请选择对方可访问的私网或托管地址</option>':''}
          ${forImport?'':option('127.0.0.1','仅本机预览 · 手机无法使用此地址')}
          ${targets.map(n=>option(n.ip,`电脑直连 · ${n.label} · ${n.ip}`)).join('')}
          ${hosts.map(s=>option(s.id,`托管 · ${s.label} · ${s.base}`)).join('')}</select></label>
        <p id="x-where" class="x-warn"></p>
        ${!hosts.length?info('如需电脑关机后仍能访问，请先在「分享站」绑定支持此类内容的独立站点。'):''}
        <div class="x-pair">${ttlField()}${field('slots','访客名额 · 0 为不限','0','',5,'type="number" min="0" max="10000" required')}</div>
        ${field('password','访问密码 · 可选','','至少 8 个字符，请另行发送',64,'type="password" minlength="8" autocomplete="new-password"')}
        ${check('download','允许下载和保存副本',forImport,'对方可导入到项目库或从浏览器下载。停用链接不会删除对方已保存的副本。')}
        ${check('follow','跟随我发布的新版本',false,'默认固定此版本。开启后订阅者可收到更新提醒。')}`}
      ${check('confirm','已核对文件、发布位置与使用许可',false).replace('type="checkbox"','type="checkbox" required')}
      <div class="footer">${control('back','返回修改')}<button type="submit" class="primary">${original?'确认更新':'确认发布'}</button></div>
      </form>`,{
        back:async()=>{await request('discard',{draft});draft='';back();},all:()=>toggle(true),none:()=>toggle(false),
        preview:async()=>openURL((await request('preview',{draft,indices:selected()})).url)
      },async form=>{
        const e=form.elements;
        const indices=selected();
        if(!indices.length)throw new Error('至少保留一个文件。');
        const data={draft,indices,confirm:true};
        if(!original){
          const target=e.target.value;
          if(!target)throw new Error('请选择发布位置。');
          if(forImport&&target==='127.0.0.1')throw new Error('仅本机预览的链接无法分享给他人，请选择可互访的私网或已绑定站点。');
          if(site(target))data.site=target;else data.ip=target;
          data.policy={ttl:ttl(e),slots:Number(e.slots.value),password:e.password.value,follow:e.follow.checked,download:e.download.checked};
          if(m.kind==='files'&&!data.policy.download&&!indices.some(i=>/\.(md|txt|csv|tsv|json|ya?ml|toml|pdf|png|jpe?g|bmp|webp|gif|avif|apng|ico|mp3|wav|oga|ogg|aac|m4a|opus|flac|mp4|webm|m4v|mov|ogv)$/i.test(m.files[i].path)))
            throw new Error('这些文件不支持预览，请允许下载或更换文件。');
        }
        const res=await job('publish',data);
        draft='';
        preferences.set('share-author',m.author);
        section='sent';
        await reload();
        showLink(res.url,`3 / 3　已发布 v${res.revision} · 上传 ${res.uploaded} 个文件，共 ${fileSize(res.bytes)}`,res.work);
      });
    const inputs=$$('input[name=included]',form);
    if(result.selected){
      const last=new Set(result.selected);
      for(const input of inputs)if(!input.disabled)input.checked=last.has(Number(input.value));
    }
    const selected=()=>inputs.filter(el=>el.checked).map(el=>Number(el.value));
    function total(){
      const ids=selected();
      $('#x-total').textContent=`已选 ${ids.length} 项 · ${fileSize(ids.reduce((n,i)=>n+m.files[i].size,0))}`;
      form.elements.confirm.checked=false;
    }
    function toggle(on){
      for(const input of inputs)if(!input.disabled&&!input.parentElement.hidden)input.checked=on;
      total();
    }
    const search=$('#x-filter',form);
    search.oninput=()=>{
      const q=search.value.trim().toLowerCase();
      let count=0;
      inputs.forEach((input,i)=>{
        input.parentElement.hidden=!m.files[i].path.toLowerCase().includes(q);
        if(!input.parentElement.hidden)count++;
      });
      $('[data-x=all]',form).textContent=q?'选中匹配项 ('+count+')':'全选';
      $('[data-x=none]',form).textContent=q?'排除匹配项':'清空';
    };
    search.onkeydown=e=>{if(e.key==='Enter')e.preventDefault();};
    form.onchange=e=>{if(e.target!==form.elements.confirm)total();};
    total();
    if(!original){
      wireTime(form);
      const target=form.elements.target;
      if(forImport&&!targets.length&&!hosts.length){
        $('#x-where').textContent='没有可用的发布位置。请连接可信私网或绑定分享站，再重新打开分享中心。仍可预览所选网页。';
        target.disabled=true;
        $('button[type=submit]',form).disabled=true;
      }else target.onchange=()=>$('#x-where').textContent=!target.value?'同一局域网选择局域网地址，已互联的 Tailscale 用户可选私网地址。其他情况请选择托管。':site(target.value)?
        ('托管到 '+site(target.value).base+'。站点方能读取内容，流量按站点规则计费。'+
         (site(target.value).base.startsWith('http://127.0.0.1:')?'此入口仅本机可用。':'站点在其他设备在线运行时，作者电脑可关机。')):
        target.value==='127.0.0.1'?'仅当前电脑可访问，适合发布前测试。':'通过可信局域网或 Tailscale 直连，需要电脑和栖台保持在线。';
      target.onchange?.();
    }
  }

  function openURL(url){
    const a=document.createElement('a');
    a.target='_blank';a.rel='noopener noreferrer';a.href=url;a.click();
  }
  async function nearby(){
    const {offers}=await request('scan');
    modal('查找附近',`<p class="x-step">同一 Wi-Fi 或手机热点</p>
      ${info('请让对方开启附近可见，核对地址和尾号后再输入取件码。仅在可信私网使用，传输不加密。')}
      ${offers.map(o=>control('pick',o.address+' · '+o.tag,'soft','phone',o.id)).join('')||warning('没有发现发送端。检查无线客户端隔离和防火墙，或直接粘贴分享链接。')}
      <div class="footer">${control('retry','再次查找')}${control('manual','接收链接','primary')}</div>`,{
        retry:nearby,manual:()=>receive(),pick:id=>{
          const item=offers.find(o=>o.id===id);
          modal('核对发送端',`<form autocomplete="off">
            <p class="x-step">${esc(item.address)} · ${esc(item.tag)}</p>
            <label class="field">对方显示的 8 位取件码<input name="pin" required inputmode="numeric" pattern="[0-9]{8}" maxlength="8"></label>
            ${info('取件码仅用于获取链接，访问密码另行输入。')}
            <div class="footer">${control('again','返回')}<button class="primary">获取链接</button></div></form>`,
            {again:nearby},async(_,values)=>receive((await request('accept',{id,pin:values.get('pin')})).url));
        }
      });
  }
  async function advertise(work){
    const item=await request('advertise',{work});
    modal('附近可见 · 5 分钟',`<p>接收方打开栖台，点击「查找附近」，核对以下地址和尾号。仅在可信网络使用，传输未加密。</p>
      ${details([['发送端',item.host+':'+item.port],['尾号',item.work.slice(-6)]])}
      <h2>取件码　${esc(item.pin)}</h2>
      ${info('仅在可信私网使用，传输不加密。启动另一份附近分享会替换本次展示。关闭发现后，已发出的链接仍按原权限生效。')}
      <div class="footer">${control('stop','停止附近可见','primary')}</div>`,{
        stop:async()=>{await request('hide');dialog.close();notice('已停止附近可见');}
      });
  }
  function showLink(url,message,work){
    const local=url.startsWith('http://127.0.0.1:');
    const w=cache.items.find(w=>w.work===work);
    modal('分享链接',`<p class="x-step">${esc(message)}</p>
      ${local?warning('仅本机预览。需要发送到手机时，请新建分享并选择私网地址或托管。'):
        '<canvas id="x-qr" aria-label="分享二维码"></canvas>'}
      <label class="field">完整链接<input readonly id="x-url" value="${esc(url)}" spellcheck="false"></label>
      ${w&&!local?info(w.download?(w.kind==='web'?'好友可复制链接，在栖台核对作者并导入。项目会加入对方首页。':'好友可在浏览器下载文件，或在栖台导入后从「分享中心 → 我收到的」打开。'):'当前只允许在线查看和收藏。要让对方导入，请新建分享并允许下载。'):''}
      ${w?.slots?warning('预览时验证进入也会占用一个访客名额。'):''}
      ${info(w?.password?'访问密码请另行发送。请勿把完整链接放入截图或日志。':'拿到链接的人可以尝试访问，请妥善保管。')}
      <div class="x-actions">${w&&!local&&url.startsWith('http://')&&!url.startsWith('http://100.')?control('show','附近可见','soft','phone'):''}${control('copy','复制链接','primary','copy')}${!local?control('text','复制栖台分享文案','soft','shares'):''}${control('open','访客预览','soft','open')}
      ${w?control('manage','管理分享','quiet'):''}</div>`,{
        show:()=>advertise(work),text:async()=>{
          const message=`【栖台分享】\n${url}\n复制这段文字，打开栖台${w?.download?'查看并导入保存':'查看并收藏'}。`;
          try{await navigator.clipboard.writeText(message);mark(url).catch(()=>{});notice('已复制分享文案，密码请单独发送');}
          catch{$('#x-url').select();notice('请复制已选中的链接');}
        },
        copy:async()=>{
          try{await navigator.clipboard.writeText(url);mark(url).catch(()=>{});notice('已复制完整链接');}
          catch{$('#x-url').select();notice('请复制已选中的链接');}
        },open:()=>openURL(url),manage:()=>manage(w)
      });
    if(!local)try{window.drawQR($('#x-qr'),url);}catch{$('#x-qr').hidden=true;notice('二维码容量有限，请复制链接');}
  }
  async function change(w,action,extra={}){
    const result=await request('manage',{work:w.work,action,confirm:true,...extra});
    await reload();
    return result;
  }
  function manage(w){
    const s=site(w.site);
    const enabled=w.state==='active',inactive=['missing','revoked'].includes(w.state);
    const ask=async(action,msg)=>{
      if(!confirm(msg))return;
      const res=await change(w,action);
      if(res.url)showLink(res.url,'已换链，旧地址和旧会话失效',w.work);
      else{dialog.close();notice(action==='revoke'?'已撤销，已保存的独立副本不受影响':'已移除分享，原文件保留');}
    };
    modal(w.title,`<p class="x-step">${esc(statuses[w.state])} · ${esc(description(w))}</p>
      ${s.error?warning(s.error):''}
      ${details([['作者',w.author],['发布到',s.base],['访问条件',s.local?'电脑和所选网络需在线':'独立分享站在线即可'],['有效期',until(w.expires)],['访问名额',w.visitors+' / '+(w.slots||'不限')+' 个会话'],
        ['权限',[w.password?'需密码':'凭链接',w.download?'允许下载':'关闭下载',w.follow?'跟随发布':'固定版本'].join(' · ')],['版本说明',w.note],['许可',w.license]])}
      <div class="x-actions">
      ${enabled?control('url','链接与二维码','primary','qr'):''}${enabled&&w.follow?control('update','发布新版','soft','sync'):''}
      ${w.state!=='missing'?control('history','版本与记录','soft','recent'):''}</div>
      <div class="x-actions">${!inactive?control('renew','修改有效期','quiet')+control('rotate','更换链接','quiet')+control('revoke','撤销','x-danger'):''}
      ${control('delete',w.state==='missing'?'移除记录':'删除分享副本','x-danger')}</div>`,{
      url:async()=>showLink((await request('link',{work:w.work})).url,w.title,w.work),
      history:async()=>{
        const log=await request('manage',{work:w.work,action:'history'});
        modal('版本与记录',`<h3>发布版本</h3>${details(log.releases.map(r=>['v'+r.revision+' · '+fileSize(r.size),[date(r.created),r.note].filter(Boolean).join('\n')]))}
          <h3>最近记录</h3>${details(log.events.map(r=>[r.event,date(r.ts)]))}${control('back','返回管理')}`,{back:()=>manage(w)});
      },
      update:()=>compose(null,w),
      renew:()=>{
        const form=modal('修改有效期',`<form>${info('有效期从本次确认起计算。')+ttlField()+submit('确认有效期')}</form>`,{},async f=>{
          await change(w,'renew',{ttl:ttl(f.elements)});manage(cache.items.find(r=>r.work===w.work));
        });
        wireTime(form);
      },
      rotate:()=>ask('rotate','立即替换链接并清空旧会话？旧链接和订阅将失效，访问密码不变。'),
      revoke:()=>ask('revoke','立即撤销且不再恢复此链接？已发送的文件和别人保存的副本无法收回。'),
      delete:()=>ask('delete',w.state==='missing'?'移除本站已删除的记录？':'永久删除此分享在站点的全部版本并停止链接？电脑项目和已接收的副本会保留。')
    });
  }

  // Recipient actions never imply approval to run or to update an application.
  // Only the focused loopback manager examines plain text. No text or credential
  // leaves the browser until the user chooses to contact the displayed origin.
  function extractShare(value){
    if(typeof value!=='string'||value.length>4096)return '';
    const found=new Set();
    const pattern=/(?:^|[\s「『【（(<［\["'：，。；“‘])((https?):\/\/([a-z0-9.-]{1,240})(?::([0-9]{1,5}))?\/s\/[0-9a-f]{24}#[A-Za-z0-9_-]{43})(?=$|[\s」』】）)>］\]"'，。；！？、,;!”’]|[.](?:\s|$))/g;
    for(const [,link,scheme,host,port] of value.matchAll(pattern)){
      if(port&&(String(Number(port))!==port||+port>65535))continue;
      if(scheme==='http'){
        if(!port||+port<1024||! /^(?:[0-9]{1,3}\.){3}[0-9]{1,3}$/.test(host))continue;
        const parts=host.split('.');
        if(parts.some(p=>+p>255||String(+p)!==p))continue;
        const [a,b]=parts.map(Number);
        if(!(host==='127.0.0.1'||a===10||a===172&&b>=16&&b<=31||a===192&&b===168||a===100&&b>=64&&b<=127))continue;
      }else{
        const labels=host.split('.');
        if(port&&+port!==443&&+port<1024||labels.length<2||!/[a-z]/.test(labels[labels.length-1])
          ||labels.some(p=>!/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(p)))continue;
      }
      found.add(link);
    }
    return found.size===1?[...found][0]:'';
  }
  let scanId=0,scanTimer,lastSeen='';
  const autoEnabled=()=>preferences.get('share-clipboard')!=='off';
  const eligible=()=>state?.local&&state.sharing&&window.top===window.self&&!document.hidden&&document.hasFocus()
    &&!dialog.open&&!locked&&!loading&&!document.activeElement?.matches('input,textarea,select,[contenteditable]')
    &&(page==='home'||page==='shares');
  async function mark(link,onlyNew=false){
    if(!link||!globalThis.crypto?.subtle)return !onlyNew;
    const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(link));
    const key=Array.from(new Uint8Array(digest),n=>n.toString(16).padStart(2,'0')).join('');
    const old=preferences.get('last-share-clip').split('|');
    if(onlyNew&&(lastSeen===key||old[0]===key&&Date.now()-Number(old[1])<86400000))return false;
    lastSeen=key;
    preferences.set('last-share-clip',key+'|'+Date.now());
    return true;
  }
  async function scan(){
    if(!autoEnabled()||!eligible()||!navigator.clipboard?.readText||!navigator.permissions?.query)return;
    const id=++scanId;
    try{
      const permission=await navigator.permissions.query({name:'clipboard-read'});
      if(permission.state!=='granted'||!autoEnabled()||!eligible()||id!==scanId)return;
      const link=extractShare(await navigator.clipboard.readText());
      if(!link||!eligible()||!autoEnabled()||id!==scanId||!await mark(link,true))return;
      if(eligible()&&autoEnabled()&&id===scanId)receive(link);
    }catch{} // A denied permission never blocks manual paste.
  }
  function checkClipboard(){
    clearTimeout(scanTimer);
    scanTimer=setTimeout(scan,220);
  }
  window.addEventListener('focus',checkClipboard);
  document.addEventListener('visibilitychange',checkClipboard);
  if(navigator.clipboard?.addEventListener)navigator.clipboard.addEventListener('clipboardchange',checkClipboard);
  document.addEventListener('paste',event=>{
    if(!event.isTrusted||!eligible()||event.defaultPrevented||event.target.closest?.('input,textarea,[contenteditable]'))return;
    const link=extractShare(event.clipboardData?.getData('text/plain'));
    if(!link)return;
    event.preventDefault();++scanId;mark(link).catch(()=>{});receive(link);
  });
  async function pasteLink(){
    ++scanId;
    let link='';
    try{link=extractShare(await navigator.clipboard.readText());}catch{}
    if(!state?.local||dialog.open||document.hidden)return;
    if(link)mark(link).catch(()=>{});
    receive(link,true);
  }
  function clipSettings(){
    modal('剪贴板识别',`<form>${check('automatic','回到栖台时识别分享链接',autoEnabled(),
      '仅在项目首页或分享中心处于前台且浏览器已授权时读取文本。在本机识别，确认前不会连接分享站。')}
      ${info('关闭后仍可按 Ctrl + V 或点「设置 → 导入分享」手动粘贴。同一条链接短时间内只自动提示一次。')}
      ${submit('保存设置')}</form>`,{},async f=>{
        preferences.set('share-clipboard',f.elements.automatic.checked?'on':'off');++scanId;
        dialog.close();notice('已保存剪贴板设置');
      });
  }
  function receive(prefilled='',manual=false){
    const badLink=value=>value.includes('/_qitai/#')?'这是临时体验链接，请在浏览器打开。要保存副本，请联系作者发送项目副本链接。':'请粘贴一条完整的栖台分享链接，保留 # 和后面的内容。';
    const link=extractShare(prefilled);
    const origin=link?new URL(link).origin:'';
    const form=modal(link?'识别到栖台分享':'接收分享链接',`<form id="x-link" autocomplete="off">
      ${link?`<p class="x-step">要导入并保存这份分享吗？</p>${details([['分享来源',origin]])}
        <p class="hint">请只连接你信任的站点。点击「查看分享」后才会验证链接，可能占用一个名额。核对内容后再决定是否保存。</p>`:
        field('url','完整分享链接或分享文案','','请粘贴一条包含 # 的栖台分享链接',4096,'required spellcheck="false"')+
        '<p id="x-source" class="hint" role="status"></p>'}
      ${field('password','访问密码 · 可选','','仅输入本次分享的密码',64,'type="password" autocomplete="off"')}
      ${!link?info('确认后将连接该站点，可能占用一个名额。请核对地址。此步仅读取并检查清单。'):''}
      <div class="footer">${control('cancel','暂不导入','quiet')}<button class="primary" type="submit">${link?'查看分享':'验证链接'}</button></div></form>`,
      {cancel:()=>dialog.close()},async(f,values)=>{
        const url=link||extractShare(values.get('url'));
        if(!url)throw new Error(badLink(values.get('url')));
        mark(url).catch(()=>{});
        const res=await job('receive/inspect',{url,password:values.get('password')});
        f.reset();confirmImport(res);
      });
    if(!link){
      form.elements.url.oninput=()=>{
        const item=extractShare(form.elements.url.value);
        $('#x-source').textContent=item?'将验证 '+new URL(item).origin:
          form.elements.url.value?badLink(form.elements.url.value):'';
      };
      if(manual)$('#x-source').textContent='未能自动识别，请直接在上方粘贴。';
      form.elements.url.focus();
    }
  }
  function confirmImport(res){
    const r=res.item,web=r.latest.kind==='web',existing=!!r.copies.length;
    const canImport=!existing&&r.policy.download;
    const target=web?'首页的「已导入的项目」':'「分享中心 → 我收到的」';
    const bookmark=res.existing?'更新收藏':'收藏链接';
    const importLabel=web?'导入并保存项目':'导入并保存文件';
    modal(r.latest.title,`<form id="x-remember">
      ${identity(r)}
      ${canImport?info('收藏只保存链接，离线使用请选「'+importLabel+'」。'+(web?'离线项目只能访问随附资源，依赖后端的功能可能无法使用。':'')):''}
      <details><summary>检查文件清单 · ${r.latest.count}</summary>${filesTable(res.files)}</details>
      ${field('remark','本机备注',r.remark,'可选，仅在这台电脑显示',140)}
      ${r.policy.follow?check('subscribe','订阅新版提醒',r.subscribed,'定期检查并在消息中心提醒，更新需再次确认。'):''}
      ${existing?info('已在本机保存过。可查看已有版本，也可更新收藏后核对差异，不会覆盖原副本。'):
        canImport?info(`保存后可从${target}打开，需预留 ${fileSize(r.latest.size)} 空间。不会自动运行。`):
        warning('分享者未开放下载。可以收藏链接，无法导入本机副本。')}
      <div class="footer">
        ${existing?control('existing','查看已有副本','primary'):''}
        <button type="submit" class="${canImport||existing?'soft':'primary'}">${bookmark}</button>
        ${canImport?`<button type="submit" class="primary" value="import">${importLabel}</button>`:''}
      </div></form>`,{existing:()=>revisit(r.id)},async(f,values,submitter)=>{
        const data={id:r.id,review:res.review,subscribe:!!f.elements.subscribe?.checked,remark:f.elements.remark.value};
        const saving=canImport&&submitter?.value==='import';
        if(saving)await job('receive/import',{...data,confirm:true});
        else await request('receive/remember',data);
        await revisit(r.id);
        notice(saving?(web?'已保存到首页，可离线打开':'已保存到我收到的'):res.existing?'已更新收藏':'已收藏链接，尚未下载副本');
      });
  }
  const identity=r=>`<p class="x-step">${esc(description(r.latest))}</p>
    ${details([['分享者',r.latest.author],['来源',r.base],['发布指纹',r.fingerprint],['有效期',until(r.policy.expires)],
      ['使用许可',r.latest.license||'未注明'],['说明',r.latest.description],['版本说明',r.latest.note],
      ['权限',[r.policy.download?'允许下载':'仅在线查看',r.policy.follow?'可订阅':'固定版本'].join(' · ')]])}`;
  async function revisit(id){
    section='received';await reload();
    await refresh();
    const r=cache.received.find(row=>row.id===id);
    if(r)record(r);
  }
  function record(r){
    const c=currentCopy(r),m=r.latest,web=m.kind==='web';
    const remote=!r.stopped;
    const act=(action,body={})=>request('receive/'+action,{id:r.id,...body});
    const local=async(copy,folder)=>{const res=await act('open',{copy,folder});if(res.url)openURL(res.url);};
    const online=async()=>{const res=await act('link');openURL(res.url);};
    modal(m.title,`${r.error?warning(r.error):''}${identity(r)}
      ${r.remark?info('本机备注 · '+r.remark):''}
      ${c?`<div class="x-intro"><strong>本机副本 v${c.revision}</strong><small>${esc(fileSize(c.size))}</small></div>`:''}
      <div class="x-actions">
      ${c&&web?control('offline','离线打开','primary','open'):''}
      ${c?control('folder','所在文件夹',web?'soft':'primary','folder'):''}
      ${remote&&r.policy.download?control('diff',c?'查看更新':'保存副本',c?'soft':'primary','downloads'):''}
      ${remote?control('online','查看原链接','soft','link'):''}</div>
      ${remote?`<div class="x-actions">${!c||!r.policy.download?control('check','检查更新','quiet','sync'):''}
        ${r.policy.follow?control('subscribe',r.subscribed?'取消订阅':'订阅更新','quiet'):''}</div>`:''}
      ${info((r.subscribed?'已订阅 · ':'')+'上次检查 '+date(r.checked))}
      ${r.copies.length?`<details><summary>已保存的版本 · ${r.copies.length}</summary>
        ${r.copies.map(v=>`<div class="x-version"><span>v${v.revision} · ${esc(date(v.created))}</span>
          ${control('browse','文件夹','quiet','',v.id)}${c?.id!==v.id?control('restore','切换到此版','soft','',v.id):'<small>当前</small>'}${control('removeCopy','移除','x-danger','',v.id)}</div>`).join('')}</details>`:''}
      <div class="x-actions">${control('remark','编辑备注','quiet')}${!r.localOnly||!r.copies.length?control('forget',r.localOnly?'移除记录':'移除收藏','x-danger'):''}</div>`,{
      offline:()=>local(c.id,false),folder:()=>local(c.id,true),browse:key=>local(key,true),online,
      subscribe:async()=>{await act('subscribe',{enabled:!r.subscribed});await revisit(r.id);notice(r.subscribed?'已取消订阅':'已订阅新版提醒，更新前会请你确认');},
      check:async()=>{
        try{await act('check');}finally{await revisit(r.id);}
        notice('已检查最新版本');
      },
      diff:async()=>{
        try{diff(await job('receive/diff',{id:r.id}));}
        catch(e){await revisit(r.id);throw e;}
      },
      removeCopy:async copy=>{
        if(!confirm('删除选中的本机副本及其中的文件？不影响发布者和其他版本。若链接已失效，将无法重新下载。'))return;
        await act('remove-copy',{copy,confirm:true});await revisit(r.id);
      },
      restore:async copy=>{await act('restore',{copy});await revisit(r.id);},
      remark:()=>modal('编辑备注',`<form>${field('remark','本机备注',r.remark,'',140)+submit('保存备注')}</form>`,{},async f=>{
        await act('remark',{remark:f.elements.remark.value});await revisit(r.id);
      }),
      forget:async()=>{
        if(!confirm(r.localOnly?'移除此条本机记录？':'移除链接和凭据并停止订阅？已保存的版本仍可在「我收到的」中打开。'))return;
        await act('forget',{confirm:true});dialog.close();await reload();
      }
    });
  }
  function diff(plan){
    const r=plan.item,m=r.latest,c=currentCopy(r);
    const same=c&&c.hash===plan.hash&&!plan.dirty;
    const counts=`新增 ${plan.added.length} · 变化 ${plan.changed.length} · 移除 ${plan.removed.length}`;
    const list=(label,paths)=>paths?.length?`<details><summary>${label} · ${paths.length}</summary>
      <div class="x-paths">${paths.map(esc).join('\n')}</div></details>`:'';
    modal(c?'查看更新':'确认保存副本',`<form>
      <p class="x-step">${c?'本机 v'+c.revision+' → ':''}作者 v${m.revision} · ${esc(m.title)}</p>
      ${m.note?info(m.note):''}
      ${plan.dirty?warning('当前副本已有本机改动或缺失，只能另存。原文件会完整保留。')+list('本机差异（最多显示 100 项）',plan.local):''}
      ${same?info('已是本机当前版本，文件校验通过。'):details([['文件对比',counts],['预计下载',fileSize(plan.bytes)+'，本机文件校验失败时会重新下载'],['新副本占用',fileSize(m.size)],['许可',m.license||'未注明']])}
      ${c?list('新增',plan.added)+list('变化',plan.changed)+list('移除',plan.removed):filesTable(plan.files)}
      ${info('校验后保存至独立文件夹，旧版本保留。不会在后台安装或执行。')}
      <div class="footer">${control('back','返回')}${same?'':`<button type="submit" class="primary">${plan.dirty?'另存新副本':c?'确认更新':'确认保存'}</button>`}</div></form>`,
      {back:()=>revisit(r.id)},async()=>{
        if(same)return;
        const saved=await job('receive/save',{id:r.id,hash:plan.hash,separate:plan.dirty,confirm:true});
        await revisit(r.id);notice(`已保存 · 下载 ${saved.downloaded} 个文件，${fileSize(saved.bytes)}`);
      });
  }
  async function homeAction(id,copy,manage){
    if(manage)return revisit(id);
    const res=await request('receive/open',{id,copy});
    if(res.url)openURL(res.url);
  }
  function library(){section='received';navigate('shares');}
  return {draw,publish,drop,pasteLink,homeAction,clipSettings,checkClipboard,library};
})();
