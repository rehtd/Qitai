"use strict";

// Loaded by the local desktop only. Mobile UI bundles do not contain this script.
window.QitaiQuality=(()=>{
  const suites={full:'完整回归 · 浏览器和安卓录屏',quick:'基础检查 · 不录屏',
    browser:'浏览器回归 · 浏览器录屏',android:'安卓回归 · 模拟器录屏',
    'compat-local':'真实项目 · 6 项本地测试',compat:'真实项目 · 7 项含 Docker'};
  const status={passed:'通过',failed:'未通过',running:'运行中',cancelled:'已取消',interrupted:'已中断'};

  function verdict(data){
    if(data.running)return '测试正在运行';
    if(data.eligible)return '当前源码已通过完整回归';
    const last=data.history.find(row=>row.matched);
    if(last?.status==='failed')return '当前源码未通过测试';
    return '当前源码尚未通过完整回归';
  }

  async function badge(node){
    if(!node)return;
    const submit=$('#publish [type=submit]');
    if(submit)submit.disabled=true;
    try{
      const data=await api('quality/status');
      if(!node.isConnected)return;
      node.dataset.tested=data.eligible?data.fingerprint:'';
      node.innerHTML=actionRow('quality',data.eligible?'check':'code',verdict(data),
        data.eligible?'查看录屏与报告':'打开测试中心核对改动和测试结果');
    }catch{
      if(node.isConnected)node.textContent='暂时无法核对测试报告。';
    }finally{if(submit)submit.disabled=false;}
  }

  function marker(){
    const tested=$('#release-check')?.dataset.tested;
    return tested?{tested}:{};
  }

  function historyRow(row){
    const when=row.started.replace('T',' ').slice(0,16);
    const result=esc(status[row.status]||row.status);
    const description=[when,row.passed+'/'+row.total+' 项',row.stage,
      row.videos?row.videos+' 段录屏':'',row.matched?'当前源码':''].filter(Boolean).join(' · ');
    return '<button type="button" class="action" data-qa-report="'+esc(row.id)+'">'+
      icon(row.status==='passed'?'check':row.status==='running'?'sync':'code')+
      '<span>'+esc(row.label)+' · '+result+'<small>'+esc(description)+'</small></span>'+icon('chev',17)+'</button>';
  }

  async function open(){
    present('测试与发布', '<div id="qa-panel">'+
      '<div class="release-state" aria-live="polite"><b id="qa-state">正在核对源码…</b>'+
      '<p class="hint" id="qa-changes"></p><div id="qa-live"></div></div>'+
      '<p class="hint" id="qa-message" hidden></p>'+
      '<label class="field">测试范围<select id="qa-suite" disabled>'+
      Object.entries(suites).map(([key,label])=>'<option value="'+key+'">'+label+'</option>').join('')+
      '</select></label><button type="button" id="qa-run" class="primary full" disabled>开始测试</button>'+
      '<p id="qa-compat" class="hint" hidden>在独立空库中运行第三方代码，生成操作记录和截图。首次请在仓库执行 '+
      '<code>python -B -m qa.compat --prepare<span id="qa-no-docker"> --local</span></code>。容器需要本机 Docker 或已准备的离线虚拟机。结果单独记录。</p>'+
      '<p class="hint">会在本机执行当前栖台源码和测试脚本。只在可信仓库中运行。测试不会自动发布到手机。</p>'+
      '<button type="button" id="qa-watch" class="action" disabled>'+icon('sync')+
      '<span>源码改变后自动测试<small>代码稳定约半分钟后按改动选择范围。仅在栖台运行时生效。</small></span>'+
      '<span class="switch" role="switch" aria-label="自动回归" aria-checked="false"></span></button>'+
      actionRow('releases','phone','安卓界面发布与回退','安卓原生代码变动需另行构建和覆盖安装 APK')+
      '<p class="hint">修改普通项目网页后，手机的离线副本会自动检查更新，无需发布栖台。</p>'+
      '<h3>测试记录</h3><p class="hint">点击在这台电脑的浏览器查看报告和录屏。</p><div id="qa-history"></div></div>', 'settings');
    const panel=$('#qa-panel'), suite=$('#qa-suite'), start=$('#qa-run'), watch=$('#qa-watch');
    suite.onchange=()=>{
      $('#qa-compat').hidden=!suite.value.startsWith('compat');
      $('#qa-no-docker').hidden=suite.value!=='compat-local';
    };
    let timer, first=true, sequence=0, locked=false;
    function fill(data){
      if(!panel.isConnected)return;
      const current=data.history.find(row=>row.status==='running');
      const message=data.nested?'这是隔离测试实例，已禁用重复启动。':data.failure;
      $('#qa-message').hidden=!message;
      $('#qa-message').textContent=message;
      $('#qa-state').textContent=verdict(data);
      const changes=data.changed.length?'检测到改动 · '+data.changed.join('、'):
        data.baseline?'与最近核对的源码一致':'没有可比较的记录，建议先跑完整回归';
      $('#qa-changes').textContent=changes+' · '+data.fingerprint.slice(0,10);
      $('#qa-live').innerHTML=current?'<p>'+esc(current.stage||'启动中')+' · '+current.passed+'/'+current.total+
        '</p><progress aria-label="测试进度" max="'+current.total+'" value="'+current.passed+'"></progress>':'';
      if(first){suite.value=data.suggested;first=false;}
      start.textContent=data.running?'测试运行中…':'开始测试';
      start.disabled=suite.disabled=data.running||data.nested;
      watch.disabled=data.nested;
      $('.switch',watch).setAttribute('aria-checked',String(data.watch));
      const rows=data.history.map(historyRow).join('')||'<p class="hint">还没有测试报告。</p>';
      const history=$('#qa-history');
      if(history.innerHTML!==rows)history.innerHTML=rows;
      clearTimeout(timer);
      timer=setTimeout(()=>{if(panel.isConnected&&!locked)update().catch(fail);},data.running?2200:12000);
    }
    async function update(action='status',body={}){
      const id=++sequence;
      const data=await api('quality/'+action,body);
      if(id===sequence)fill(data);
    }
    async function change(action,body){
      if(locked)return;
      start.disabled=watch.disabled=locked=true;
      try{await update(action,body);}
      catch(e){
        if(panel.isConnected){
          fail(e);
          try{await update();}catch{start.disabled=watch.disabled=false;}
        }
      }finally{locked=false;}
    }
    start.onclick=()=>change('run',{suite:suite.value});
    watch.onclick=()=>{
      const enabled=$('.switch',watch).getAttribute('aria-checked')!=='true';
      if(enabled&&!window.confirm('允许自动执行这份栖台仓库中的测试代码？修改源码可能启动浏览器或临时安卓模拟器。请只在可信仓库开启。'))return;
      change('watch',{enabled,confirmed:enabled});
    };
    panel.addEventListener('click',event=>{
      const button=event.target.closest('[data-qa-report]');
      if(button)run(button,()=>api('quality/open',{id:button.dataset.qaReport}));
    });
    await update();
  }

  return {open,badge,marker};
})();
