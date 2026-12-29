"use strict";
// Loaded only by the desktop manager. The ordinary editor remains available.
(() => {
  let badge=0, started=false, checking=false, lastSeen='', activeWatch=false;
  const smart=(action,data={})=>api('smart/'+action,data);
  const warnings=row=>row.warnings.length
    ? '<div class="smart-warning hint">'+row.warnings.map(esc).join('<br>')+'</div>':'';
  const pathOf=row=>row.script||row.path||row.url;
  const summary=row=>`<div class="summary">${emblem(row)}<div><b>${esc(row.name)}</b>
    <small>${esc(row.detail)}</small>${row.kind==='service'&&!row.script&&row.name===new URL(row.url).host?'':`<small>${esc(pathOf(row))}</small>`}</div></div>`;
  function submit(form,job){
    form.addEventListener('submit',event=>{
      event.preventDefault();
      event.stopPropagation();
      if(form.hasAttribute('aria-busy'))return;
      form.setAttribute('aria-busy','true');
      run(event.submitter,job).finally(()=>form.removeAttribute('aria-busy'));
    });
  }
  function click(selector,job,root=dialog){
    for(const button of $$(selector,root))button.onclick=()=>run(button,()=>job(button));
  }
  async function pick(kind,form){
    const {path}=await api('pick',{kind});
    if(path&&form.isConnected)form.elements.namedItem('value').value=path;
    return !!(path&&form.isConnected);
  }
  function mark(count){
    badge=count;
    for(const node of $$('[data-smart-count]')){
      node.textContent=badge?badge+' 个待确认':'';
      node.hidden=!badge;
    }
  }
  const templates={
    auto:['自动识别','5173 或 https://example.com'],
    port:['展示端口 · 已在电脑运行','5173','填写本机 HTTP 端口或根地址。Java、Go、Gradio 和自建后端都可直接接入。'],
    static:['静态网站或单个文件','选择已构建的文件夹或网页','可选含 index.html 的发布目录。仅打开单个文件时，不会提供旁边的资源。'],
    spa:['单页应用 · Vue / React','选择 dist、build 等发布目录','选择构建后的网页目录。刷新前端路由时回退到首页。已有清单时沿用清单设置。'],
    python:['Python · Flask / FastAPI / Streamlit','选择项目目录或 .py 入口','按框架推荐启动方式并检查依赖。只读检查，不会自动运行脚本或安装软件。'],
    node:['Node.js / Vite','选择目录、package.json 或 .js 入口','检查 Node.js 与依赖。自定义 npm 启动命令请先自行运行，再填写端口。'],
    docker:['Docker 映射端口','8080 或 8080:80','填写电脑端口或一条 TCP 映射。例如 8080:80 使用电脑端口 8080。栖台不操作容器。'],
    link:['外部网站','https://example.com','请输入手机可直接访问的完整 HTTP 或 HTTPS 网址。']
  };
  function bindPorts(form,input,mode){
    const panel=$('#smart-ports'),body=$('#smart-port-options'),heading=$('#smart-port-heading');
    const current=()=>form.isConnected&&dialog.open;
    let loaded=false;
    async function list(){
      loaded=true;
      body.replaceChildren();
      heading.textContent='正在查找本机开发端口…';
      let result;
      try{result=await smart('ports');}
      catch{
        if(current())heading.textContent='无法读取端口，可直接手填';
        return;
      }
      if(!current())return;
      const rows=result.rows;
      heading.textContent=!result.available?'无法读取端口，可直接手填':
        rows.length?'发现 '+rows.length+' 个可能的网页端口':'未发现新的常用开发端口';
      body.innerHTML=rows.map((row,i)=>`<button type="button" class="soft" data-smart-port="${i}">
          ${esc(row.label)} · ${esc(row.port)}</button>`).join('');
      click('[data-smart-port]',async b=>{
        const candidate=rows[Number(b.dataset.smartPort)];
        const response=await smart('inspect',{value:candidate.url,template:'port',detected:candidate.label});
        if(current()&&b.isConnected&&!panel.hidden)await review(response.rows[0]);
      },body);
      if(rows.length&&rows.length<=4&&!panel.hidden)panel.open=true;
    }
    click('#smart-ports-refresh',list);
    function sync(){
      panel.hidden=!!input.value.trim()||!['auto','port'].includes(mode.value);
      if(!panel.hidden&&!loaded)list();
    }
    input.addEventListener('input',sync);
    mode.addEventListener('change',sync);
    sync();
  }

  function open(value=''){
    if(!state?.local)return;
    present('添加项目',`
      <form id="smart-source">
        <label class="field">接入模板<select name="template" id="smart-template">
          ${Object.entries(templates).map(([key,t])=>'<option value="'+key+'">'+esc(t[0])+'</option>').join('')}
        </select></label>
        ${field('value','本机端口、网址或路径',value,templates.auto[1],4096,'required aria-describedby="entry-tip" autocomplete="off" spellcheck="false"')}
        <p id="entry-tip" class="hint" aria-live="polite"></p>
        <div class="file-actions">
          <button type="button" class="soft" data-smart-pick="folder">${icon('folder',17)}文件夹</button>
          <button type="button" class="soft" data-smart-pick="file">${icon('file',17)}文件</button>
          <button class="primary" type="submit">${icon('scan',17)}识别</button>
        </div>
        <div id="smart-fix" hidden>
          <p class="hint" role="status"></p>
          <div class="smart-actions">
            <button type="button" class="quiet" id="smart-change">修改输入</button>
            <button type="button" class="soft" id="smart-switch"></button>
          </div>
        </div>
      </form>
      <button type="button" class="action" id="smart-scan">${icon('discover')}<span>扫描与批量添加
        <small>查看新项目、忽略候选或开启定期检查</small></span>
        <span class="smart-badge" data-smart-count hidden></span>${icon('chev',17)}</button>
      <details id="smart-ports" hidden>
        <summary>${icon('monitor',17)}<span id="smart-port-heading" aria-live="polite"></span>${icon('down',16)}</summary>
        <div id="smart-port-options" class="smart-actions"></div>
        <p class="hint">只读本机监听信息，不访问网页。仅推荐当前账户常用的开发端口。请核对用途，其他 HTTP 端口可直接填写。</p>
        <button type="button" class="quiet full" id="smart-ports-refresh">刷新端口列表</button>
      </details>
      <details id="smart-manual"><summary>手动添加与导入 ${icon('down',16)}</summary>
      <p class="hint">选原路径可跟随文件更新。直接拖入浏览器只会准备导入单个文件的副本。</p>
      ${btn('native-drop','folder','拖入原文件或文件夹','quiet full')}
      <div class="smart-actions">
        ${btn('discover','discover','发现本机项目','quiet')}
        ${btn('manifest','code','从 qitai.json 添加','quiet')}
        ${btn('new-static','folder','本地文件或文件夹','quiet')}
        ${btn('import','file','导入单个文件','quiet')}
        ${btn('new-link','link','网站链接','quiet')}
        ${btn('new-service','monitor','本地服务','quiet')}
      </div></details>`,'','editor');
    mark(badge);
    const form=$('#smart-source');
    const input=form.elements.namedItem('value');
    const mode=form.elements.template,fix=$('#smart-fix'),alternative=$('#smart-switch');
    const sourceTip=$('#entry-tip');
    let suggestion='auto';
    function explain(){
      fix.hidden=true;
      $('#error',dialog).hidden=true;
      const selected=templates[mode.value];
      input.placeholder=selected[1];
      const supportsFiles=['auto','static','spa','python','node'].includes(mode.value);
      input.closest('label').querySelector('span').textContent={
        auto:'本机端口、网址或路径',port:'本机 HTTP 端口或根地址',docker:'电脑端口或映射',link:'网站完整地址'
      }[mode.value]||'项目路径';
      for(const picker of $$('[data-smart-pick]',form))picker.hidden=picker.disabled=!supportsFiles;
      $('[type=submit]',form).style.gridColumn=supportsFiles?'':'1 / -1';
      if(selected[2]){
        sourceTip.textContent=selected[2];
        return;
      }
      const source=input.value.trim();
      const isPort=/^[0-9]+$/.test(source);
      sourceTip.textContent=isPort
        ? (source.length<=5&&source[0]!=='0'&&+source>=1024&&+source<=65535
          ? '将连接 http://127.0.0.1:'+source+'，无需选择项目文件。'
          : '本机 HTTP 端口范围为 1024 至 65535。')
        : /^https?:\/\//i.test(source)&&!/^https?:\/\/(?:localhost|127\.0\.0\.1|\[::1\])[:/]/i.test(source)
          ? '保存网页地址。请确认手机也能直接打开此网址。'
          : '已在电脑上运行的网页，填端口即可。静态网页可选文件或发布目录。';
    }
    mode.onchange=()=>{explain();input.focus();};
    input.addEventListener('input',explain);
    $('#smart-change').onclick=()=>{input.focus();input.select();};
    alternative.onclick=()=>{mode.value=suggestion;explain();input.focus();input.select();};
    explain();
    if(!value)input.focus();
    async function inspect(){
      const attempted=input.value,chosen=mode.value;
      try{await identify(attempted,chosen);}
      catch(error){
        if(!form.isConnected||input.value!==attempted||mode.value!==chosen)return;
        const hint=error.message;
        suggestion=chosen!=='auto'?'auto':/Docker|映射|->/.test(hint+' '+attempted.trim())?'docker':
          /HTTP 端口|命令行|服务|网页界面/.test(hint)?'port':'static';
        if(chosen==='auto'&&/^[0-9]+:[0-9]+$/.test(attempted.trim()))suggestion='docker';
        const invalidPort=['auto','port','docker'].includes(chosen)&&/^[0-9]+$/.test(attempted.trim())&&hint.includes('65535');
        alternative.hidden=invalidPort;
        $('p',fix).textContent=invalidPort?'请修改端口号后再次识别。':'请修改后再次识别，也可切换模板。原输入会保留。';
        alternative.textContent='改用'+templates[suggestion][0].split(' · ')[0];
        fix.hidden=false;
        throw error;
      }
    }
    async function identify(attempted,chosen){
      const source=form.elements.namedItem('value').value.trim();
      if(!source)throw new Error('请填写来源。');
      // Expand shorthand for desktop processes still running the previous backend.
      const numeric=/^[0-9]+$/.test(source);
      if(numeric&&['auto','port','docker'].includes(chosen)&&(source.length>5||source[0]==='0'||+source<1024||+source>65535)){
        throw new Error('请填写 1024 至 65535 的本机 HTTP 端口，例如 5173。');
      }
      const {rows}=await smart('inspect',{value:numeric&&chosen==='auto'?'http://127.0.0.1:'+source:source,template:chosen});
      if(!form.isConnected||input.value!==attempted||chosen!==mode.value)return;
      if(rows.length===1)return review(rows[0]);
      present('选择项目入口',`<p class="hint">找到 ${rows.length} 种入口。接入目录会提供其中允许的文件，请核对访问范围。</p>`+
        rows.map((row,i)=>`<button type="button" class="action" data-smart-row="${i}">
          ${emblem(row)}<span>${esc(row.name)}<small>${esc(row.detail)}</small><small>${esc(pathOf(row))}</small>
          ${row.warnings.length?'<small class="bad">'+esc(row.warnings[0])+'</small>':''}</span>${icon('chev',17)}</button>`).join(''),
        'add','editor');
      click('[data-smart-row]',b=>review(rows[Number(b.dataset.smartRow)]));
    }
    submit(form,inspect);
    click('[data-smart-pick]',async b=>{
      if(await pick(b.dataset.smartPick,form)){
        input.dispatchEvent(new Event('input'));
        form.requestSubmit();
      }
    });
    click('#smart-scan',scan);
    bindPorts(form,input,mode);
    if(value)form.requestSubmit();
  }

  function environment(info){
    if(!info)return '';
    const missing=info.missing.slice(0,4).map(esc).join('、');
    return '<div class="smart-warning hint" id="smart-env" role="status"><b>'+esc(info.runtime)+' · 环境预检</b>'+
      '<br>'+esc(info.message)+(missing?'<br>缺少依赖　'+missing+(info.missing.length>4?' …':''):'')+
      (info.tool?'<br>运行环境　'+esc(info.tool):'')+'<br>仅核对本机文件和依赖声明，未运行项目。</div>';
  }

  async function review(row,back='add'){
    if(row.existing){
      const it=byId(row.existing.id);
      present('已在项目库中',`${summary(row)}
        <p class="hint">此入口已保存为「${esc(row.existing.name)}」，不会重复添加或改变原有设置。</p>
        ${it?actionRow('more','more','查看现有项目','',`data-id="${esc(it.id)}"`):''}`,back,'editor');
      return;
    }
    const service=row.kind==='service';
    if(service&&row.script){
      // A passive scan never examines installed environments. Recheck the selected entry only.
      if(!row.environment&&row.key){
        const original=$('#smart-results');
        const result=await smart('inspect',{value:row.nodeRoot||row.script});
        if(!original?.isConnected||!dialog.open)return;
        const current=result.rows.find(r=>r.script===row.script&&r.runtime===row.runtime);
        if(!current)throw new Error('入口已改变，请重新识别项目。');
        if(current.existing)return review(current,back);
        row={...row,environment:current.environment};
      }
      edit(row,back);
      const form=$('#editor');
      form.insertAdjacentHTML('afterbegin',summary(row)+environment(row.environment)+warnings(row));
      const panel=$('#smart-env',form);
      if(panel){
        const stale=()=>{panel.textContent='启动方式或脚本已更改。请重新识别，或添加后在「运行与诊断」复查。';};
        for(const key of ['runtime','script'])form.elements[key].addEventListener('input',stale);
      }
      return;
    }
    const scope=service?'只连接正在运行的网页。栖台不读取项目目录，也不管理服务启停。电脑和服务需保持在线。'
      :row.kind==='link'?'直接打开原网址。栖台不转发网站，也不提供离线下载。'
      :row.scope==='folder'?'提供发布目录内允许访问的文件。请检查范围，外部资源和接口需联网。'
      :'只提供所选文件，关联的原文件保留在电脑上。';
    const mobile=service?'配对手机可访问整个端口的接口，包括写入操作。请使用专用展示服务。'
      :row.kind==='link'?'手机须能独立访问此网址。':'已保存的离线副本无法收回。';
    present(service?'接入展示端口':'确认添加',`<form id="smart-review">
      ${summary(row)}
      <p class="hint">${scope}</p>
      ${service&&row.canCheckPort?`<div class="port-check">
        <button type="button" class="soft" id="check-port">检查端口</button>
        <span id="port-state" class="hint" role="status">仅检查能否连接，不发送网页请求。</span>
      </div>`:''}
      ${warnings(row)}
      ${(row.moved||[]).map(it=>actionRow('repair','folder','可能是已移动的「'+it.name+'」','点此修复旧项目，保留原地址和设置',`data-id="${esc(it.id)}"`)).join('')}
      <div class="field-pair">
        ${field('group','分类',row.group,'未分类',20,'list="smart-groups"')}
        ${field('name','项目名称',row.name)}
      </div>
      <p class="hint">添加后可从项目的更多操作中设置图标与封面。</p>
      <datalist id="smart-groups">${groups().map(g=>'<option value="'+esc(g)+'"></option>').join('')}</datalist>
      ${check('shared','允许已配对的手机访问',false,mobile)}
      <div class="footer"><button type="button" class="soft" id="smart-edit">高级设置</button>
      <button type="submit" class="primary">确认添加</button></div>
      </form>`,back,'editor');
    const form=$('#smart-review');
    if(service&&row.canCheckPort)click('#check-port',async()=>{
      const status=$('#port-state');
      status.textContent='正在连接本机端口…';
      try{
        const {listening}=await smart('check-port',{url:row.url});
        status.textContent=listening?'端口有响应。添加后请打开网页核对内容。'
          :'端口无响应。请先启动网页服务，容器项目请核对电脑映射端口。若仅监听 IPv6，请使用 [::1]:端口。可先保存，启动后再打开。';
      }catch(error){status.textContent=error.message;}
    });
    const values=()=>({...row,...Object.fromEntries(new FormData(form)),shared:form.elements.shared.checked});
    click('#smart-edit',()=>edit(values(),back));
    submit(form,async()=>{
      const saved=await api('save',values());
      dialog.close();page='home';filter='';
      await refresh(true);
      mark(0);
      notice('已添加「'+saved.item.name+'」'+(saved.item.shared?'，已允许配对手机访问。':'，仅电脑可见。'));
    });
  }

  async function scan(){
    if(!state?.local)return;
    present('扫描与批量添加','<p id="smart-wait" class="hint">正在只读检查已授权目录…</p>','add','editor');
    const wait=$('#smart-wait');
    const result=await smart('scan');
    if(!wait.isConnected)return;
    const {rows,ignored}=result;
    activeWatch=result.watch;
    mark(rows.length);
    const configured=roots().length>0;
    present('扫描与批量添加',`${configured?rootAction('smart-scan'):''}
      ${configured||activeWatch?check('watch','定期检查已授权目录',activeWatch,'电脑管理页打开且可见时，每两分钟检查新项目。只提醒，不会自动运行。'):''}
      ${ignored?'<button type="button" class="quiet" id="smart-reset">恢复全部已忽略项（'+ignored+'）</button>':''}
      <p class="hint" role="status">${rows.length?'发现 '+rows.length+' 个入口。点击名称可单独预览。批量添加仅电脑可见，服务和有资源提醒的项目请逐项确认。':
        configured?'没有新的项目入口。':'选择存放多个项目的文件夹。栖台会记住该目录，只读查找网页和服务入口，确认后才添加项目。'}</p>
      <div class="file-actions smart-scan-controls">
        ${configured?'<button type="button" class="soft" id="smart-rescan">重新扫描</button>':
          '<button type="button" class="primary full" id="smart-pick-root">添加目录并扫描</button>'}
        ${rows.some(r=>r.bulk)?'<button type="button" class="soft" id="smart-all">选择可批量项</button>':''}
      </div>
      ${configured?'':actionRow('roots','folder','手动填写目录路径','','data-back="smart-scan"')}
      <div id="smart-results">
      ${rows.map((row,i)=>`<div class="smart-item">
        ${row.bulk?`<input type="checkbox" name="chosen" aria-label="选择 ${esc(row.name)}" value="${row.key}">`:''}
        <button type="button" class="action" data-smart-row="${i}">${emblem(row)}<span>${esc(row.name)}
        <small>${esc(row.detail)} · ${esc(row.group)}</small><small>${esc(pathOf(row))}</small>
        ${row.moved?'<small class="bad">可能是已移动的项目</small>':row.bulk?'':'<small class="bad">需单独确认</small>'}</span></button>
        <button type="button" class="quiet" data-smart-ignore="${row.key}" aria-label="忽略 ${esc(row.name)}">忽略</button>
      </div>`).join('')}</div>
      ${rows.some(r=>r.bulk)?'<div class="footer"><button class="primary full" id="smart-batch" type="button" disabled>添加所选项目</button></div>':''}`,
      'add','editor');
    const monitor=$('input[name=watch]',dialog);
    if(monitor)monitor.onchange=async e=>{
      const box=e.target;
      box.disabled=true;
      try{activeWatch=(await smart('watch',{enabled:box.checked})).watch;}
      catch(error){box.checked=activeWatch;fail(error);}
      finally{box.disabled=false;}
    };
    click('#smart-pick-root',async b=>{
      const {path}=await api('pick',{kind:'root'});
      if(!path||!b.isConnected||!dialog.open)return;
      await smart('add-root',{path});
      await refresh();
      if(b.isConnected&&dialog.open)await scan();
    });
    click('#smart-rescan',scan);
    click('[data-smart-row]',b=>review(rows[Number(b.dataset.smartRow)],'smart-scan'));
    click('#smart-reset',async()=>{await smart('reset');await scan();});
    click('[data-smart-ignore]',async b=>{
      await smart('ignore',{keys:[b.dataset.smartIgnore]});
      if(b.isConnected){
        await scan();
        if($('#smart-reset'))notice('已忽略此入口，可在上方恢复。原文件未更改。');
      }
    });
    const boxes=$$('input[name=chosen]',dialog);
    if(!boxes.length)return;
    const selected=()=>boxes.filter(b=>b.checked).map(b=>b.value);
    const batch=$('#smart-batch'),all=$('#smart-all');
    function count(){
      const n=selected().length;
      batch.textContent=n?'添加所选 '+n+' 项':'添加所选项目';
      batch.disabled=!n;
      all.textContent=n?'清除选择':'选择可批量项';
    }
    boxes.forEach(box=>box.onchange=()=>{
      if(selected().length>48){box.checked=false;notice('一次最多添加 48 个项目。');}
      count();
    });
    all.onclick=()=>{
      const select=!selected().length;
      boxes.forEach((b,i)=>b.checked=select&&i<48);
      count();
    };
    click('#smart-batch',async()=>{
      const {count}=await smart('batch',{keys:selected()});
      dialog.close();page='home';filter='';
      await refresh(true);
      mark(Math.max(0,rows.length-count));
      notice('已添加 '+count+' 个项目，仅电脑可见。');
    });
  }

  async function repair(id){
    if(!state?.local)return;
    const it=byId(id);
    if(!it)throw new Error('请刷新项目库后再试。');
    if(!it.missing||it.kind!=='static'||it.imported||it.config.restricted)return edit(it);
    const folder=it.scope==='folder';
    present('找回项目入口',`<form id="smart-repair">
      <div class="summary">${emblem(it)}<div><b>${esc(it.name)}</b><small>原位置 · ${esc(it.source)}</small></div></div>
      <div id="smart-matches" class="hint">正在已授权的目录中查找相似入口…</div>
      ${field('value',folder?'新的发布文件夹':'新的文件位置','','粘贴新位置，或选择下面的按钮',4096,'required')}
      <button type="button" class="soft full" id="smart-browse">选择${folder?'文件夹':'文件'}</button>
      <p class="hint">保留原名称、分类和端口 ${it.projectPort}，撤销旧访客链接。新页面能使用原地址下的浏览器数据。</p>
      ${it.shared?`<label class="check"><input type="checkbox" name="resumeSharing" required>
        <span>确认已核对新位置，允许所有已配对手机访问${folder?'该目录内允许的文件':'此文件'}并同步离线副本</span></label>`:
        '<p class="hint">修复后仍仅电脑可见。</p>'}
      <label class="check"><input type="checkbox" name="confirm" required><span>确认是同一个可信项目，允许沿用原访问地址</span></label>
      <div class="footer"><button type="submit" class="primary">确认修复</button></div></form>`,'','editor');
    const form=$('#smart-repair'),input=form.elements.namedItem('value');
    const reset=()=>{
      form.elements.confirm.checked=false;
      if(form.elements.resumeSharing)form.elements.resumeSharing.checked=false;
    };
    input.oninput=reset;
    click('#smart-browse',async()=>{
      if(await pick(folder?'folder':'file',form))reset();
    });
    submit(form,async()=>{
      const updated=await smart('repair',{id,original:it.config.path,value:input.value.trim(),confirm:form.elements.confirm.checked,
        resumeSharing:form.elements.resumeSharing?.checked===true});
      dialog.close();
      await refresh(true);
      mark(0);
      notice('已修复「'+updated.name+'」');
    });
    const {rows}=await smart('matches',{id});
    if(!form.isConnected)return;
    $('#smart-matches').innerHTML=rows.length?'可能的新位置，请核对后选择。'+rows.map((r,i)=>
      `<button type="button" class="action" data-match="${i}"><span>${esc(r.name)}<small>${esc(r.path)}</small></span></button>`).join(''):
      '未找到相似入口，可手动选择新位置。';
    click('[data-match]',b=>{input.value=rows[Number(b.dataset.match)].path;reset();});
  }

  async function checkRoots(){
    if(checking||!state?.local||document.hidden||!roots().length)return;
    checking=true;
    try{
      const {watch}=await smart('status');
      activeWatch=watch;
      if(!watch)return;
      const {rows}=await smart('scan');
      mark(rows.length);
      const keys=rows.map(row=>row.key).join('/');
      if(keys&&keys!==lastSeen&&!dialog.open){
        notice('发现 '+rows.length+' 个新入口，点「添加项目」查看。');
        lastSeen=keys;
      }else if(!keys)lastSeen='';
    }catch{
      // Background scans stay quiet. A manual scan displays errors inline.
    }finally{checking=false;}
  }
  function watch(){
    mark(badge);
    if(started||!state?.local)return;
    started=true;
    setTimeout(checkRoots,1500);
    setInterval(checkRoots,120000);
  }
  window.QitaiSmart={open,scan,repair,watch};
})();
