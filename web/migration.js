"use strict";

// Loaded by the loopback dashboard only. Passwords never go into URLs or local storage.
window.QitaiMigration=(()=>{
  const button=(id,label,cls='soft')=>'<button type="button" class="'+cls+
    '" data-migrate="'+id+'">'+label+'</button>';
  const note=(message,bad=false)=>'<p class="hint'+(bad?' bad':'')+'">'+esc(message)+'</p>';
  const pass=(id,title)=>'<label class="field"><span>'+title+'</span><input type="password" id="'+
    id+'" autocomplete="new-password" maxlength="256" minlength="12"></label>';
  const locationField=(id,label,kind,path='')=>'<label class="field"><span>'+esc(label)+
    '</span><input type="text" maxlength="4096" id="'+id+'" value="'+esc(path)+
    '"></label><div class="file-actions">'+button('pick-'+id+'-'+kind,'浏览…')+'</div>';
  const size=n=>n<1048576?Math.ceil(n/1024)+' KiB':(n/1048576).toFixed(1)+' MiB';

  async function open(){
    if(!state.local)return;
    let options=await api('migration/options');
    present('整机备份与迁移','<div id="migration-panel"></div>','settings','editor');
    const panel=$('#migration-panel');
    let token='',working=false;
    const valid=()=>panel.isConnected&&dialog.open;
    const value=id=>$('#'+id,panel)?.value||'';
    function main(){
      panel.innerHTML='<p class="explain">把栖台换到新电脑。旧电脑先导出加密文件，新电脑再检查和恢复。</p>'+
        button('exportPage','导出整机备份','primary full')+
        note('包含项目库、扫描目录、进度记录、手机发布与签名、个人 APK 签名、适配和已导入副本。可另选静态网页与资源。')+
        button('restorePage','检查或恢复备份','soft full')+
        note(options.blocked||'恢复仅适用于空实例。先检查路径与签名，再确认写入。')+
        note('浏览器和手机上的网站存储、登录状态、离线下载、后端代码、数据库和运行环境需另行迁移。');
    }
    function write(){
      const rows=options.items.map((i,n)=>check('embed'+n,i.name,false,i.path)).join('');
      panel.innerHTML=locationField('folder','保存到','folder')+
        (rows?'<details><summary>随包带走静态项目文件 · 可选</summary>'+
        note('仅复制栖台可访问的发布文件。未选项目保留路径，换电脑后可以重新定位。')+
        rows+'</details>':'')+
        pass('password','设置备份密码（至少 12 个字符）')+pass('again','再次输入密码')+
        note('备份含签名私钥。请使用独立强密码，单独保存。密码丢失后无法恢复。')+
        '<div class="footer">'+button('main','返回')+button('export','加密导出','primary')+'</div>';
    }
    function read(){
      panel.innerHTML=locationField('archive','加密备份文件（.qitai）','backup')+
        pass('password','备份密码')+locationField('folder','带入的静态文件存放目录（如有）','folder')+
        check('adapters','恢复手机适配脚本的绑定',false,'默认停用。仅在信任备份中的脚本时勾选。')+
        '<div id="migrate-paths"></div><div class="footer">'+button('main','返回')+
        button('preview','检查备份','primary')+'</div><div id="migrate-result"></div>';
    }
    function preview(p){
      token=p.token||'';
      $('#migrate-paths',panel).innerHTML=p.paths.map(row=>
        locationField('move'+row.id,(row.valid?'已找到 · ':'待定位 · ')+row.name,row.kind,row.path)).join('');
      const result=$('#migrate-result',panel);
      result.innerHTML='<h3>恢复前检查</h3>'+note(new Date(p.created*1000).toLocaleString()+' · '+
        p.projectCount+' 个项目 · '+p.files+' 个文件 · '+p.progress+' 份进度记录')+
        note('手机签名指纹　'+(p.identity.fingerprint||'未生成')+
          (p.identity.personal?' · 含个人 APK 签名':''))+
        (p.destination?note('新建项目目录　'+p.destination):'')+
        (p.adapters?note(p.adapters+' 个手机适配绑定，'+($('[name=adapters]',panel).checked?'将恢复':'将停用')):'')+
        p.scripts.map(s=>note(s.name+' 的启动脚本需重新授权　'+s.path)).join('')+
        p.warnings.map(s=>note(s)).join('')+p.errors.map(s=>note(s,true)).join('')+
        (p.blocked?note(p.blocked,true):'')+
        (token?note('请核对原电脑的指纹。原有设备授权、访客、共享和脚本托管不会启用。写入前会用同一密码保护当前空实例。')+
          check('confirmed','我信任此备份并已核对签名和项目来源',false)+
          button('restore','确认恢复到空实例','primary full'):'');
      result.scrollIntoView({block:'nearest'});
    }
    function invalidate(){
      token='';
      const result=$('#migrate-result',panel);
      if(result)result.innerHTML='';
    }
    panel.addEventListener('input',e=>{
      if(e.target.name!=='confirmed')invalidate();
      if(e.target.id==='archive')$('#migrate-paths',panel).innerHTML='';
    });
    panel.addEventListener('click',e=>{
      const b=e.target.closest('[data-migrate]');
      if(!b||working||!valid())return;
      run(b,async()=>{
        const action=b.dataset.migrate;
        if(action==='main')return main();
        if(action==='exportPage')return write();
        if(action==='restorePage')return read();
        if(action.startsWith('pick-')){
          const [,id,kind]=action.split('-');
          const input=$('#'+id,panel);
          const picked=await api('pick',{kind});
          if(valid()&&input.isConnected&&picked.path){
            input.value=picked.path;
            input.dispatchEvent(new Event('input',{bubbles:true}));
          }
          return;
        }
        const payload={folder:value('folder'),password:value('password')};
        if(action==='export'){
          if(payload.password!==value('again'))throw new Error('两次密码不一致。');
          payload.selected=options.items.filter((_,i)=>$('[name=embed'+i+']',panel).checked).map(i=>i.id);
        }else{
          payload.path=value('archive');
          payload.paths=Object.fromEntries($$('#migrate-paths input',panel).map(el=>[el.id.slice(4),el.value]));
          payload.adapters=$('[name=adapters]',panel).checked;
          if(action==='restore'){
            if(!token||!$('[name=confirmed]',panel)?.checked)throw new Error('请检查备份并勾选确认。');
            Object.assign(payload,{token,confirmed:true});
          }
        }
        working=true;
        const original=b.textContent;
        b.textContent='处理中…';
        panel.setAttribute('aria-busy','true');
        $$('input',panel).forEach(el=>{el.disabled=true;});
        try{
          const info=await api('migration/'+action,payload,1800000);
          if(action==='restore'){
            await refresh(true);
            options=await api('migration/options');
          }
          if(!valid())return;
          if(action==='preview')return preview(info);
          panel.innerHTML=(action==='export'?'<h3>加密备份已保存</h3>'+
            note(info.projectCount+' 个项目 · '+info.files+' 个文件 · '+size(info.bytes))+note(info.path)+
            note('请将文件安全转移到新电脑。可在本机用「检查或恢复备份」验证密码与内容。'):
            '<h3>已恢复 '+info.count+' 个项目</h3>'+note('请检查入口与脚本，再重新配对、开启共享。')+
            (info.destination?note('项目目录　'+info.destination):'')+note('恢复前的保护备份　'+info.rollback))+
            button('main','返回备份与迁移','soft full');
        }finally{
          working=false;
          b.textContent=original;
          panel.removeAttribute('aria-busy');
          $$('input',panel).forEach(el=>{el.disabled=false;});
        }
      });
    });
    main();
  }
  return {open};
})();
