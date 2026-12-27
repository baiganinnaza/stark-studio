// The viewer never asks for the current draft and never writes to the server.
const el = id => document.getElementById(id);
const names = {ru:'Русский', kk:'Қазақша', en:'English'};
const query = new URLSearchParams(location.search);
let project, base, index = 0, scene = null, isolated = false;
let parts;
function value(id, s) { el(id).textContent = s; }
function option(id, key, label) { el(id).add(new Option(label, key)); }
function section(label, items) {
  items = items.filter(x => x != null && String(x).trim());
  if (!items.length) return;
  const div = document.createElement('section'), h = document.createElement('h3'), ul = document.createElement('ul');
  div.className = 'fact'; h.textContent = label; div.append(h, ul);
  for (const item of items) { const li = document.createElement('li'); li.textContent = item; ul.append(li); }
  el('facts').append(div);
}
function show() {
  const s = project.steps[index], total = project.steps.length;
  el('jump').value = String(index); el('prev').disabled = index === 0; el('next').disabled = index === total-1;
  value('position', 'Шаг ' + (index+1) + ' из ' + total); value('step-title', s.title || s.id);
  const wanted = el('language').value;
  const actual = [...new Set([wanted,'ru',...Object.keys(project.hints || {})])].find(l => project.hints?.[l]?.[s.hintKey]?.trim());
  value('hint', actual ? project.hints[actual][s.hintKey] : 'Подсказка для этого шага отсутствует.');
  el('hint').lang = actual || 'ru';
  value('hint-source', actual && actual !== wanted ? 'Подсказки на выбранном языке нет. Показан язык: ' + (names[actual] || actual) + '.' : '');
  el('facts').replaceChildren();
  section('Детали', (s.parts || []).map(id => (parts.get(id)?.name || id) + ' · ' + id));
  section('Крепёж', (s.fasteners || []).map(f => (f.name || 'Крепёж') + ' ×' + (f.qty ?? f.partIds.length) + (f.torqueNm != null ? ' · ' + f.torqueNm + ' Н·м' : '') + ' · ' + f.partIds.join(', ')));
  section('Инструмент', [s.tool]); section('Контроль', s.checks || []);
  if(s.review || s.reviewResolution) section('Замечание и решение технолога', [s.review, s.reviewResolution && (s.reviewResolution.reviewer + ': ' + s.reviewResolution.reason)]);
  scene?.select(index, isolated); el('replay').disabled = !scene?.canReplay();
  value('announce', el('position').textContent + '. ' + (s.title || s.id));
}
function go(i) { if (project && Number.isInteger(i) && i >= 0 && i < project.steps.length && i !== index) { index=i; show(); } }
document.addEventListener('keydown', e => {
  if (!project || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || ['SELECT','INPUT','TEXTAREA'].includes(e.target.tagName)) return;
  const dest = {ArrowLeft:index-1,ArrowRight:index+1,Home:0,End:project.steps.length-1}[e.key];
  if(dest != null){ e.preventDefault(); go(dest); }
});
el('prev').onclick = () => go(index-1); el('next').onclick = () => go(index+1);
el('jump').onchange = e => go(Number(e.target.value)); el('language').onchange = show;
el('replay').onclick = () => scene?.replay();
el('isolate').onclick = () => { isolated = !isolated; el('isolate').setAttribute('aria-pressed',String(isolated)); scene?.select(index, isolated); };
el('reset').onclick = () => scene?.reset();
async function start() {
  const id=query.get('project'), rev=query.get('revision');
  if (![id,rev].every(s => s && s.length <= 180 && /^[\p{L}\p{N}_-]+$/u.test(s))) throw Error('В ссылке не указаны корректные проект и редакция. Откройте ссылку на опубликованную инструкцию.');
  base='/api/projects/'+encodeURIComponent(id)+'/revisions/'+encodeURIComponent(rev);
  const r=await fetch(base,{headers:{Accept:'application/json'}});
  if (!r.ok) throw Error(r.status===404?'Эта редакция не найдена. Проверьте ссылку.':'Не удалось загрузить опубликованную инструкцию (HTTP '+r.status+').');
  const p=await r.json(), meta=p.publication;
  if (meta?.revision !== rev || p.id !== id || !Array.isArray(p.steps) || !p.steps.length || !Array.isArray(p.parts)) throw Error('Полученные данные не соответствуют указанной редакции.');
  project=p; parts=new Map(p.parts.map(x=>[x.id,x]));
  value('project-title',p.name || p.id); document.title=(p.name || p.id)+' · '+rev+' · Stark Studio';
  value('revision', [meta.label,rev, meta.approvedBy && 'Утвердил: '+meta.approvedBy,meta.createdAt].filter(Boolean).join(' · '));
  el('pdf').href=base+'/pdf'; el('package').href=base+'/export'; el('json').href=base;
  for (const [i,s] of p.steps.entries()) option('jump',String(i),(i+1)+'. '+(s.title || s.id));
  const langs=[...new Set(['ru',...Object.keys(p.hints || {})])];
  for (const l of langs) option('language',l,names[l] || l);
  el('language').value=langs.includes(query.get('lang'))?query.get('lang'):'ru';
  el('status').hidden=true; el('manual').hidden=false; show();
  try {
    const {makeScene}=await import('./player-scene.js');
    scene=await makeScene(el('viewport'),base+'/model.glb',p);
    el('model-status').hidden=true; el('reset').disabled=el('isolate').disabled=false;
    scene.select(index,isolated); el('replay').disabled=!scene.canReplay();
  } catch { value('model-status','3D недоступно. Инструкция справа или ниже; изображения деталей доступны в PDF, если модель включена в редакцию.'); }
}
start().catch(e=>{value('status',e.message || 'Не удалось открыть редакцию.');el('status').setAttribute('role','alert');el('status').hidden=false;});
