'use strict';
// Interactive illustrations only. No storage, trackers or network requests.
const select = query => document.querySelector(query);
const value = select('#value'), act = select('#act'), alt = select('#alt');
const names = {count:'随手计数', word:'单词卡片', timer:'专注时钟'};
const words = [['harbor', '港湾'], ['pocket', '口袋'], ['nest', '巢']];
let count = 0, view = 'count', word = 0, back = false, until = 0, left = 1500;
function paint() {
  if (view === 'timer') {
    const sec = until ? Math.max(0, Math.ceil((until - Date.now()) / 1000)) : left;
    if (!sec) { until = 0; left = 0; }
    value.textContent = [Math.floor(sec / 60), sec % 60].map(n=>String(n).padStart(2,'0')).join(':');
    act.textContent = until ? '暂停' : left === 1500 ? '开始' : left ? '继续' : '再来一次';
  } else if (view === 'word') {
    value.textContent = words[word][Number(back)];
    act.textContent = back ? '看单词' : '看释义';
  } else {
    value.textContent = count;
    act.textContent = '+ 1';
  }
  act.setAttribute('aria-label', view==='count' ? '计数加一' : act.textContent);
  alt.textContent = view==='word' ? '下一张' : '重置';
}
for (const tab of document.querySelectorAll('[data-demo]')) tab.onclick = () => {
  select('[aria-pressed=true]').setAttribute('aria-pressed', 'false');
  tab.setAttribute('aria-pressed', 'true');
  view = tab.dataset.demo;
  select('#demo-name').textContent = select('.featured strong').textContent = names[view];
  select('.stage').dataset.active = view;
  paint();
};
act.onclick = () => {
  if (view==='timer') {
    if (until) { left = Math.max(0, Math.ceil((until-Date.now())/1000)); until=0; }
    else until=Date.now()+(left||1500)*1000;
  } else if (view==='word') back=!back;
  else count++;
  paint();
};
alt.onclick = () => {
  if (view==='timer') { until=0; left=1500; }
  else if (view==='word') { word=(word+1)%words.length; back=false; }
  else count=0;
  paint();
};
setInterval(()=>{if(until && view==='timer')paint();}, 500);
