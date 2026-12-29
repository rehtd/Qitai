;(() => {
  'use strict';
  const native=android?.inbox===true;
  const valid=id=>/^[a-f0-9]{32}$/.test(id);
  const url=op=>'qitai://inbox?op='+op;
  const unavailable=()=>new Error('这项操作需要连接电脑。');
  async function cache(){
    if(!native||state?.disconnected==='pair')return null;
    const res=await fetch('/__inbox/cache',{cache:'no-store',redirect:'error'});
    if(!res.ok)return null;
    const value=await res.json();
    return Array.isArray(value.items)?value:null;
  }
  function localList(box,data){
    const all=box.items, query=(data.query||'').trim().toLowerCase();
    const rows=all.filter(m=>(!data.source||m.source===data.source)&&
      (!query||[m.sourceName,m.title,m.summary,JSON.stringify(m.content)].join(' ').toLowerCase().includes(query))&&
      (data.filter==='archived'?m.archived:data.filter==='saved'?m.saved:!m.archived&&(data.filter!=='unread'||!m.read)));
    rows.sort((a,b)=>b.created-a.created);
    const offset=data.offset||0, items=rows.slice(offset,offset+(data.limit||50));
    const sources=[...new Map(all.map(m=>[m.source,{id:m.source,name:m.sourceName,subscribed:m.subscribed!==false}])).values()];
    return {...box,items,sources,total:rows.length,nextOffset:offset+items.length};
  }
  const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  async function mark(item,data){
    for(const field of ['read','saved','archived','done','snoozeUntil']){
      if(data[field]===undefined||data[field]===item[field])continue;
      const value=field==='snoozeUntil'?Number(data[field]):(data[field]?1:0);
      if(!valid(item.id)||!Number.isSafeInteger(value))throw unavailable();
      location.href=url('mark')+'&id='+item.id+'&field='+field+'&value='+value;
      for(let n=0;n<20;n++){
        await wait(45);
        const snapshot=await cache();
        const changed=snapshot?.items.find(m=>m.id===item.id);
        if(changed?.[field]===data[field]){item=changed;break;}
        if(n===19)throw new Error('未能保存离线状态，请重试。');
      }
    }
    return {item};
  }
  async function localApi(box,action,data){
    if(!box)throw unavailable();
    const item=box.items.find(m=>m.id===data.id);
    if(action==='inbox/list')return localList(box,data);
    if(action==='inbox/settings'&&!Object.keys(data).length)return localList(box,{});
    if(action==='inbox/get'&&item)return {item};
    if(action==='inbox/update'&&item)return mark(item,data);
    if(action==='inbox/read-all'){
      const rows=box.items.filter(m=>!m.archived&&!m.read&&(!data.source||data.source===m.source));
      for(const row of rows)await mark(row,{read:true});
      return {count:rows.length};
    }
    throw unavailable();
  }
  window.qitaiInboxApi=async(action,data={})=>{
    if(!native)return api(action,data);
    if(state?.disconnected==='pair')throw new Error('PAIR');
    const box=await cache().catch(()=>null);
    const merged=box?.cloud||box?.pending;
    if(state?.disconnected||(merged&&['inbox/list','inbox/read-all'].includes(action))||
       (merged&&box.items.some(m=>m.id===data.id)&&['inbox/get','inbox/update'].includes(action))){
      return localApi(box,action,data);
    }
    try{
      const result=await api(action,data,8000);
      if(!['inbox/list','inbox/get','inbox/settings'].includes(action)||Object.keys(data).includes('quiet')){
        location.href=url('sync');
      }
      return result;
    }catch(e){
      if(!e.offline&&e.name!=='AbortError')throw e;
      return localApi(box,action,data);
    }
  };
  window.qitaiInboxFile=async(id,a)=>{
    if(!valid(id)||!/^[0-9a-f]{64}$/.test(a.sha256))throw new Error('附件标识无效。');
    let res;
    if(native&&state.disconnected!=='pair'){
      res=await fetch('/__inbox/file/'+a.sha256,{redirect:'error'}).catch(()=>null);
    }
    if(!res?.ok&&!state.disconnected){
      res=await fetch('/api/inbox/file',{method:'POST',redirect:'error',headers:{
        'Content-Type':'application/json','X-Qitai':'1','X-Device':guestKey},body:JSON.stringify({id,sha256:a.sha256})});
    }
    if(!res?.ok)throw new Error('附件尚未缓存，请联网后刷新。');
    const blob=await res.blob();
    if(!blob.size||blob.size!==a.size)throw new Error('附件不完整，请重新同步。');
    return URL.createObjectURL(blob);
  };
  window.qitaiReadURL=(link,type,sha)=>{
    const target=new URL(link);
    const localPDF=type==='pdf'&&target.protocol==='blob:'&&/^[a-f0-9]{64}$/.test(sha);
    if(!localPDF&&(!['https:','http:'].includes(target.protocol)||target.username||target.password))throw new Error('请检查链接。');
    if(native&&(localPDF||target.protocol==='https:')){
      location.href='qitai://reader?type='+(type==='pdf'?'pdf':'web')+'&'+(localPDF?'sha256='+sha:'url='+encodeURIComponent(target.href));
    }else if(android){
      if(localPDF)return notice('请升级安卓客户端以查看 PDF。');
      location.href='qitai://browser?url='+encodeURIComponent(target.href);
    }else window.open(target.href,'_blank','noopener,noreferrer');
  };
  window.qitaiUnread=n=>{
    window.inboxCount=n;
    for(const b of document.querySelectorAll('[data-do="inbox"] small')){
      b.hidden=!n;b.textContent=n>99?'99+':n;
    }
  };
  let checked=0;
  window.qitaiCheckInbox=async(force=false)=>{
    if(!(state?.inbox||native)||document.hidden||(!force&&Date.now()-checked<30000))return;
    checked=Date.now();
    if(page==='inbox'&&!dialog.open)return window.QitaiInbox?.refresh();
    try{window.qitaiUnread((await window.qitaiInboxApi('inbox/list',{limit:1})).unread||0);}catch{}
  };
  window.qitaiInboxChanged=()=>window.qitaiCheckInbox(true);
  window.qitaiOpenMessage=async id=>{
    if(!valid(id)||!$('#content')||!window.QitaiInbox)return;
    navigate('inbox');
    try{await window.QitaiInbox.open(id);}catch(e){fail(e);}
  };
})();
