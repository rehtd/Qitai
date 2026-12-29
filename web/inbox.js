
// Shared by the desktop page and the Android WebView. All remote content is data.
window.QitaiInbox = (() => {
  const tabs = {all:'全部', unread:'未读', saved:'收藏', archived:'归档'};
  const kinds = {
    text:['文字','file'], html:['图文','book'], markdown:['文档','book'], json:['数据','code'],
    task:['待办','check'], table:['表格','grid'], chart:['图表','chart'], code:['代码','code'],
    image:['图片','photo'], gallery:['图集','photo'], video:['视频','play'], audio:['音频','music'],
    pdf:['PDF','file'], link:['链接','link'], brief:['简报','book']
  };
  const call = (action, data={}) => (window.qitaiInboxApi || api)('inbox/'+action, data);
  const array = v => Array.isArray(v) ? v : [];
  const printable = v => typeof v==='string' ? v : JSON.stringify(v??'',null,2);
  const timeAt = ts => new Date(ts*1000).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false});
  const dateAt = ts => new Date(ts*1000).toLocaleDateString('zh-CN',{year:'numeric',month:'long',day:'numeric'});
  const fullTime = ts => dateAt(ts)+' '+timeAt(ts);
  const brief = m => m.content?.schema==='brief.v1' && Array.isArray(m.content.sections);
  const kind = m => brief(m) ? kinds.brief : (Object.prototype.hasOwnProperty.call(kinds,m.format) ? kinds[m.format] : kinds.text);
  const button = (op,glyph,label,cls='',attrs='') =>
    `<button type="button" data-ib="${op}" class="${cls}" ${attrs}>${glyph?icon(glyph,18):''}${esc(label)}</button>`;
  const tool = (op,glyph,label,attrs='') =>
    button(op,glyph,'','icon',`aria-label="${esc(label)}" title="${esc(label)}" ${attrs}`);
  const toggle = (op,glyph,label,active,attrs='') =>
    button(op,glyph,label,'in-chip',`aria-pressed="${!!active}" ${attrs}`);
  const selected = (yes,attr='checked') => yes ? attr : '';
  let tab='all', source='', offset=0, request=0, opening=0, current=null;
  let lastQuery='', list=[], sources=[], unread=0;
  const earlierOffsets=[];
  const limit=40;

  function listRow(m){
    const [type,glyph]=kind(m);
    const when = m.snoozeUntil>Date.now()/1000 ? '提醒于 '+fullTime(m.snoozeUntil) : '';
    const status = [m.done?'已完成':'',when,m.archived?'已归档':''].filter(Boolean).join(' · ');
    const id = `data-id="${esc(m.id)}"`;
    return `<div class="in-row ${m.read?'':'in-new'}">
      <button type="button" data-ib="open" ${id} class="in-open">
        <span class="emblem ${m.done?'green':brief(m)?'blue':m.format==='task'?'orange':'teal'}">${icon(glyph,21)}</span>
        <span class="in-blurb">
          <span class="in-meta"><span>${esc(m.sourceName||'栖台')} · ${type}</span>
            <time>${esc(timeAt(m.created))}</time></span>
          <strong>${m.read?'':'<i aria-label="未读"></i>'}${esc(m.title)}</strong>
          ${m.summary&&m.summary!==m.title?`<span class="in-preview">${esc(m.summary)}</span>`:''}
          ${status?`<small>${esc(status)}</small>`:''}
        </span>
      </button>
      ${tool('star','pin',m.saved?'取消收藏':'收藏消息',`${id} aria-pressed="${!!m.saved}"`)}
    </div>`;
  }
  function render(data){
    unread=Number(data.unread)||0;
    if(!source)window.qitaiUnread?.(unread);
    list=array(data.items);
    const today = new Date(), yesterday = new Date();
    yesterday.setDate(today.getDate()-1);
    const days = new Map();
    for(const m of list){
      const date = dateAt(m.created);
      const day=date===dateAt(+today/1000)?'今天':date===dateAt(+yesterday/1000)?'昨天':date;
      if(!days.has(day)) days.set(day,[]);
      days.get(day).push(listRow(m));
    }
    const empty=filter.trim()||source ? '没有匹配的消息' : {
      all:'还没有消息',unread:'消息都读完了',saved:'还没有收藏',archived:'还没有归档'
    }[tab];
    const choices = new Map(sources.map(s=>[s.id,s.name]));
    for(const m of list) if(m.source) choices.set(m.source,m.sourceName||m.source);
    if(source&&!choices.has(source)) choices.set(source,source);
    const total=Number(data.total)||0;
    const status = [
      data.synced ? '上次同步 '+fullTime(data.synced) : state.disconnected?'当前为离线副本':'',
      data.pending ? '待同步 '+data.pending+' 项' : ''
    ].filter(Boolean).join(' · ');
    $('#content').innerHTML=`<section class="in-box">
      <div class="section-head">
        <h1>消息<small>${unread?unread+' 未读':'全部已读'}</small></h1>
        <div class="in-tools">
          ${state.local?btn('inbox-admin','add','推送管理','soft'):''}
          ${tool('refresh','sync','刷新消息')}
          ${tool('settings','settings','消息设置')}
        </div>
      </div>
      <div class="in-controls">
        <div class="in-tabs" role="group" aria-label="消息筛选">
          ${Object.entries(tabs).map(([k,label])=>toggle('tab','',label,tab===k,`data-key="${k}"`)).join('')}
        </div>
        <div class="in-sources">
          <select aria-label="按来源筛选" id="in-source"><option value="">全部来源</option>
            ${[...choices].map(([id,name])=>`<option value="${esc(id)}" ${selected(id===source,'selected')}>${esc(name)}</option>`).join('')}
          </select>
          ${unread?button('ask-read','check','全部标为已读','quiet'):''}
        </div>
      </div>
      ${status?`<p class="hint in-sync">${esc(status)}</p>`:''}
      ${list.length?[...days].map(([day,rows])=>`<h2 class="in-day">${esc(day)}</h2><div class="in-group">${rows.join('')}</div>`).join(''):
        `<div class="empty welcome"><span class="welcome-icon">${icon('book',28)}</span><h3>${empty}</h3>
          ${filter.trim()||source?button('reset','','清除筛选','soft'):tab==='all'?`<p class="hint">${state.local?'通过「推送管理」发送第一条消息，或接入项目的定时推送。':'电脑接入项目推送后，消息会出现在这里。'}</p>`:''}</div>`}
      ${offset||total>list.length?`<div class="in-pager">${offset?button('prev','back','上一页'):''}<span class="hint">${offset+1}–${offset+list.length} / ${total}</span>
        ${offset+list.length<total?button('next','arrow','下一页'):''}</div>`:''}
    </section>`;
  }
  function showLatest(){
    tab='all';source='';offset=0;
    navigate('inbox');
  }
  async function draw(){
    if(page!=='inbox'||!$('#content'))return;
    const query=filter.trim();
    if(lastQuery!==query)offset=0;
    if(!offset)earlierOffsets.length=0;
    lastQuery=query;
    const ticket=++request;
    if(!$('.in-box')) $('#content').innerHTML='<div class="empty" role="status">正在读取消息…</div>';
    try{
      const result=await call('list',{limit,offset,filter:tab,source,query});
      if(ticket!==request||page!=='inbox')return;
      if(offset && !result.items?.length){offset=0;return draw();}
      if(Array.isArray(result.sources)) sources=result.sources;
      render(result);
      if(!result.sources&&!query){
        // Keep the source selector useful even when filtering or paging.
        const info=await call('settings').catch(()=>null);
        if(ticket!==request||page!=='inbox'||!info?.sources)return;
        sources=info.sources;
        const select=$('#in-source');
        if(select) for(const s of sources) if(![...select.options].some(o=>o.value===s.id))select.add(new Option(s.name,s.id));
      }
    }catch(e){
      if(ticket!==request||page!=='inbox')return;
      if(e.message==='PAIR')return fail(e);
      $('#content').innerHTML=`<div class="empty welcome"><h3>暂时无法读取消息</h3><p class="hint">${esc(e.message)}</p>${button('refresh','sync','重试','soft')}</div>`;
    }
  }
  async function settings(){
    const {settings:s={},sources:items}=await call('settings');
    sources=array(items);
    const check=(id,name,hint,on)=>`<label class="check"><input type="checkbox" id="${id}" ${selected(on)}><span>${name}<small>${hint}</small></span></label>`;
    present('消息设置',`
      ${android?.inbox?actionRow('inbox-native','phone','安卓通知','检查系统权限与后台接收'):''}
      ${state.local?actionRow('inbox-admin','add','推送管理','发送消息、接入项目与管理定时推送'):''}
      ${state.disconnected?'<p class="hint">连接电脑后可以修改提醒偏好和订阅。</p>':''}
      <h3>提醒偏好</h3>
      ${check('in-quiet','定时免打扰','此时段仍会收取消息，暂停通知提醒。',s.quiet)}
      <div class="field-pair in-times">
        <label class="field">从<input id="in-start" type="time" required value="${esc(s.quietStart)}"></label>
        <label class="field">至<input id="in-end" type="time" required value="${esc(s.quietEnd)}"></label>
      </div>
      ${check('in-hide','隐藏通知预览','在系统通知中隐藏消息内容。',s.hidePreview)}
      ${button('prefs','','保存提醒偏好','primary full')}
      <h3>订阅来源</h3><p class="hint">调整后立即生效，已收到的消息会保留。</p>
      ${sources.map(s=>`<button class="action" type="button" data-ib="subscribe" data-source="${esc(s.id)}" role="switch" aria-checked="${!!s.subscribed}">
        ${icon('book')}<span>${esc(s.name)}</span><span class="switch" aria-hidden="true" aria-checked="${!!s.subscribed}"></span></button>`).join('')||'<p class="hint">接入来源后即可管理订阅。</p>'}`);
    if(state.disconnected)for(const el of $$('input,[data-ib=prefs],[data-ib=subscribe]',dialog))el.disabled=true;
  }


  function webURL(value){
    if(typeof value!=='string'||!/^https?:\/\//i.test(value)||/[\u0000-\u001f\\]/.test(value))return '';
    try{
      const u=new URL(value);
      return u.username||u.password ? '' : u.href;
    }catch{return '';}
  }
  function link(raw,label,type='web'){
    const url=webURL(raw);
    if(!url)return esc(label||raw);
    return `<button type="button" class="in-link" data-ib="link" data-url="${esc(url)}" data-type="${type}" title="${esc(url)}">${esc(label||raw)}${icon('open',15)}</button>`;
  }
  function code(value,lang=''){
    const text=printable(value);
    const highlighted = text.length>60000 ? esc(text) : text.split(/("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|\/\/[^\n]*|#[^\n]*|\b(?:const|let|var|return|import|from|for|in|if|else|while|class|function|def|true|false|null|None|True|False|async|await|\d+)\b)/g)
      .map((s,i)=>i%2?`<span class="in-${/^['"]/.test(s)?'string':/^[#/]/.test(s)?'comment':'token'}">${esc(s)}</span>`:esc(s)).join('');
    return `<div class="in-code"><div><span>${esc(lang||'代码')}</span>${button('copy','copy','复制')}</div><pre><code>${highlighted}</code></pre></div>`;
  }
  function table(columns,rows,cell=esc){
    if(array(columns).length*array(rows).length>20000)return code({columns,rows},'JSON');
    const row=(values,tag)=>`<tr>${array(values).map(v=>`<${tag}>${cell(printable(v))}</${tag}>`).join('')}</tr>`;
    return `<div class="in-scroll" tabindex="0"><table><thead>${row(columns,'th')}</thead><tbody>${array(rows).map(r=>row(Array.isArray(r)?r:array(columns).map(c=>r&&Object.prototype.hasOwnProperty.call(r,c)?r[c]:''),'td')).join('')}</tbody></table></div>`;
  }
  function chart(c){
    const vals=array(c?.values).map(Number);
    if(!vals.length||!vals.every(Number.isFinite)||vals.length>200)return code(c,'JSON');
    const labels=vals.map((_,i)=>String(c.labels?.[i]??i+1));
    const lo=Math.min(0,...vals),hi=Math.max(0,...vals);
    const step=560/vals.length;
    const x=i=>20+(i+0.5)*step, y=v=>190-165*((v-lo)/(hi-lo||1));
    const line=c.type==='line';
    const stride=Math.ceil(vals.length/6);
    return `<figure class="in-chart"><figcaption>${esc(c.title||'')}${c.unit?' · '+esc(c.unit):''}</figcaption>
      <svg role="img" aria-label="图表，详细数值见下方" viewBox="0 0 600 234">
        <line x1="12" x2="588" y1="${y(0)}" y2="${y(0)}" stroke="var(--quiet)"/>
        ${line?`<polyline points="${vals.map((v,i)=>x(i)+','+y(v)).join(' ')}" stroke="currentColor" fill="none" stroke-width="3"/>`:''}
        ${vals.map((v,i)=>`<g fill="currentColor"><title>${esc(labels[i])} · ${v}</title>
          ${line?`<circle cx="${x(i)}" cy="${y(v)}" r="4"/>`:`<rect x="${x(i)-step*.29}" width="${step*.58}" y="${Math.min(y(v),y(0))}" height="${Math.abs(y(0)-y(v))}" rx="3"/>`}
          ${i%stride?'':`<text x="${x(i)}" y="222" text-anchor="middle">${esc(labels[i].slice(0,5))}</text>`}</g>`).join('')}
      </svg>
      <details><summary>查看数据 · ${vals.length} 项</summary>${table(['名称','数值'],vals.map((v,i)=>[labels[i],v]))}</details></figure>`;
  }

  // Parse in inert template contents. Rebuild a small set of formatting tags:
  // never copy attributes, classes, handlers, form fields or active embeds.
  const safeTags=new Set('p h1 h2 h3 h4 h5 h6 br hr b i em strong small u s del mark sup sub blockquote ul ol li table thead tbody tfoot th tr td pre code details summary'.split(' '));
  const skipTags=new Set('script style svg math form button input textarea select iframe embed object video audio template noscript head title link meta'.split(' '));
  function article(html){
    const template=document.createElement('template');
    template.innerHTML=html;
    function read(el,depth){
      if(el.nodeType===3)return esc(el.data);
      if(el.nodeType!==1)return '';
      const tag=el.localName;
      if(skipTags.has(tag)||el.namespaceURI!=='http://www.w3.org/1999/xhtml')return '';
      if(tag==='a')return link(el.getAttribute('href'),el.textContent);
      if(tag==='img')return link(el.getAttribute('src'),el.getAttribute('alt')||'查看原图');
      if(tag==='pre')return code(el.textContent);
      if(tag==='br'||tag==='hr')return '<'+tag+'>';
      if(depth>36)return esc(el.textContent);
      const inner=[...el.childNodes].map(child=>read(child,depth+1)).join('');
      if(tag==='table')return `<div class="in-scroll" tabindex="0"><table>${inner}</table></div>`;
      if(safeTags.has(tag))return `<${tag}>${inner}</${tag}>`;
      return ['div','article','section'].includes(tag)?'<div>'+inner+'</div>':inner;
    }
    return [...template.content.childNodes].map(el=>read(el,0)).join('');
  }

  function inline(s){
    const parts=s.split(/(\x60[^\x60\n]+\x60|\*\*[^*\n]+\*\*|\*[^*\n]+\*|!?\[[^\[\]\n]*\]\(https?:\/\/[^()\s]+\)|https?:\/\/[^\s<>"'()\[\]]+)/gi);
    return parts.map((piece,i)=>{
      if(i%2===0)return esc(piece);
      if(piece.startsWith('`'))return '<code>'+esc(piece.slice(1,-1))+'</code>';
      if(piece.startsWith('**'))return '<strong>'+esc(piece.slice(2,-2))+'</strong>';
      if(piece.startsWith('*'))return '<em>'+esc(piece.slice(1,-1))+'</em>';
      if(piece.includes('](')){
        const [label,url]=piece.slice(piece.startsWith('!')?2:1,-1).split('](');
        return link(url,label);
      }
      return link(piece,piece);
    }).join('');
  }
  function markdown(src){
    const lines=src.replace(/\r\n?/g,'\n').split('\n'),out=[];
    const cells=s=>s.trim().replace(/^\||\|$/g,'').split('|').map(c=>c.trim());
    const bullet=s=>s.match(/^\s*(?:([-*+])|\d+[.)])\s+(.+)/);
    let i=0;
    while(i<lines.length){
      const s=lines[i++];
      if(!s.trim())continue;
      const heading=s.match(/^(#{1,6})\s+(.+)/);
      const item=bullet(s);
      if(s.startsWith('```')){
        const block=[];
        while(i<lines.length&&!lines[i].startsWith('```'))block.push(lines[i++]);
        i++;
        out.push(code(block.join('\n'),s.slice(3).trim()));
      }else if(s.includes('|')&&lines[i]?.includes('|')&&cells(lines[i]).every(c=>/^:?-{2,}:?$/.test(c))){
        i++;
        const rows=[];
        while(i<lines.length&&lines[i].includes('|'))rows.push(cells(lines[i++]));
        out.push(table(cells(s),rows,inline));
      }else if(heading){
        const n=heading[1].length;
        out.push(`<h${n}>${inline(heading[2])}</h${n}>`);
      }else if(item){
        const tag=item[1]?'ul':'ol';
        const rows=[item[2]];
        while(i<lines.length){
          const next=bullet(lines[i]);
          if(!next||!!next[1]!==!!item[1])break;
          rows.push(next[2]);i++;
        }
        out.push(`<${tag}>${rows.map(v=>'<li>'+inline(v)+'</li>').join('')}</${tag}>`);
      }else if(/^>\s?/.test(s))out.push('<blockquote>'+inline(s.replace(/^>\s?/,''))+'</blockquote>');
      else if(/^-{3,}$/.test(s))out.push('<hr>');
      else out.push('<p>'+inline(s)+'</p>');
    }
    return out.join('');
  }


  function digest(c){

    return `<div class="in-brief">
      ${c.sections.length>1?`<details class="in-toc">
        <summary>${c.date?esc(c.date)+' · ':''}栏目目录（${c.sections.length}）</summary>
        ${c.sections.map((section,i)=>button('jump','',`${section?.title||'未命名'} · ${array(section?.items).length}`,'',`data-index="${i}"`)).join('')}
      </details>`:''}
      ${c.sections.map((section,i)=>`<section>
        <h2><span>${String(i+1).padStart(2,'0')}</span>${esc(section?.title)}${c.sections.length>1?tool('toc','list','返回目录'):''}</h2>
        ${array(section?.items).map(story=>{

          return `<article>
            <h3>${esc(story?.title)}</h3>
            ${array(story?.paragraphs).map(p=>`<p class="in-lines">${p?.label?`<strong>${esc(p.label)}</strong>`:''}${esc(p?.text??p)}</p>`).join('')}
            <div class="in-refs">
              ${array(story?.links).map(a=>link(a?.url,a?.label||'阅读原文')).join('')}
              ${c.canFavorite&&Number.isSafeInteger(story?.id)?toggle('favorite','heart',story.favorite?'已收藏':'收藏条目',story.favorite,`data-index="${story.id}"`):''}
            </div>
          </article>`;
        }).join('')}
      </section>`).join('')}
    </div>`;
  }
  function body(m){
    const c=m.content;
    if(brief(m))return digest(c);
    switch(m.format){
      case 'html':return article(printable(c));
      case 'markdown':return markdown(printable(c));
      case 'code':return code(c);
      case 'json':return code(c,'JSON');
      case 'link':return link(c,c);
      case 'table':
        if(Array.isArray(c?.columns)&&Array.isArray(c?.rows))return table(c.columns,c.rows);
        if(Array.isArray(c)&&c.length&&c.every(row=>row&&typeof row==='object'&&!Array.isArray(row))){
          const columns=[...new Set(c.flatMap(row=>Object.keys(row)))];
          if(columns.length*c.length<20000)return table(columns,c);
        }
        return code(c,'JSON');
      case 'chart':
        if(c&&typeof c==='object'&&!Array.isArray(c)&&Object.values(c).every(Number.isFinite)){
          return chart({labels:Object.keys(c),values:Object.values(c)});
        }
        return chart(c);
    }
    if(['image','gallery','video','audio','pdf'].includes(m.format)&&webURL(c))return link(c,'查看'+kind(m)[0],m.format==='pdf'?'pdf':'web');
    if(typeof c==='object'&&c)return code(c,'JSON');
    return `<div class="in-lines">${esc(c)}</div>`;
  }

  function files(m){
    if(!m.attachments?.length)return '';
    return `<div class="in-files">${array(m.attachments).map((a,i)=>{
      if(!a)return '';
      if(a.url)return link(a.url,a.name||'查看附件',a.type==='pdf'?'pdf':'web');
      if(!/^[a-f\d]{64}$/.test(a.sha256))return '';
      return `<div class="in-file" data-file="${i}">
        ${button('file',kinds[a.type]?.[1]||'file',a.name||'查看附件','soft full')}
        <small>${Math.ceil(a.size/1024)} KB</small>
      </div>`;
    }).join('')}</div>`;
  }
  let blobs=new Set();
  function cleanup(){
    for(const url of blobs)URL.revokeObjectURL(url);
    blobs.clear();
    current=null;
  }
  async function loadFile(el){
    const a=current.attachments[Number(el.dataset.file)];
    const url=await window.qitaiInboxFile(current.id,a);
    if(!el.isConnected||!dialog.open){
      if(url.startsWith('blob:'))URL.revokeObjectURL(url);
      return;
    }
    if(url.startsWith('blob:'))blobs.add(url);
    if(a.type==='pdf')return window.qitaiReadURL(url,'pdf',a.sha256);
    if(a.type==='image'){
      el.innerHTML=`<button type="button" data-ib="zoom" aria-label="放大 · ${esc(a.name)}"><img alt="${esc(a.name)}"></button>`;
      $('img',el).src=url;
    }else if(['video','audio'].includes(a.type)){
      const player=document.createElement(a.type);
      player.preload='metadata';
      player.controls=true;
      player.setAttribute('playsinline','');
      player.setAttribute('aria-label',a.name);
      player.src=url;
      el.replaceChildren(player);
    }
    const child=$('img,audio,video',el);
    if(child){
      child.addEventListener('error',()=>{el.innerHTML=button('file','sync','加载失败，点击重试','soft full');},{once:true});
      const caption=document.createElement('small');
      caption.textContent=a.name;
      el.append(caption);
    }
  }
  function gallery(index){
    const photos=$$('.in-file img',dialog);
    const pic=photos[(index+photos.length)%photos.length];
    if(!pic)return;
    let panel=$('.in-gallery',dialog);
    if(!panel){
      panel=document.createElement('div');
      panel.className='in-gallery';
      dialog.append(panel);
    }
    panel.dataset.index=photos.indexOf(pic);
    panel.innerHTML=`<img src="${esc(pic.src)}" alt="${esc(pic.alt)}"><div>
      ${photos.length>1?tool('before','back','上一张'):''}
      <span>${photos.indexOf(pic)+1} / ${photos.length}</span>
      ${photos.length>1?tool('after','arrow','下一张'):''}
      ${tool('dismiss','close','关闭图片')}</div>`;
    $('[data-ib=dismiss]',panel).focus({preventScroll:true});
  }
  function actions(m){
    const custom=array(m.actions), action=k=>custom.find(a=>a?.action===k);
    const project=m.project&&byId(m.project);
    const snoozed=Number(m.snoozeUntil)>Date.now()/1000;
    return `<div class="in-commands">
      ${custom.filter(a=>a?.action==='link').map(a=>link(a.url,a.label)).join('')}
      ${project?btn('open','open',esc(action('open_project')?.label||'打开项目'),'soft',`data-id="${esc(project.id)}"`):''}
      ${m.format==='task'||action('done')||m.done?toggle('done','check',m.done?'已完成':action('done')?.label||'标为完成',m.done):''}
      ${toggle('later','recent',snoozed?'取消提醒':action('snooze')?.label||'稍后提醒',snoozed)}
      ${toggle('archive','folder',m.archived?'移出归档':'归档',m.archived)}
      ${button('read','book',m.read?'标为未读':'标为已读','quiet')}
      ${snoozed?`<p class="hint">下次提醒 · ${esc(fullTime(m.snoozeUntil))}</p>`:''}
    </div>
    <div class="in-later" hidden>
      <p class="hint">到时将再次提醒。消息会回到未读列表，需开启手机通知。</p>
      ${[10,60,180,1440].map((v,i)=>button('snooze','',['10 分钟后','1 小时后','3 小时后','24 小时后'][i],'soft',`data-min="${v}"`)).join('')}
    </div>`;
  }
  function setToolbar(m){
    const bar=$('.in-reading',dialog);
    bar.innerHTML=tool('font-down','','减小字号')+tool('font-up','','增大字号')+
      tool('night','',dialog.classList.contains('in-dark')?'浅色阅读':'深色阅读')+
      tool('save','pin',m.saved?'取消收藏':'收藏消息',`aria-pressed="${!!m.saved}"`);
    $('[data-ib=font-down]',bar).textContent='A−';
    $('[data-ib=font-up]',bar).textContent='A+';
    const size=Number($('.in-body',dialog).dataset.size);
    $('[data-ib=font-down]',bar).disabled=size<=-1;
    $('[data-ib=font-up]',bar).disabled=size>=3;
    $('[data-ib=night]',bar).textContent=dialog.classList.contains('in-dark')?'浅色':'深色';
  }
  function show(m){
    cleanup();
    current=m;
    const style=preferences.get('readerDark'),size=Number(preferences.get('readerSize'))||0;
    const dark=style?style==='1':window.matchMedia('(prefers-color-scheme: dark)').matches;
    present('消息详情',`<section class="in-detail">
      <div class="in-meta"><span>${esc(m.sourceName||'栖台')} · ${kind(m)[0]}</span><time>${esc(fullTime(m.created))}</time></div>
      <h1>${esc(m.title)}</h1>
      ${m.summary&&m.summary!==m.content?`<p class="in-lead">${esc(m.summary)}</p>`:''}
      <div class="in-body" data-size="${size}">${body(m)}</div>
      ${files(m)}<div id="in-actions">${actions(m)}</div>
    </section>`,'',dark?'in-reader in-dark':'in-reader');
    $('#title',dialog).insertAdjacentHTML('afterend','<div class="in-reading"></div>');
    setToolbar(m);
    let budget=8*1024*1024;
    for(const el of $$('.in-file',dialog)){
      const a=m.attachments[Number(el.dataset.file)];
      if(a.type==='pdf'||a.size>budget)continue;
      budget-=a.size;
      $('button',el).disabled=true;
      loadFile(el).catch(()=>{
        const b=$('button',el);
        if(b){b.disabled=false;b.textContent='点击重试 · '+a.name;}
      });
    }
  }
  async function open(id){
    const ticket=++opening;
    let {item}=await call('get',{id});
    if(ticket!==opening)return;
    if(!item)throw new Error('没有找到这条消息，请刷新后重试。');
    if(!item.read&&!(item.snoozeUntil>Date.now()/1000)){
      try{item=(await call('update',{id,read:true})).item||item;}
      catch(e){
        if(e.message==='PAIR')throw e;
        if(ticket===opening){show(item);notice('已打开，已读状态暂未同步。');}
        return;
      }
      if(ticket!==opening)return;
      draw();
    }
    show(item);
  }
  async function change(flags){
    const id=current.id;
    const {item}=await call('update',{id,...flags});
    if(current?.id===id&&$('.in-detail',dialog)){
      current={...current,...flags,...item};
      $('#in-actions',dialog).innerHTML=actions(current);
      setToolbar(current);
      if(flags.archived || flags.read===false || flags.snoozeUntil)dialog.close();
    }
    return draw();
  }
  async function copyCode(b){
    const node=$('pre code',b.closest('.in-code'));
    try{await navigator.clipboard.writeText(node.textContent);}
    catch{
      const range=document.createRange(),selection=window.getSelection();
      range.selectNodeContents(node);
      selection.removeAllRanges();selection.addRange(range);
      if(!document.execCommand('copy'))return notice('已选中代码，请手动复制');
      selection.removeAllRanges();
    }
    notice('已复制');
  }


  async function handle(b){
    const d=b.dataset, op=d.ib;
    switch(op){
      case 'refresh':
        if(android?.inbox)location.href='qitai://inbox?op=sync';
        return draw();
      case 'open':return open(d.id);
      case 'settings':return settings();
      case 'tab':tab=d.key;offset=0;return draw();
      case 'prev':case 'next':
        if(op==='next'){earlierOffsets.push(offset);offset+=list.length;}
        else offset=earlierOffsets.pop()||0;
        window.scrollTo(0,0);return draw();
      case 'reset':
        source='';filter='';$('#search').value='';offset=0;
        return draw();
      case 'ask-read':{
        const label=source?$('#in-source').selectedOptions[0].textContent:'所有来源';
        present('全部标为已读？',`<p class="explain">将「${esc(label)}」的全部未读消息标为已读，包括当前搜索结果以外的消息。</p>
          <div class="footer">${btn('close','','取消','soft')}${button('read-all','','确认标为已读','primary')}</div>`);
        break;
      }
      case 'read-all':{
        const result=await call('read-all',{source});
        dialog.close();notice('已标记 '+result.count+' 条消息');
        return draw();
      }
      case 'star':
        await call('update',{id:d.id,saved:b.getAttribute('aria-pressed')!=='true'});
        return draw();
      case 'prefs':{
        const start=$('#in-start'),end=$('#in-end');
        if(!start.reportValidity()||!end.reportValidity())return;
        await call('settings',{quiet:$('#in-quiet').checked,quietStart:start.value,quietEnd:end.value,hidePreview:$('#in-hide').checked});
        if(b.isConnected)dialog.close();
        notice('已保存提醒偏好');return draw();
      }
      case 'subscribe':{
        const subscribed=b.getAttribute('aria-checked')!=='true';
        const result=await call('subscribe',{source:d.source,subscribed});
        sources=array(result.sources);
        b.setAttribute('aria-checked',subscribed);
        $('.switch',b).setAttribute('aria-checked',subscribed);
        notice(subscribed?'已订阅':'已取消订阅');
        return draw();
      }
      case 'font-down':case 'font-up':{
        const body=$('.in-body',dialog);
        const size=Math.max(-1,Math.min(3,Number(body.dataset.size)+(op==='font-down'?-1:1)));
        preferences.set('readerSize',String(size));body.dataset.size=size;
        setToolbar(current);
        notice('字号 '+(17+size*2));break;
      }
      case 'night':
        preferences.set('readerDark',dialog.classList.toggle('in-dark')?'1':'0');
        setToolbar(current);break;
      case 'link':{
        const url=webURL(d.url);
        if(url)return window.qitaiReadURL(url,d.type==='pdf'?'pdf':'web');
        break;
      }
      case 'file':return loadFile(b.closest('.in-file'));
      case 'zoom':gallery($$('.in-file img',dialog).indexOf($('img',b)));break;
      case 'before':case 'after':gallery(Number($('.in-gallery',dialog).dataset.index)+(op==='after'?1:-1));break;
      case 'dismiss':$('.in-gallery',dialog)?.remove();break;
      case 'copy':return copyCode(b);
      case 'jump':
        $('.in-toc',dialog).open=false;
        $$('.in-brief>section',dialog)[Number(d.index)]?.scrollIntoView({block:'start'});
        break;
      case 'toc':
        $('.in-toc',dialog).open=true;
        $('.in-toc',dialog).scrollIntoView({block:'start'});
        break;
      case 'save':return change({saved:!current.saved});
      case 'archive':{
        const archived=!current.archived;
        await change({archived});notice(archived?'已移至归档，可在「归档」中查看':'已移出归档');
        break;
      }
      case 'done':return change({done:!current.done});
      case 'read':return change({read:!current.read});
      case 'later':{
        if(current.snoozeUntil>Date.now()/1000)return change({snoozeUntil:0});
        const panel=$('.in-later',dialog);
        panel.hidden=!panel.hidden;
        if(!panel.hidden)panel.scrollIntoView({block:'nearest'});
        break;
      }
      case 'snooze':
        await change({snoozeUntil:Math.floor(Date.now()/1000)+Number(d.min)*60});
        notice('已设置提醒');break;
      case 'favorite':{
        const favorite=b.getAttribute('aria-pressed')!=='true';
        const result=await (window.qitaiInboxApi||api)('brief/mark',{id:current.id,index:Number(d.index),favorite});
        b.setAttribute('aria-pressed',!!result.favorite);
        b.innerHTML=icon('heart',18,!!result.favorite)+(result.favorite?'已收藏':'收藏条目');
        break;
      }
    }
  }
  document.addEventListener('click',event=>{
    const b=event.target.closest('button[data-ib]');
    if(b)run(b,()=>handle(b));
  });
  document.addEventListener('change',event=>{
    if(event.target.id==='in-source'){source=event.target.value;offset=0;draw();}
  });
  dialog.addEventListener('cancel',event=>{
    const panel=$('.in-gallery',dialog);
    if(panel){event.preventDefault();panel.remove();}
  });
  dialog.addEventListener('close',()=>{
    if(dialog.open)return;
    for(const player of $$('audio,video',dialog))player.pause();
    cleanup();
  });
  return {draw, refresh:draw, open, settings, showLatest, reading:()=>dialog.open&&$('.in-detail',dialog)?current?.id:''};
})();

