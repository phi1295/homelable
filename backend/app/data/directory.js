const $=q=>[...document.querySelectorAll(q)],box=document.querySelector('input'),none=document.getElementById('none');
const tabs=$('[role=tab]'),panels=tabs.map(tab=>document.getElementById(tab.getAttribute('aria-controls')));
const folds=$('details').map(fold=>[fold,fold.open]);
function show(at){tabs.forEach((tab,i)=>{tab.setAttribute('aria-selected',i===at);tab.tabIndex=i===at?0:-1;panels[i].hidden=i!==at});find()}
function find(){const words=box.value.toLowerCase().split(/\s+/).filter(Boolean);
panels.forEach((panel,i)=>{let left=0;for(const item of panel.querySelectorAll('[data-find]')){
const hit=words.every(word=>item.dataset.find.includes(word));item.hidden=!hit;if(hit)left++}
for(const part of panel.querySelectorAll('details,section,.part'))part.hidden=words.length>0&&!part.querySelector('[data-find]:not([hidden])');
tabs[i].querySelector('span').textContent=words.length?' ('+left+')':'';if(!panel.hidden)none.hidden=left>0});
for(const [fold,open] of folds)fold.open=words.length?true:open}
tabs.forEach((tab,i)=>{tab.addEventListener('click',()=>{show(i);history.replaceState(null,'',i?'#details':'#')});
tab.addEventListener('keydown',event=>{if(event.key==='ArrowRight'||event.key==='ArrowLeft'){const at=1-i;show(at);tabs[at].focus()}})});
for(const row of folds)row[0].addEventListener('toggle',()=>{if(!box.value.trim())row[1]=row[0].open});
box.addEventListener('input',find);
box.addEventListener('keydown',event=>{if(event.key!=='Enter')return;
const first=panels.find(panel=>!panel.hidden).querySelector('[data-find]:not([hidden]) a');if(first)location.href=first.href});
show(location.hash==='#details'?1:0);
