"use strict";

// Only the desktop manager loads this file. Every mutation is local-only on the server too.
window.QitaiOps=(()=>{
  const button=(key,label,style='soft') =>
    '<button type="button" class="'+style+'" data-ops="'+key+'">'+label+'</button>';
  const list=items=>items.map(esc).join('、');

  function details(s,reason){
    const app=byId(s.id);
    const retry=button('inspect','重新检查'),edit=button('edit','编辑项目');
    const launch='<button type="button" class="primary full" data-do="open" data-id="'+esc(s.id)+'">'+(reason?'重新打开':'打开项目')+'</button>';
    const intro='<div class="summary">'+emblem(app)+'<div>'+esc(s.name)+
      '<small>'+esc(s.runtime)+' · '+esc(s.url)+'</small></div></div>'+
      (reason?'<p class="hint bad" id="ops-failed">上次打开失败　'+esc(reason)+'</p>':'')+
      '<p class="explain '+(s.level==='warn'?'bad':'')+'" role="status">'+esc(s.message)+'</p>'+
      (s.nextStep?'<p class="smart-warning hint" id="ops-next">'+esc(s.nextStep)+'</p>':'');
    if(!s.managed)return intro+'<p class="hint">栖台不会启动或停止外部服务。请核对该地址对应的程序。</p>'+
      (s.listening?launch:'')+'<div class="footer">'+retry+edit+'</div>';
    const policy='<details id="ops-policy"><summary>自动管理 · '+
      (s.policy.idle?s.policy.idle+' 分钟闲置后停止':'不自动停止')+(s.policy.restart?' · 异常重启':'')+'</summary>'+
      '<label class="field">闲置停止<select id="ops-idle">'+
      [0,5,15,30,60,120].map(t=>'<option value="'+t+'" '+(s.policy.idle===t?'selected':'')+'>'+
        (t?t+' 分钟':'关闭')+'</option>').join('')+'</select></label>'+
      '<p class="hint">按栖台打开记录和代理请求计时。有活动连接时会延后停止。电脑直连的短请求可能无法统计，长时间计算的项目请关闭此功能。</p>'+
      check('restart','异常退出后自动重启',s.policy.restart,'仅作用于由栖台启动的进程。十分钟内最多尝试两次，手动停止后保持关闭。')+
      button('save','保存自动管理设置','soft full')+'</details>';
    const install=s.packages.length&&!s.busy&&!s.owned?button('preview','查看安装方案','soft full'):'';
    // Never offer to start a managed script on a port occupied by another service.
    const canStart=!s.busy&&!s.owned&&!s.listening;
    const control=s.owned?button('stop','停止服务','quiet bad'):canStart?button('start','启动服务','primary'):'';
    return intro+
      (s.note&&s.note!==s.message?'<p class="hint">'+esc(s.note)+'</p>':'')+
      (s.tool?'<p class="hint">运行环境　'+esc(s.tool)+'</p>':'')+
      (s.missing.length?'<p class="hint bad">缺少依赖　'+list(s.missing)+'</p>':
       '<p class="hint">仅核对声明的直接依赖及框架是否存在，不校验全部版本或动态导入。</p>')+
      (s.hint&&s.hint!==s.message?'<p class="hint">最近启动日志　'+esc(s.hint)+'</p>':'')+
      install+
      (s.busy?'<p class="hint">可关闭此面板。安装完成后在此查看结果。</p>':policy)+
      (s.listening&&s.owned?launch:'')+
      '<div class="file-actions">'+edit+'</div><div class="footer">'+retry+control+'</div>';
  }

  async function open(id,reason=''){
    if(!state.local||byId(id)?.kind!=='service')return;
    present('运行与诊断','<div id="service-ops"><p class="hint">正在检查项目环境和端口…</p></div>','','editor');
    const panel=$('#service-ops');
    let installToken='',timer;
    const valid=()=>panel.isConnected&&dialog.open&&byId(id);
    async function inspect(){
      clearTimeout(timer);
      const info=await api('ops/status',{id});
      if(!valid())return;
      panel.innerHTML=details(info,reason);
      reason='';
      if(info.busy)timer=setTimeout(()=>{if(valid())inspect().catch(fail);},1800);
    }
    panel.addEventListener('click',event=>{
      const b=event.target.closest('[data-ops]');
      if(!b||!valid())return;
      if(panel.hasAttribute('aria-busy'))return notice('正在处理上一步操作，请稍候。');
      panel.setAttribute('aria-busy','true');
      run(b,async()=>{
        const action=b.dataset.ops;
        if(action==='edit')return edit(byId(id));
        if(action==='inspect')return inspect();
        if(action==='preview'){
          const plan=await api('ops/preview',{id});
          if(!valid())return;
          installToken=plan.token;
          panel.innerHTML='<h3>核对依赖安装范围</h3><p class="hint">'+list(plan.packages)+'</p>'+
            '<p class="hint">目标目录　'+esc(plan.destination)+'</p>'+
            '<p class="explain">将联网安装软件包及其依赖，可能调整已有版本。Python 仅安装二进制发行包，必要时新建 .venv。npm 禁止安装脚本。</p>'+
            check('accept','我信任这个项目、运行环境和软件包，并同意安装',false)+
            '<div class="footer">'+button('inspect','返回')+button('install','确认安装','primary')+'</div>';
          return;
        }
        if(action==='install'){
          if(!$('[name=accept]',panel).checked)throw new Error('请核对软件包并勾选安装确认。');
          await api('ops/install',{id,token:installToken,confirmed:true});
        }
        if(action==='save'){
          await api('ops/configure',{id,idle:Number($('#ops-idle').value),restart:$('[name=restart]',panel).checked});
          notice('自动管理设置已保存');
        }
        if(action==='start'||action==='stop'){
          try{
            await api(action==='start'?'ops/start':'stop',{id});
            if(valid())notice(action==='start'?'服务已启动，点击「打开项目」访问网页。':'服务已停止。再次打开项目时会按需启动。');
          }finally{
            await refresh();
            if(valid())await inspect();
          }
          return;
        }
        if(valid())await inspect();
      }).finally(()=>panel.removeAttribute('aria-busy'));
    });
    await inspect();
  }
  // The feedback preview and clipboard share one allowlist. No free text, DOM content,
  // API errors, addresses or full health-check rows are ever appended to the report.
  const topics={auto:'自动检查连接',find:'手机找不到电脑',install:'安装包下载失败',pair:'扫码或配对失败',drop:'已配对但连不上',
    library:'手机没有显示项目',remote:'外出时无法连接',project:'项目打不开',other:'其他问题或建议'};
  const fields={
    edition:{bundle:'安装包',source:'源码运行'},
    network:{both:'局域网和私有组网',lan:'局域网',private:'私有组网',none:'未找到可用地址'},
    access:{off:'未开启',changed:'原地址已失效',stopped:'原地址未监听',lan:'局域网已开启',private:'私有组网已开启'},
    secondary:{off:'未开启',ready:'已开启',waiting:'等待恢复'},
    discovery:{off:'未开启',ready:'已开启',manual:'需要扫码或手动输入'},
    invitation:{none:'未生成或已用过',expired:'已失效',valid:'有效'},
    pairing:{none:'无有效配对',paired:'已配对，近期未见请求',recent:'近期有已配对设备请求'},
    projects:{empty:'还没有项目',private:'仅电脑可见',shared:'有项目允许手机访问'},
    apk:{available:'有安装包',absent:'未找到安装包'}
  };
  function report(s,topic){
    const label=k=>typeof s[k]==='string'&&Object.prototype.hasOwnProperty.call(fields[k],s[k])?fields[k][s[k]]:'未能检查';
    const version=typeof s.version==='string'&&/^[0-9]{1,4}(\.[0-9]{1,4}){2}$/.test(s.version)?' v'+s.version:'';
    const subject=Object.prototype.hasOwnProperty.call(topics,topic)?topics[topic]:topics.auto;
    return ['栖台'+version+' · '+label('edition')+' · '+subject,
      '可用网络　'+label('network')+'　手机访问　'+label('access'),
      '局域网发现　'+label('discovery')+'　备用组网　'+label('secondary'),
      '配对码　'+label('invitation')+'　设备　'+label('pairing'),
      '项目　'+label('projects')+'　安卓下载　'+label('apk')].join('\n');
  }
  function advice(s,topic){
    const setup=btn('support-connect','qr','连接设置','soft');
    const remote=window.QitaiGuide?btn('remote-guide','monitor','远程访问设置','soft'):setup;
    const guide=window.QitaiGuide?btn('first-run','book','查看新手指南','soft'):setup;
    const health=window.QitaiDesktop?btn('health','monitor','检查系统健康','soft'):'';
    const card=(title,body,next=setup)=>'<strong>'+title+'</strong><p class="hint">'+body+'</p>'+next;
    if(!s.access||s.network==='unknown')
      return card('暂时无法读取电脑连接状态','确认栖台仍在运行，检查电脑网络后重新检测。','');
    if(topic==='other')return card('提交使用反馈','复制下方报告后，在反馈渠道补充遇到的问题或希望改进的地方。','');
    if(topic==='project')return card('先在电脑打开同一个项目','若电脑也打不开，请检查项目的入口、服务和依赖。手机使用后端服务时请保持电脑在线。',health);
    if(topic==='remote')return card(s.access==='private'||s.secondary==='ready'?'已开启私有组网访问':'检查外出访问设置',
      '建议在两端登录同一个 Tailscale 网络，确认电脑在线。首次配对使用「连接手机」中选定的主地址，局域网发现仅限同一局域网。',remote);
    if(topic==='install'&&s.apk==='absent')return card('电脑上未找到安卓安装包',
      '请从可信发行渠道下载栖台安卓通用版。已装好 App 的手机可直接配对。',window.QitaiGuide?btn('versions','downloads','版本与下载','soft'):setup);
    if(s.network==='none')return card('未找到可用的网络地址','把电脑与手机连到同一个可信局域网，或连接 Tailscale，然后重新检测。','');
    if(s.access==='off')return card('尚未开启手机访问','在「连接设置」选择双方能访问的网络，再开启手机访问。只在电脑使用时可保持关闭。');
    if(s.access==='changed'||s.access==='stopped')return card(
      s.access==='changed'?'原来的电脑地址已失效':'原地址没有开启手机访问',
      '重新选择可用的连接地址。已配对的安卓手机可在「连接诊断」中查找电脑并核对指纹。'+
      (s.secondary==='ready'?'已配对设备也可尝试备用组网地址。':''));
    if(topic==='install')return card('使用手机可以访问的下载地址','进入「连接设置」，展开「下载栖台安卓版」。下载期间保持电脑运行，并确保手机能访问所选网络。');
    if(topic==='find'||(topic==='drop'&&s.pairing!=='none')){
      if(s.access==='private')return card('请手动输入私有组网地址','确认手机与电脑在同一个私有网络。安卓 App 的「查找电脑」只搜索局域网。',remote);
      return card(s.discovery==='ready'?'电脑端已开启局域网发现':'请扫码或手动输入地址',
        '确认两端在同一个可信局域网。访客 Wi-Fi 或设备隔离可能阻止互访。在手机「连接诊断」中核对电脑地址与指纹。');
    }
    if(topic==='pair'||s.pairing==='none'){
      if(s.invitation==='expired')return card('配对码已失效','请回到连接设置，选择「添加设备」并使用新配对码。配对码限一次使用，五分钟内有效。');
      if(s.invitation==='valid')return card('配对码仍在有效期内','回到连接设置，选择「添加设备」查看二维码和配对码。若安卓 App 的电脑指纹与电脑端不一致，请取消配对。');
      return card('为新设备生成配对码','打开连接设置，选择「添加设备」。已使用的配对码不能重复使用。配对时请核对电脑指纹。');
    }
    if(s.projects!=='shared'||topic==='library')return card(
      s.projects==='empty'?'先添加一个项目':'检查项目的手机访问权限',
      '打开项目的编辑页，按需勾选「允许已配对的手机访问」并保存，再刷新手机项目库。',guide);
    if(s.secondary==='waiting')return card('备用组网尚未恢复','确认电脑和手机的 Tailscale 已连接。主地址仍可在对应网络中使用。',remote);
    if(s.pairing==='recent')return card('近期有已配对设备访问','电脑在最近 75 秒内收到过请求。若这台手机仍打不开项目，请选择上方的具体现象。','');
    return card('已配对，近期未收到请求','在手机上打开栖台，稍候再点「重新检测」。若仍未连接，请在手机「连接诊断」中核对电脑地址。');
  }
  async function support(back){
    if(!state?.local)return;
    present('连接诊断与反馈',`<section id="support-panel">
      <label class="field">遇到了什么问题？
        <select id="support-topic">${Object.entries(topics).map(([key,name])=>'<option value="'+key+'">'+name+'</option>').join('')}</select>
      </label>
      <div id="support-advice" role="status"></div>
      <label class="field">脱敏报告预览<textarea id="support-report" readonly rows="6" spellcheck="false"></textarea></label>
      <p class="hint">仅检查这台电脑。报告不包含地址、配对凭据、项目名称或日志。核对后可复制给维护者，不会自动上传。</p>
      <div class="footer"><button type="button" id="support-retry" class="soft">重新检测</button>
        <button type="button" id="support-copy" class="primary">复制报告</button></div>
      <p id="support-status" class="hint" role="status"></p>
      ${btn('feedback','heart','免注册反馈 · 核对诊断后再发送','soft full','data-back="support"')}
      <p class="hint"><a href="https://github.com/rehtd/Qitai/issues/new/choose" target="_blank" rel="noopener noreferrer">到 GitHub 提交普通反馈 ↗</a>　公开可见，请勿粘贴配对码、日志或安全漏洞详情。</p>
    </section>`,back==='connect'?'support-connect':'settings','editor');
    const panel=$('#support-panel'),topic=$('#support-topic'),preview=$('#support-report');
    const status=$('#support-status'),tip=$('#support-advice'),copy=$('#support-copy');
    let snapshot=null;
    const valid=()=>panel.isConnected&&dialog.open;
    function show(){
      if(!snapshot)return;
      status.textContent='';
      tip.innerHTML=advice(snapshot,topic.value);
      preview.value=report(snapshot,topic.value);
    }
    async function inspect(){
      snapshot=null;
      copy.disabled=true;
      status.textContent=preview.value='';
      tip.textContent='正在检查本机网络与配对状态…';
      let data;
      try{data=await api('ops/support',{},6000);}
      catch{data={version:state?.version};}
      if(!valid())return;
      snapshot=data;
      show();
      copy.disabled=false;
    }
    topic.onchange=show;
    const retry=$('#support-retry');
    retry.onclick=()=>run(retry,inspect);
    copy.onclick=()=>run(copy,async()=>{
      if(!snapshot)return;
      const text=report(snapshot,topic.value);
      preview.value=text;
      try{
        await navigator.clipboard.writeText(text);
        if(valid()&&preview.value===text)status.textContent='已复制。请手动发给维护者，可补充复现步骤和期望结果。请勿发送配对码或二维码。';
      }catch{
        if(!valid()||preview.value!==text)return;
        preview.focus();
        preview.select();
        status.textContent='无法直接写入剪贴板，已选中报告。请手动复制。';
      }
    });
    await run(retry,inspect);
  }
  return {open,support};
})();
