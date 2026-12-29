'use strict';
// Desktop-only. Screens are computed from the current library, including restored profiles.
window.QitaiGuide = (() => {
  function demoButton(){
    return `<button class="welcome-demo" type="button" data-do="guide-demo">
      ${emblem({icon:'chart',color:'teal'})}
      <span>添加示例「随手计数」<small>默认仅本机可见，可随时移除。</small></span>
      ${icon('add',18)}</button>`;
  }
  const start=()=>`${demoButton()}<div class="intro-steps">${btn('first-run','book','查看三步指南','quiet')}${btn('connect','qr','先连接手机','quiet')}</div>`;
  async function addDemo(){
    const {item,created}=await api('welcome/demo');
    await refresh();
    navigate('home');
    const target=$$('.project .open').find(button=>button.dataset.id===item.id);
    if(!target)throw new Error('项目库已变更，请刷新后重试。');
    target.focus({preventScroll:true});
    target.scrollIntoView({block:'nearest'});
    notice(created?'示例已添加，点「随手计数」开始体验':'项目已存在，已定位到「'+item.name+'」');
  }
  const settingsRows=(advanced=false)=>advanced?
    actionRow('remote-guide','monitor','远程访问与局域网发现','查看 Tailscale 状态与连接建议'):
    actionRow('versions','downloads','版本与下载','Windows 安装程序、栖台安卓版')
    +actionRow('first-run','book','新手指南','添加项目、选择手机可见项目、配对设备');
  // Retain the next action when a first-time user returns from their project.
  // Existing one-item libraries have no session marker and need no onboarding.
  let firstId='';
  const firstKey='qitai.firstProject';
  function remember(id){
    if(id===firstId)return;
    firstId=id;
    try{
      if(id)sessionStorage.setItem(firstKey,id);
      else sessionStorage.removeItem(firstKey);
    }catch{} // Browsers may disable storage.
  }
  function observe(previous,next){
    if(!previous)try{firstId=sessionStorage.getItem(firstKey)||'';}catch{}
    const it=next.items.length===1?next.items[0]:null;
    if(it&&previous?.local&&!previous.items.length)remember(it.id);
    if(!it||it.id!==firstId||it.shared&&next.address&&next.devices.length)remember('');
  }
  function nextStep(){
    const it=byId(firstId);
    if(!it||it.shared&&state.address&&state.devices.length)return '';
    const title=it.shared?'下一步，连接手机':'项目已添加，目前仅电脑可见';
    const hint=it.shared?'手机配对后就能打开这个项目。':'需要在手机使用时，编辑项目并勾选「允许已配对的手机访问」。';
    return `<section id="first-next" aria-label="首次添加提示">
      ${icon('check',21)}<div><strong>${title}</strong><small>${hint}</small></div>
      ${btn(it.shared?'guide-pair':'guide-edit',null,it.shared?'连接手机':'编辑访问范围','soft',`data-id="${esc(it.id)}"`)}
      ${ib('guide-hide','close','关闭首次添加提示')}</section>`;
  }
  function download(base){
    const url=base+'android/Qitai-Universal.apk';
    return `<details class="stable"><summary>下载栖台安卓版 · 长期链接</summary>
      <div class="paircode"><canvas id="stable-qr" aria-label="仅下载栖台安卓版"></canvas></div>
      <div class="url"><span>${esc(url)}</span>${ib('copy','copy','复制安卓下载地址','',`data-url="${esc(url)}"`)}</div>
      <p class="hint">只下载安装包，不含配对凭据。电脑在线、地址不变且开启手机访问时一直有效。原专属版用户请先打开旧应用，按「迁移到新栖台」操作。</p></details>`;
  }
  function tour(){
    const n=state.items.length, count=state.items.filter(x=>x.shared).length;
    const paired=!!state.address&&state.devices.length>0;
    const done=[n>0,count>0,paired];
    const steps=done.filter(Boolean).length;
    const title=!n?'添加一个你想用的项目':!count?'选出可在手机打开的项目':
      !paired?'连接你的手机':'已配置完成，在手机上打开项目';
    const tip=!n?'先试试内置示例，也可以接入自己的工具。':
      !count?'仅在电脑使用可跳过后两步。手机权限可随时更改。':
      !paired?'配对后，手机就能看到已允许访问的项目。':
      '在安卓 App 点项目右侧的「⋯ → 下载到手机」，可在「离线」页打开支持下载的项目。';
    const access=n?`<details id="guide-access" class="stable" ${count?'':'open'}>
        <summary>2 · 手机可见项目 · ${count} / ${n} ${icon('down',16)}</summary>
        <p>点选项目并勾选「允许已配对的手机访问」，保存后对所有已配对设备生效。</p>
        ${state.items.map(it=>actionRow('guide-edit',it.shared?'check':'pen',it.name,
          it.shared?'已允许配对手机访问':'仅电脑可见',`data-id="${esc(it.id)}"`)).join('')}
      </details>`:'<p class="hint welcome-pending">2 · 添加后，选择哪些项目允许已配对的手机访问。</p>';
    const pairTitle=paired?'管理已配对设备':state.address?'配对手机':'开启手机访问';
    const pairTip=paired?'已配对 '+state.devices.length+' 台，查看设备和连接状态':
      state.address?'手机扫码或输入 8 位配对码':'同一 Wi-Fi 选局域网，异地选已连接的 Tailscale 地址';
    present('新手指南',`<section class="welcome-progress">
        <div><b>${title}</b><span>${steps} / 3</span></div>
        <ol aria-label="设置进度">${['添加项目','设置手机可见性','配对设备'].map((label,i)=>
          `<li data-done="${done[i]}" aria-label="${label}，${done[i]?'已完成':'待完成'}"></li>`).join('')}</ol>
        <p class="hint">${tip}</p>
      </section>
      ${actionRow('add',n?'check':'add','1 · 添加项目',n?'已有 '+n+' 个项目，可继续添加':'填入本机端口或网址，或选择网页文件')}
      ${n?'':demoButton()}
      ${access}
      ${actionRow('connect',paired?'check':'qr','3 · '+pairTitle,pairTip)}
      <p class="hint">连接手机后，运行后端服务需保持电脑在线。只有不依赖网络的网页和文件，下载后才能完全离线使用。</p>
      ${n?`<details class="stable"><summary>体验内置示例 ${icon('down',16)}</summary><p>已有示例将直接定位，保留原设置。</p>${demoButton()}</details>`:''}
      ${window.QitaiMigration?actionRow('migration','folder','从旧电脑迁移','使用加密备份恢复到空项目库'):''}`,'settings');
  }
  async function remote(){
    const {tail,selected,discovery,error,extra,desired}=await api('distribution/network');
    const status={ready:'本机 Tailscale 正在运行',missing:'未检测到本机 Tailscale',
      offline:'Tailscale 未连接，请打开并登录',unknown:'无法读取 Tailscale 状态，请在客户端确认',
      'no-ip':'Tailscale 已运行，尚无可用 IPv4 地址',unverified:'发现私有组网地址，未确认 Tailscale 状态'};
    const use=!!tail.ip&&tail.ip===selected;
    present('远程访问与局域网发现',`<div class="guide-panel"><b>${esc(status[tail.status])}</b>
      <p>${use?'栖台已选用 '+esc(selected):'栖台当前使用 '+esc(selected||'仅本机访问')}</p>
      <p>${esc(error||(discovery?'局域网发现已开启，安卓可查找本机。':'选用局域网地址后可自动开启局域网发现。'))}</p></div>
      ${desired?`<div class="guide-panel"><b>${extra?'局域网与 Tailscale 同时可用':'等待 Tailscale 恢复'}</b>
      <p>${esc(desired)}:${state.port} · 仅允许已配对设备连接。原局域网地址保留。</p>
      ${btn('dual-off','stop','关闭额外的 Tailscale 访问','soft full')}</div>`:
      tail.ip&&!use&&selected?`<div class="guide-panel"><b>保留局域网地址</b>
      <p>同时监听 ${esc(tail.ip)}:${state.port}，仅供已配对设备使用。关闭手机访问时一并关闭。</p>
      ${btn('dual-on','monitor','同时开启 Tailscale 访问','primary full',`data-ip="${esc(tail.ip)}" data-primary="${esc(selected)}"`)}</div>`:''}
      <h3>出门访问家里的项目</h3>
      <ol class="guide-steps"><li>在电脑和手机上<a href="https://tailscale.com/download" target="_blank" rel="noreferrer">安装 Tailscale</a>，连接同一个私有网络。</li>
      <li>建议同时开启两个地址，让安卓 V1.9.1 及以上版本在家联网一次，记住两条线路。离家后自动尝试远程，回家优先局域网。也可以在手机的「设置 → 连接方式」调整。</li>
      <li>保持电脑开机、栖台运行。关闭手机 Wi-Fi 后打开项目，确认组网访问权限和防火墙允许管理端口 ${state.port} 及项目端口。</li></ol>
      <p class="hint">远程访问需要两端 Tailscale 在线。电脑状态无法证明手机已连通。局域网查找仅在同一子网有效，跨网请扫码或输入地址。请勿把管理端口公开到互联网。</p>
      ${tail.ip&&!use&&!desired?btn('tail-select','monitor','仅使用 '+esc(tail.ip)+' · 查看切换选项','soft full',`data-ip="${esc(tail.ip)}"`):''}
      ${btn('connect','qr','连接手机','soft full')}`,'settings');
  }
  async function versions(action='status',data={}){
    const info=await api('distribution/'+action,data), rel=info.release;
    const link=(type,title)=>{
      const asset=rel?.assets[type];
      if(!asset)return '';
      return `<div class="release-link"><a href="${esc(asset.url)}" rel="noreferrer" target="_blank">下载${title} v${esc(rel.version)}</a><small>SHA-256 · ${esc(asset.sha256)}</small></div>`;
    };
    const checked=rel?`<div id="checked-release" class="guide-panel"><b>${info.newer?'发现新版本':'电脑端已是相同或更新版本'} · v${esc(rel.version)}${rel.preview?' · 公开测试版':''}</b>
      ${link('windows','Windows 安装程序')}${link('portable','Windows 免安装包')}${link('android','栖台安卓版')}
      <p>安装前核对文件摘要。Windows 请先退出栖台再覆盖安装。手机仅可用同一签名的安装包升级。</p></div>`:'';
    present('版本与下载',`<div class="guide-panel"><b>电脑端 · v${esc(info.current)}</b>
      <p>栖台安卓版 · ${info.android.version?'v'+esc(info.android.version):'未识别本地版本'}</p>
      ${info.android.sha256?`<small>SHA-256 · ${esc(info.android.sha256)}</small>`:''}</div>
      ${actionRow('universal-connect','phone','连接手机与下载 APK','开启手机访问后可复制长期下载地址')}
      ${checked}<label class="field">公开发行源 · 可选<input id="repository" value="${esc(info.repository)}" maxlength="140" autocomplete="off" placeholder="GitHub 用户名/仓库名"></label>
      <button type="button" id="official-repo" class="soft full">填入栖台官方源 · rehtd/Qitai</button>
      <label class="field">更新渠道<select id="release-channel"><option value="stable">仅正式版</option><option value="preview" ${info.preview?'selected':''}>正式版和公开测试版</option></select></label>
      <p class="hint">留空则不联网检查。只填写可信仓库，电脑和已配对的安卓 App 共用此渠道。测试版可能有问题，升级前请备份。检查只提供下载，不会自动安装。</p>
      <p id="repository-dirty" class="hint" role="status" hidden>发行源已更改。请先保存，再检查新版本。</p>
      ${btn('version-save',null,'保存发行源','soft full','disabled')}
      ${info.repository?btn('version-check','sync','检查新版本','primary full'):''}`,'settings');
    const input=$('#repository'), check=$('[data-do=version-check]',dialog), result=$('#checked-release');
    $('#official-repo').onclick=()=>{
      input.value='rehtd/Qitai';
      input.oninput();
      input.focus();
    };
    const channel=$('#release-channel');
    channel.disabled=!input.value.trim();
    input.oninput=channel.onchange=()=>{
      channel.disabled=!input.value.trim();
      const dirty=input.value.trim()!==info.repository||(!channel.disabled&&(channel.value==='preview')!==!!info.preview);
      $('#repository-dirty').hidden=!dirty;
      $('[data-do=version-save]',dialog).disabled=!dirty;
      if(check)check.disabled=dirty;
      if(result)result.hidden=dirty;
    };
  }
  async function progress(it,change){
    if(!it)throw new Error('项目已变更，请刷新。');
    const result=await api(change?'progress/config':'progress/status',{id:it.id,...change});
    const {enabled,revision}=result;
    present('跨设备进度',`<div class="guide-panel"><b>${esc(it.name)} · ${enabled?'已开启':'未开启'}</b>
      <p>${revision===null?'本地记录异常，原文件已保留':revision?'已保存到第 '+revision+' 版':'尚无同步记录'}</p></div>
      <p class="hint">需要网页主动接入同步接口。该项目的脚本可读写一份共享进度，电脑和所有获准访问该项目的手机共用。请仅对可信项目开启。关闭后电脑保留记录。</p>
      <details class="stable"><summary>项目开发者如何接入</summary>
        <p class="hint">引入 /__qitai_sync.js，调用 QitaiProgress.read() 读取，使用 commit(revision, values) 保存。离线后通过 flush() 重试，遇到冲突需确认。详见示例「随手计数」。</p></details>
      ${btn('progress-toggle','sync',enabled?'关闭同步并保留记录':'信任此项目并开启同步',enabled?'soft full':'primary full',
         `data-id="${esc(it.id)}" data-enabled="${!enabled}"`)}`);
  }
  async function handle(key,button,it){
    switch(key){
      case 'first-run':tour();break;
      case 'guide-demo':await addDemo();break;
      case 'guide-hide':remember('');draw();break;
      case 'guide-pair':if(it)await connect(!state.devices?.length);break;
      case 'guide-edit':
        if(it){
          edit(it);
          const field=$('#editor [name=shared]');
          field?.focus({preventScroll:true});
          field?.closest('label')?.scrollIntoView({block:'center'});
        }
        break;
      case 'remote-guide':await remote();break;
      case 'dual-on':case 'dual-off':{
        await api('distribution/dual',{enabled:key==='dual-on',ip:button.dataset.ip,primary:button.dataset.primary});
        await refresh();await remote();break;
      }
      case 'tail-select':{
        await connect(false,true);
        const ip=$('#ip');
        if(ip&&[...ip.options].some(x=>x.value===button.dataset.ip)){
          ip.value=button.dataset.ip;ip.dispatchEvent(new Event('change'));
        }else notice('网络地址有变化，请重新选择。');
        break;
      }
      case 'versions':await versions();break;
      case 'version-save':await versions('config',{repository:$('#repository').value.trim(),preview:$('#release-channel').value==='preview'});notice('发行源已保存');break;
      case 'version-check':await versions('check');break;
      case 'progress':await progress(it);break;
      case 'progress-toggle':await progress(it,{enabled:button.dataset.enabled==='true',confirm:true});break;
    }
  }
  return {start,settingsRows,download,handle,observe,nextStep};
})();
