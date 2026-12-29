"use strict";
// This asset is served only on the local manager. It is never bundled in an APK.
window.QitaiDesktop=(()=>{
  function ready(){
    if(!state?.local)return;
    for(const item of $$('aside [data-do="smart-scan"]')){
      if(!$('[data-smart-count]',item))item.insertAdjacentHTML('beforeend','<small data-smart-count hidden></small>');
    }
    window.QitaiSmart?.watch();
  }
  async function drop(){
    const {path}=await api('pick',{kind:'drop'});
    if(path&&state.local)window.QitaiSmart.open(path);
  }
  function allowDrop(event){
    if(!state?.local)return false;
    const files=event.dataTransfer?.types.includes('Files');
    if(!files&&event.target.closest('input,textarea'))return false;
    return files||event.dataTransfer?.types.some(t=>t==='text/plain'||t==='text/uri-list');
  }
  document.addEventListener('dragover',e=>{
    if(!allowDrop(e))return;
    e.preventDefault();
    e.dataTransfer.dropEffect='copy';
    (dialog.open?dialog:document.body).classList.add('drop-active');
  });
  function clearDrop(){
    document.body.classList.remove('drop-active');
    dialog.classList.remove('drop-active');
  }
  document.addEventListener('dragleave',e=>{if(!e.relatedTarget)clearDrop();});
  document.addEventListener('dragend',clearDrop);
  document.addEventListener('drop',e=>{
    clearDrop();
    if(!allowDrop(e))return;
    e.preventDefault();
    if(window.QitaiShares?.drop(e.dataTransfer))return;
    if(dialog.open&&!$('#smart-source')&&!$('#import')){
      notice('请先完成当前操作，再添加项目。');return;
    }
    const d=e.dataTransfer;
    if(d.files.length){
      const entry=d.items?.[0]?.webkitGetAsEntry?.();
      if(d.files.length!==1||entry?.isDirectory){
        window.QitaiSmart.open();
        notice('浏览器无法读取原目录位置。请点「拖入原文件或文件夹」或选择文件夹。');
        return;
      }
      const transfer=new DataTransfer();
      transfer.items.add(d.files[0]);
      importMenu();
      $('#import [name=file]').files=transfer.files;
    }else{
      const value=(d.getData('text/uri-list')||d.getData('text/plain')).trim();
      if(value&&!/[\r\n]/.test(value))window.QitaiSmart.open(value);
    }
  });

  function templates(form){
    const area=document.createElement('div');
    area.className='quick-share';
    area.innerHTML='<span>快捷设置</span><div>'+
      ['本机预览','单人体验 15 分钟','小组体验 1 小时'].map((name,i)=>
        '<button type="button" class="soft" data-preset="'+i+'">'+name+'</button>').join('')+
      '</div><p class="hint">保留已有密码。体验模板沿用你选择的网络，不会主动开放公网。</p>';
    $('.visitor-files',form).after(area);
    area.onclick=e=>{
      const button=e.target.closest('button[data-preset]');
      if(!button)return;
      const n=Number(button.dataset.preset);
      const {access,lifetime,limit,download,publicConfirmed}=form.elements;
      if(!n)access.value='127.0.0.1';
      access.onchange();
      lifetime.value=n===2?'3600':'900';
      lifetime.onchange();
      limit.value=n===2?'5':'1';
      download.checked=publicConfirmed.checked=false;
      notice(n&&access.value==='127.0.0.1'?'当前仅本机可见，请选择访客可以访问的网络。':
        '已填入期限和人数，打包下载已关闭。请核对后生成。');
    };
  }

  function click(selector,fn,root=dialog){
    for(const b of $$(selector,root))b.onclick=()=>run(b,()=>fn(b));
  }
  const date=stamp=>new Date(stamp*1000).toLocaleString('zh-CN',{hour12:false});
  async function history(back='settings'){
    const result=await api('health/history');
    present('配置备份',`<div class="sys-summary"><strong>本机配置历史</strong>
      <p>项目或扫描目录变动时自动记录，保留最近 20 份。可恢复名称、分类、收藏、入口与端口。</p></div>
      <p class="hint">不包含原文件、导入副本、网页数据、签名、配对授权和访客链接。更换电脑请使用「设置 → 整机备份与迁移」。</p>
      ${result.error?'<p class="bad">'+esc(result.error)+'</p>':''}
      <button type="button" id="snapshot" class="soft full">${icon('add',16)}立即备份</button>
      <h3>历史记录</h3>
      ${result.rows.map(r=>`<button type="button" data-snapshot="${esc(r.id)}" class="action" ${r.count==null?'disabled':''}>
        ${icon('recent')}<span>${date(r.created)}<small>${r.count==null?'文件损坏，无法恢复':r.count+' 个项目'}</small></span>预览${icon('chev',17)}</button>`).join('')||'<p class="hint">尚无备份。</p>'}`,back);
    click('#snapshot',async()=>{
      await api('health/backup');
      await history(back);notice('已备份当前配置。');
    });
    click('[data-snapshot]',b=>preview(b.dataset.snapshot,back));
  }

  async function preview(id,back){
    const data=await api('health/preview',{id});
    const group=(title,rows)=>rows.length?`<h3>${title} · ${rows.length}</h3>
      <p class="hint">${rows.map(esc).join('、')}</p>`:'';
    present('预览恢复',`<p class="explain">将保留后来新增的 ${data.retained} 个项目。新恢复或切换入口的项目仅电脑可见，变更入口时将停止对应托管服务并撤销旧访客链接。</p>
      ${group('重新加入',data.added)}${group('恢复配置',data.changed)}${group('跳过缺失或已删除的副本',data.skipped)}
      <h3>恢复后的扫描目录 · ${data.roots.length}</h3><p class="hint">${data.roots.map(esc).join('<br>')||'未选择目录'}</p>
      ${group('恢复启动脚本',data.scripts)}
      ${data.scripts.length?check('restoreTrust','我已检查并信任上列脚本及其项目目录',false):''}
      <p class="hint">确认前会再保存一次当前配置。设备授权和已撤销的共享不会被恢复。</p>
      <div class="footer">${btn('history',null,'返回','soft')}<button id="restore" type="button" class="primary">确认恢复</button></div>`,'history','editor');
    for(const button of $$('[data-do=history]',dialog))button.dataset.back=back;
    click('#restore',async()=>{
      const trust=!!$('[name=restoreTrust]')?.checked;
      if(data.scripts.length&&!trust)throw new Error('请先确认脚本信任。');
      await api('health/restore',{id,revision:data.revision,confirm:true,trust});
      dialog.close();await refresh(true);notice('项目配置已恢复。');
    });
  }

  async function health(){
    present('系统健康','<p id="health-wait" class="hint">正在检查本机环境、网络和项目…</p>','settings','editor');
    const pending=$('#health-wait');
    const result=await api('health/check',{},90000);
    if(!pending?.isConnected)return;
    const entries=result.rows.sort((a,b)=>Number(b.warn)-Number(a.warn));
    const labels={ops:'诊断',repair:'重新定位',history:'查看备份',roots:'管理目录',connect:'连接手机',releases:'界面更新',edit:'编辑项目','fix-port':'修改端口'};
    present('系统健康',`<div class="sys-summary">
      <strong>${result.issues?result.issues+' 项需要处理':'检查完成，未发现异常'}</strong>
      <p>共 ${result.projects} 个项目 · ${new Date().toLocaleTimeString('zh-CN')} 检查</p></div>
      <div id="health-checks">${entries.map((row,i)=>{
        const detail=`<i class="health-dot"></i><span>${row.warn?'需要处理 · ':''}${esc(row.label)}<small>${esc(row.info)}</small></span>`;
        return row.action?`<button class="action" data-check="${i}" data-issue="${row.warn}" type="button">${detail}${esc(labels[row.action]||'查看')} ›</button>`
          :`<div class="action" data-issue="${row.warn}">${detail}</div>`;
      }).join('')}</div>
      <div class="footer">${btn('history','folder','配置备份','soft','data-back="health"')}${btn('health','sync','重新检查','primary')}</div>`,'settings','editor');
    click('[data-check]',b=>{
      const {action,id,port}=entries[Number(b.dataset.check)];
      const it=byId(id);
      if(id&&!it)throw new Error('项目已变更，请重新检查。');
      switch(action){
        case 'health':return health();
        case 'ops':return window.QitaiOps.open(id);
        case 'history':return history('health');
        case 'connect':return connect(false);
        case 'repair':return window.QitaiSmart.repair(id);
        case 'roots':return manageRoots('health');
        case 'edit':return edit(it);
        case 'releases':return releasePanel();
        case 'fix-port':
          edit(it);
          $('.port-options').open=true;
          if(port)$('#editor [name=projectPort]').value=port;
          $('#editor [name=projectPort]').focus();
          notice('请核对新地址。更换端口后网页原有本地记录不会自动迁移。');
          break;
      }
    });
  }
  // Optional convenience for local owners. Never persist the plaintext or include it in the URL.
  function servicePassword(form,tools){
    const input=form.elements.password;
    tools.innerHTML='<button type="button" class="soft">随机生成</button>'+
      '<button type="button" class="soft">显示密码</button>'+
      '<button type="button" class="soft">复制密码</button>';
    const [generate,reveal,copy]=tools.querySelectorAll('button');
    function show(visible){
      input.type=visible?'text':'password';
      reveal.textContent=visible?'隐藏密码':'显示密码';
    }
    generate.onclick=()=>{
      const symbols='ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
      input.value=Array.from(crypto.getRandomValues(new Uint8Array(20)),n=>symbols[n%32]).join('');
      show(false);
      input.dispatchEvent(new Event('input',{bubbles:true}));
      notice('已生成随机密码，请先记下或复制密码。');
    };
    function hasPassword(){
      if(input.value)return true;
      input.focus();
      notice('请先输入密码，或点「随机生成」。');
      return false;
    }
    reveal.onclick=()=>{if(input.type==='text'||hasPassword())show(input.type==='password');};
    copy.onclick=async()=>{
      if(!hasPassword())return;
      try{
        await navigator.clipboard.writeText(input.value);
        notice('已复制密码，请与链接分开发送。');
      }catch{
        show(true);input.focus();input.select();notice('请手动复制选中的密码。');
      }
    };
    form.elements.access.addEventListener('change',()=>show(false));
    $('#service-gate',form).addEventListener('change',()=>show(false));
  }
  return {ready,drop,health,history,templates,servicePassword};
})();
window.addEventListener('DOMContentLoaded',()=>{
  if(state?.local){nav();window.QitaiDesktop.ready();}
});
