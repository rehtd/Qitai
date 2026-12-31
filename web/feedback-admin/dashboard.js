'use strict';
const el = id => document.getElementById(id);
const names = {
 new:'待处理',doing:'处理中',fixed:'已修复',closed:'已关闭',problem:'使用问题',connection:'连接问题',
 install:'安装',rating:'评分',experience:'顺利用上了',suggestion:'建议',ok:'顺利用上了',help:'需要帮助',
 failed:'没能完成',unknown:'未填写',windows:'Windows',android:'安卓',browser:'浏览器',other:'其他',
 launch:'启动',add:'添加项目',pair:'配对成功',open:'打开项目',offline:'离线',share:'分享',
 update:'更新',return:'再次使用',pair_fail:'配对失败',on:'已开启',off:'未开启',source:'源码',bundle:'安装包',web:'网页',mobile:'手机'
};
const label = key => Object.hasOwn(names,key) ? names[key] : String(key ?? '—');
const stageLabel = key => key === 'pair' ? '查找电脑或配对' : key === 'launch' ? '下载、安装或启动' : label(key);
const limit=15;
let offset=0, revision=0, busy=false, dirty=false;
function node(tag,text,cls) {
 const n=document.createElement(tag);
 if(text!=null)n.textContent=String(text);
 if(cls)n.className=cls;
 return n;
}
function issue(error) {
 el('error').hidden=!error;
 el('error').textContent=error?.message||'';
}
async function api(op,body={}) {
 const r=await fetch('/api/feedback/'+op,{method:'POST',cache:'no-store',
   headers:{'Content-Type':'application/json','X-Qitai':'1'},body:JSON.stringify(body)});
 let a;
 try {a=await r.json();}catch{throw Error('暂时无法连接管理服务，请稍后重试。');}
 if(!r.ok||!a.ok)throw Error(a.error||'无法处理本次请求，请刷新后重试。');
 return a;
}
const ratio = (n,base)=>base ? Math.round(1000*n/base)/10+'% · '+n+' / '+base : '观察期内暂无样本';
function sheet(name,data,description='',format=label){
 const box=node('article',null,'sheet');
 box.append(node('h2',name));
 if(description)box.append(node('p',description));
 const max=Math.max(1,...Object.values(data));
 for(const [k,v] of Object.entries(data)){
   const row=node('div',null,'legend');
   row.append(node('span',format(k)),node('b',v));
   const m=node('meter');m.max=max;m.value=v;m.setAttribute('aria-label',format(k));
   box.append(row,m);
 }
 if(!Object.keys(data).length)box.append(node('p','暂无数据'));
 return box;
}
function metric(title,count) {
 const box=node('article');box.append(node('p',title),node('b',count??'—'));return box;
}
function statistics(s){
 const f=s.feedback,a=s.events,r=s.retention;
 el('metrics').replaceChildren(metric('近 30 天待处理',f.byStatus.new||0),metric('收到反馈',f.total),
 metric('自愿参与的客户端',a.clients),metric('体验评分 · '+f.rated+' 票',f.rated?Number(f.averageRating).toFixed(1)+' / 5':'暂无'));
 const table=node('table'),header=table.createTHead().insertRow(),body=table.createTBody();
 for(const h of ['日期 · 北京时间','期内首次记录','活跃客户端','收到反馈'])header.append(node('th',h));
 for(const d of s.trend.slice().reverse()){
  const tr=body.insertRow();for(const v of [d.day,d.newClients,d.clients,d.feedback])tr.insertCell().textContent=v;
 }
 el('trend').replaceChildren(table);
 const retention=node('article',null,'sheet');
 retention.append(node('h2','回访率'),node('p','从首次记录启动起算。仅纳入观察日已经结束的样本。'));
 for(const [key,title]of [['d1','次日'],['d7','第七日']]){
   const line=node('div',null,'legend');line.append(node('span',title),node('b',ratio(r[key].returned,r[key].base)));retention.append(line);
 }
 const windows=a.milestones.windows, android=a.milestones.android;
 el('distributions').replaceChildren(
  sheet('电脑端操作',windows,'同一匿名标识在同一步骤只计一次。'),
  sheet('安卓端操作',android,'两端独立计数，不匹配个人或关联配对身份。'),
  sheet('按顺序完成的步骤',Object.fromEntries(s.funnel.map(x=>[x.stage,x.clients])),
     '仅限一个客户端依次完成的步骤。手机跳过添加项目的情形不会计入后续步骤。'),
  retention,sheet('使用结果',f.byResult,'按主动提交的反馈统计，无法据此判断全部下载者的使用情况。'),
  sheet('反馈类型',f.byCategory),sheet('反馈环节',f.byStage,'',stageLabel),sheet('来自哪些平台',f.byPlatform),
  sheet('参与统计的版本',a.byVersion,'跨版本升级会在不同版本分别计入。'),
  sheet('系统主版本',a.byOS,'由客户端自愿提供。'));
 el('common').replaceChildren(...f.common.map(row=>{
   const n=node('div',null,'legend');n.append(node('span',label(row.category)+' · '+(row.text||'未填文字')),node('b',row.count+' 条'));return n;
 }));
 if(!f.common.length)el('common').append(node('p','暂无重复问题'));
}
function item(row){
 const card=node('details'), head=node('summary'), body=node('div',null,'body');
 const badge=node('span',label(row.status),'badge '+row.status);
 const text=node('div',null,'preview');
 text.append(node('b',label(row.category)),document.createTextNode(row.text||'仅评分'));
 head.append(badge,text,node('small',label(row.platform)+' · '+new Date(row.created*1000).toLocaleString('zh-CN',{hour12:false})));
 const data=[stageLabel(row.stage),label(row.result),row.version?'栖台 '+row.version:'',row.os?'系统 '+row.os:'',
  row.rating?row.rating+' 星':'',row.similar?'相似 '+row.similar+' 条':'', '编号 '+row.id].filter(Boolean);
 body.append(node('p',data.join(' · '),'meta'),node('pre',row.text||'未填写正文'));
 if(row.diagnostic && row.diagnostic.edition){
  const d=row.diagnostic;
  body.append(node('p',[label(d.edition),'访问'+label(d.access),d.paired?'已配对':'尚未配对',d.hasProjects?'已添加项目':'空项目库'].join(' · '),'meta'));
 }
 const status=node('select');status.setAttribute('aria-label','处理状态');
 for(const state of ['new','doing','fixed','closed']){
  const option=node('option',label(state));option.value=state;status.append(option);
 }
 status.value=row.status;
 const reply=node('textarea');reply.value=row.reply||'';reply.rows=3;reply.maxLength=500;
 reply.placeholder='用户凭回执可查看回复，请勿填写个人信息、账号或链接。';
 const prompt=node('label','给用户的回复');prompt.append(reply);
 const submit=node('button','保存处理结果','primary'),info=node('small');info.setAttribute('role','status');
 const actions=node('div',null,'actions');actions.append(status,info,submit);
 body.append(prompt,actions);
 const modified=()=>{card.dataset.dirty='yes';dirty=true;info.textContent='未保存';};
 status.onchange=modified;reply.oninput=modified;
 submit.onclick=async()=>{
   if(busy)return;
   busy=true;submit.disabled=status.disabled=reply.disabled=true;info.textContent='正在保存…';
   try{
    await api('update',{id:row.id,status:status.value,reply:reply.value.trim()});
    badge.className='badge '+status.value;badge.textContent=label(status.value);
    delete card.dataset.dirty;dirty=!!document.querySelector('details[data-dirty]');
    info.textContent='已保存';info.className='saved';
    try{statistics(await api('stats'));}catch(e){issue(e);}
   }catch(e){info.textContent=e.message;info.className='problem';}
   finally{busy=false;submit.disabled=status.disabled=reply.disabled=false;}
 };
 card.append(head,body);return card;
}
let previous='';
async function refresh(nextOffset=offset){
 if(busy||dirty&&!confirm('还有未保存的回复，确定放弃这些更改并刷新吗？')){
  el('select').value=previous;return;
 }
 const status=el('select').value;
 const seq=++revision;
 busy=true;issue(null);
 for(const id of ['select','prev','next','refresh'])el(id).disabled=true;
 try{
  const [s,res]=await Promise.all([api('stats'),api('list',{...(status?{status}:{}),offset:nextOffset,limit})]);
  if(seq!==revision)return;
  statistics(s);previous=status;offset=nextOffset;
  el('count').textContent=res.total+' 条';
  el('rows').replaceChildren(...res.items.map(item));dirty=false;
  if(!res.items.length)el('rows').append(node('div',status?'当前筛选没有反馈。':'暂时没有反馈。收到新反馈后会在这里显示。','empty'));
  el('page').textContent=(Math.floor(offset/limit)+1)+' / '+Math.max(1,Math.ceil(res.total/limit));
  el('prev').disabled=!offset;el('next').disabled=offset+limit>=res.total;
  el('time').textContent='更新于 '+new Date().toLocaleString('zh-CN',{hour12:false})+' · 统计范围为近 30 天';
 }catch(e){el('select').value=previous;issue(e);el('time').textContent='未能刷新，当前显示的可能是上次结果。';}
 finally{busy=false;el('select').disabled=el('refresh').disabled=false;}
}
for(const btn of document.querySelectorAll('[data-tab]')){
 btn.onclick=()=>{
  for(const it of document.querySelectorAll('[data-tab]')){
   it.setAttribute('aria-pressed',String(it===btn));el(it.dataset.tab).hidden=it!==btn;
  }
 };
}
el('refresh').onclick=()=>refresh();
el('select').onchange=()=>refresh(0);
el('prev').onclick=()=>refresh(Math.max(0,offset-limit));
el('next').onclick=()=>refresh(offset+limit);
window.onbeforeunload=e=>{if(dirty){e.preventDefault();e.returnValue='';}};
refresh();
