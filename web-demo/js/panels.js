// Панели рабочего окна: список шагов и деталей, свойства шага, лента сборки, проблемы.
import { $, $$, esc, icon, nParts, nSteps, prefs } from './util.js';
import { S, LANGS, MAX_HINT, change, emit, fasteners, hintOf, hover, isFastener, issues, on, partPath, flush, resolved, partLabel, partList, pick, select, setLang, shortTitle, stepOfPart, stepParts, partName } from './state.js';
import { deleteStep, mergeSteps, moveParts, moveStep, partsToNewStep, manualPath, setManualPath } from './ops.js';
import { writeHints } from './hints.js';
import { ask, guarded, closeMenus, pressed, toast, toggleMenu } from './ui.js';

let tab = 'steps', onlyIssues = false;
const done = (msg) => toast(msg, 'ok', { undo: true });

// ---------- слева: шаги ----------
function drawSteps() {
  const q = $('#query').value.trim().toLowerCase(), bad = new Map();
  for (const x of issues()) bad.set(x.i, [...(bad.get(x.i) || []), x]);
  const rows = [];
  S.steps.forEach((s, i) => {
    const marks = bad.get(i);
    if (onlyIssues && !marks) return;
    if (q && !`${i + 1} ${s.title} ${stepParts(s).map(partName).join(' ')}`.toLowerCase().includes(q)) return;
    const fast = fasteners(s).map((f) => `${f.name} ×${f.qty}`).join(', ');
    const flags = (marks || []).map((x) => `<span class="${x.level}" title="${esc(x.text)}">${icon(x.level === 'err' ? 'message-square-warning' : 'triangle-alert')}</span>`);
    rows.push(`<div class="step${i === S.sel ? ' sel' : ''}" role="button" tabindex="0" draggable="true" data-i="${i}" title="${esc(s.title)}" ${i === S.sel ? 'aria-current="step"' : ''}>
      <span class="n">${i + 1}</span><span class="b"><span class="t">${esc(shortTitle(s))}</span>${fast ? `<span class="s">${esc(fast)}</span>` : ''}</span><span class="flags">${[...new Set(flags)].join('')}</span></div>`);
  });
  $('#stepList').innerHTML = rows.join('') || `<p class="none">${onlyIssues && !q ? 'Исправлять нечего.' : 'Ничего не найдено.'}</p>`;
  $('#stepCount').textContent = S.steps.length;
}

// ---------- слева: детали ----------
function drawParts() {
  const q = $('#query').value.trim().toLowerCase();
  const rows = S.project.parts.filter((p) => !q || partLabel(p.id).toLowerCase().includes(q)).map((p) => {
    const i = stepOfPart(p.id), f = isFastener(p.id);
    return `<div class="part${f ? ' fast' : ''}${S.picked.has(p.id) ? ' picked' : ''}" role="button" tabindex="0" draggable="true" data-pid="${esc(p.id)}" title="${esc(partLabel(p.id))}" aria-pressed="${S.picked.has(p.id)}">
      ${icon(f ? 'wrench' : 'box')}<span class="t">${esc(partLabel(p.id))}</span><small>${i < 0 ? 'без шага' : `шаг ${i + 1}`}</small></div>`;
  });
  $('#partList').innerHTML = rows.join('') || '<p class="none">Ничего не найдено.</p>';
  $('#partCount').textContent = S.project.parts.length;
}

function drawTip() {
  const n = S.picked.size, t = $('#tip');
  t.classList.toggle('acting', n > 0);
  if (!n) {
    t.textContent = tab === 'steps' ? 'Перетащите шаг, чтобы изменить порядок.'
      : 'Щёлкните деталь. С Ctrl можно выбрать несколько. Перетащите их на сегмент ленты внизу, чтобы перенести в другой шаг.';
    return;
  }
  const inside = [...S.picked].every((p) => stepOfPart(p) === S.sel);
  const whole = S.steps[S.sel] && inside && n === stepParts(S.steps[S.sel]).length;
  t.innerHTML = `<div class="row"><span>${n === 1 ? esc(partLabel([...S.picked][0])) : `Выбрано: ${nParts(n)}`}</span><button class="btn quiet icon" data-tip="clear" title="Снять выбор (Esc)" aria-label="Снять выбор">${icon('x')}</button></div>
    <div class="row"><button class="btn" data-tip="here" ${inside ? 'disabled' : ''}>${inside ? `Уже в шаге ${S.sel + 1}` : `В шаг ${S.sel + 1}`}</button><button class="btn" data-tip="new" ${whole ? 'disabled' : ''}>${icon('list-plus')}В новый шаг</button></div>`;
}
$('#tip').addEventListener('click', (e) => {
  const a = e.target.closest('[data-tip]')?.dataset.tip, pids = [...S.picked];
  if (a === 'clear') pick([]);
  if (a === 'here') relocate(pids, S.sel);
  if (a === 'new') toNewStep(pids);
});

function relocate(pids, to) {
  const what = pids.length === 1 ? partLabel(pids[0]) : nParts(pids.length);
  if (!moveParts(pids, to)) return;
  pick([]); emit('select');
  done(`Перенесено в шаг ${S.sel + 1}: ${what}`);
}
function toNewStep(pids) {
  partsToNewStep(pids); pick([]); emit('select');
  done(`Новый шаг ${S.sel + 1}: ${shortTitle(S.steps[S.sel])}`);
}

function showTab(name) {
  tab = name;
  $$('[data-tab]').forEach((b) => b.setAttribute('aria-selected', b.dataset.tab === name));
  $('#stepList').hidden = name !== 'steps'; $('#partList').hidden = name !== 'parts';
  $('#onlyIssues').hidden = name !== 'steps';
  drawTip();
}
$$('[data-tab]').forEach((b) => { b.onclick = () => showTab(b.dataset.tab); });
$('#query').oninput = () => { drawSteps(); drawParts(); };
$('#onlyIssues').onclick = () => { onlyIssues = !onlyIssues; pressed($('#onlyIssues'), onlyIssues); drawSteps(); };

function listClick(e) {
  const st = e.target.closest('.step'), pt = e.target.closest('.part');
  if (st) select(+st.dataset.i);
  if (pt) {
    const pid = pt.dataset.pid, many = e.ctrlKey || e.metaKey || e.shiftKey;
    if (many) pick([pid], 'toggle');
    else { pick(S.picked.size === 1 && S.picked.has(pid) ? [] : [pid]); if (stepOfPart(pid) >= 0) select(stepOfPart(pid)); }
  }
}
for (const l of ['#stepList', '#partList']) {
  $(l).addEventListener('click', listClick);
  $(l).addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches('.step, .part')) { e.preventDefault(); listClick(e); } });
}

// ---------- перетаскивание: шаг в списке, детали на шаг списка или сегмент ленты ----------
let drag = null;
const clearMarks = () => $$('.drop-into, .drop-before, .drop-after').forEach((e) => e.classList.remove('drop-into', 'drop-before', 'drop-after'));
document.addEventListener('dragstart', (e) => {
  const st = e.target.closest?.('.step'), pt = e.target.closest?.('[data-pid]');
  if (!st && !pt) return;
  if (st) drag = { step: +st.dataset.i };
  else { const pid = pt.dataset.pid; drag = { pids: S.picked.has(pid) ? [...S.picked] : pt.dataset.pids ? pt.dataset.pids.split(' ') : [pid] }; }
  e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', '');
});
const dropTarget = (e) => (drag ? e.target.closest?.(drag.pids ? '.step, #segs button' : '.step, #segs button') : null);
document.addEventListener('dragover', (e) => {
  const t = dropTarget(e); clearMarks();
  if (!t) return;
  e.preventDefault(); e.dataTransfer.dropEffect = 'move';
  const i = +t.dataset.i;
  t.classList.add(drag.pids ? 'drop-into' : i > drag.step ? 'drop-after' : i < drag.step ? 'drop-before' : 'none');
});
document.addEventListener('drop', (e) => {
  const t = dropTarget(e); clearMarks();
  if (!t) return;
  e.preventDefault();
  const d = drag; drag = null;
  if (d.pids) relocate(d.pids, +t.dataset.i); else { moveStep(d.step, +t.dataset.i); emit('select'); }
});
document.addEventListener('dragend', () => { drag = null; clearMarks(); });

// ---------- справа: свойства шага ----------
function drawDetail() {
  const s = S.steps[S.sel], i = S.sel, n = S.steps.length;
  if (!s) { $('#detail').innerHTML = ''; return; }
  const ru = hintOf(s, 'ru').trim();
  const line = (pids, name, extra = '') => {
    const all = pids.every((p) => S.picked.has(p)), f = isFastener(pids[0]);
    return `<div class="line${f ? ' fast' : ''}${all ? ' picked' : ''}" draggable="true" data-pid="${esc(pids[0])}" data-pids="${esc(pids.join(' '))}"><button class="nm" aria-pressed="${all}" title="Выбрать">${icon(f ? 'wrench' : 'box')}<span>${esc(name)}</span></button>${extra}</div>`;
  };
  $('#detail').innerHTML = `
  <div class="h"><div class="row"><span class="num">Шаг ${i + 1} из ${n}</span><span class="grow"></span>
      <button class="btn quiet icon sm" data-do="up" title="Раньше" aria-label="Переставить шаг раньше" ${i ? '' : 'disabled'}>${icon('arrow-up')}</button>
      <button class="btn quiet icon sm" data-do="down" title="Позже" aria-label="Переставить шаг позже" ${i < n - 1 ? '' : 'disabled'}>${icon('arrow-down')}</button></div>
    <input id="stepTitle" aria-label="Название шага" title="Название шага" value="${esc(shortTitle(s))}"></div>
  <div class="scroll">
    ${s.review ? `<section class="reviewcard ${resolved(s) ? 'signed' : ''}"><strong>${resolved(s) ? 'Демонстрационная отметка' : 'Требуется проверка технолога (демо)'}</strong><p>${esc(s.review)}</p>
      ${resolved(s) ? `<p>${esc(s.reviewResolution.reviewer)}: ${esc(s.reviewResolution.reason)}</p><button class="btn quiet" data-do="reopen">Вернуть на проверку</button>` : '<button class="btn" data-do="reviewed">Отметить для демонстрации</button>'}</section>` : ''}
    ${s.hintStale && ru ? `<div class="warnbox">${icon('triangle-alert')}<span>Состав шага изменился. Подсказка ещё подходит?</span><button data-do="hintok">Подходит</button></div>` : ''}
    <div class="sec"><h3>Инструкция оператора<span class="lang" role="tablist">${LANGS.map((l) => `<button role="tab" data-lang="${l}" aria-selected="${l === S.lang}" class="${hintOf(s, l).trim() ? '' : 'miss'}" title="${hintOf(s, l).trim() ? '' : 'Нет подсказки'}">${l}</button>`).join('')}</span></h3>
      <textarea class="inp" id="hintText" rows="3" aria-label="Инструкция оператора" placeholder="Что сделать на этом шаге"></textarea>
      <div class="under"><button disabled data-do="hint">${icon('sparkles')}<span id="hintAct"></span></button><span id="hintLen"></span></div>
      <button disabled class="fill" data-do="fill"></button></div>
    <div class="sec"><h3>Детали<span>${s.parts.length}</span></h3>${s.parts.map((p) => line([p], partLabel(p))).join('')}</div>
    ${fasteners(s).length ? `<div class="sec"><h3>Крепёж<span>${fasteners(s).reduce((a, f) => a + f.partIds.length, 0)}</span></h3>${fasteners(s).map((f, k) => line(f.partIds, `${f.name} ×${f.qty}`, `<label class="q"><input class="inp" data-torque="${k}" type="number" min="0" step="0.1" placeholder="–" aria-label="Момент затяжки, Н·м" title="Момент затяжки" value="${esc(f.torqueNm ?? '')}">Н·м</label>`)).join('')}</div>` : ''}
    <div class="sec"><h3>Траектория установки</h3><p class="muted">Смещения деталей относительно собранного положения.</p><button class="btn" data-do="path">Изменить траекторию</button></div>
    <div class="sec"><h3>Инструмент</h3><input class="inp" id="tool" aria-label="Инструмент" placeholder="Например, шестигранник 5 мм"></div>
    <div class="sec"><h3>Проверки</h3><textarea class="inp" id="checks" rows="3" aria-label="Проверки" placeholder="По одной в строке: прокладка уложена в паз"></textarea></div>
  </div>
  <div class="acts"></div>`;
  $('#tool').value = s.tool || ''; $('#checks').value = (s.checks || []).join('\n'); $('#hintText').value = hintOf(s);
  drawHintState(); drawActs();
}

function drawHintState() {
  const s = S.steps[S.sel]; if (!s) return;
  const h = hintOf(s), miss = S.steps.filter((x) => !hintOf(x).trim()).length;
  $('#hintAct').textContent = h.trim() ? 'Предложить другой текст' : 'Написать подсказку';
  $('#hintLen').textContent = `${h.length} из ${MAX_HINT}`; $('#hintLen').classList.toggle('over', h.length > MAX_HINT);
  const fill = $('[data-do=fill]'); fill.hidden = miss < 2; fill.textContent = `Написать все недостающие на ${S.lang}: ${miss}`;
}

function drawActs() {
  const s = S.steps[S.sel], box = $('#detail .acts'); if (!s || !box) return;
  const own = stepParts(s), n = own.filter((p) => S.picked.has(p)).length, last = S.sel === S.steps.length - 1;
  const canSplit = n > 0 && n < own.length;
  box.innerHTML = `<button class="btn" data-do="split" ${canSplit ? '' : 'disabled'} title="${canSplit ? 'Вынести выбранные детали в новый шаг' : 'Выберите выше детали, которые уйдут в новый шаг'}">${icon('scissors')}Разделить</button>
    <button class="btn" data-do="merge" ${last ? 'disabled' : ''} title="Объединить со следующим шагом">${icon('merge')}Объединить</button><span class="grow"></span>
    <button class="btn quiet icon" data-do="del" ${S.steps.length < 2 ? 'disabled' : ''} title="Удалить шаг: детали перейдут в соседний" aria-label="Удалить шаг">${icon('trash-2')}</button>`;
}

async function reviewStep(s) {
  if (!await guarded(flush)) return;
  if (S.steps[S.sel] !== s) return;
  const form = await ask({ title: 'Отметка в локальном демо', text: s.review, ok: 'Записать отметку', fill: (b) => {
    b.insertAdjacentHTML('beforeend', '<label class="field">Имя для черновика<input required maxlength="120" class="inp" name="reviewer" autocomplete="off"></label><label class="field">Демонстрационная заметка (не подтверждает безопасность)<textarea required maxlength="800" class="inp" name="reason" rows="3"></textarea></label>');
  } });
  if (!form || S.steps[S.sel] !== s) return;
  const reason = form.get('reason').trim(), reviewer = form.get('reviewer').trim();
  if (!reason || !reviewer) return toast('Укажите имя и основание проверки.', 'err');
  change(() => { s.reviewResolution = { reason, reviewer }; });
}
async function editPath(s) {
  const ids = stepParts(s);
  const f = await ask({ title: 'Траектория детали', ok: 'Применить', fill: (b) => {
    b.innerHTML = `<label class="field">Деталь<select class="inp" name="pid">${ids.map((pid) => `<option value="${esc(pid)}">${esc(partLabel(pid))}</option>`).join('')}</select></label><label class="field">Смещения X Y Z в мм, по точке на строку<textarea class="inp" rows="5" name="points" required placeholder="0 100 0"></textarea></label><p class="muted">Оси 3D-вида: Y вверх. Точки идут по ходу установки. Конечная точка 0 0 0 добавляется автоматически. Правка требует проверки технологом.</p>`;
    const input = b.querySelector('[name=points]'), select = b.querySelector('select');
    const fill = () => { input.setCustomValidity(''); input.value = (partPath(s, select.value) || []).slice(0, -1).map((pt) => pt.map((x) => Number((1000 * x).toFixed(5))).join(' ')).join('\n'); };
    input.oninput = () => { try { manualPath(input.value); input.setCustomValidity(''); } catch (e) { input.setCustomValidity(e.message); } };
    select.onchange = fill; fill();
  } });
  if (f && S.steps[S.sel] === s) await guarded(() => { setManualPath(s, f.get('pid'), manualPath(f.get('points'))); });
}
$('#detail').addEventListener('click', (e) => {
  const s = S.steps[S.sel], lang = e.target.closest('[data-lang]')?.dataset.lang;
  if (lang) return setLang(lang);
  const nm = e.target.closest('.nm');
  if (nm) { const pids = nm.parentElement.dataset.pids.split(' '); return pick(pids, pids.every((p) => S.picked.has(p)) ? 'toggle' : 'add'); }
  const i = S.sel;
  switch (e.target.closest('[data-do]')?.dataset.do) {
    case 'up': moveStep(i, i - 1); emit('select'); break;
    case 'down': moveStep(i, i + 1); emit('select'); break;
    case 'reviewed': reviewStep(s); break;
    case 'reopen': change(() => { delete s.reviewResolution; }); break;
    case 'path': editPath(s); break;
    case 'hintok': change(() => { delete s.hintStale; }); break;
    case 'hint': writeHints({ lang: S.lang, keys: [s.hintKey] }); break;
    case 'fill': writeHints({ lang: S.lang, onlyMissing: true }); break;
    case 'split': toNewStep(stepParts(s).filter((p) => S.picked.has(p))); break;
    case 'merge': mergeSteps(i + 1, i); emit('select'); done(`Шаги ${i + 1} и ${i + 2} объединены`); break;
    case 'del': { const t = shortTitle(s); deleteStep(i); emit('select'); done(`Шаг «${t}» удалён, детали перешли в шаг ${S.sel + 1}`); break; }
    default:
  }
});
$('#detail').addEventListener('input', (e) => {
  const s = S.steps[S.sel], t = e.target, v = t.value;
  if (t.id === 'hintText') {
    change(() => { (S.hints[S.lang] ||= {})[s.hintKey] = v; if (S.lang === 'ru') delete s.hintStale; }, `hint:${S.lang}:${s.hintKey}`);
    drawHintState(); $(`#detail [data-lang=${S.lang}]`).classList.toggle('miss', !v.trim());
  }
  if (t.id === 'tool') change(() => { s.tool = v; }, `tool:${s.hintKey}`);
  if (t.id === 'checks') change(() => { s.checks = v.split('\n').map((x) => x.trim()).filter(Boolean); }, `checks:${s.hintKey}`);
  if (t.id === 'stepTitle') change(() => { s.autoTitle = !v.trim(); s.title = v.trim(); }, `title:${s.hintKey}`);
  if (t.dataset.torque) change(() => { fasteners(s)[+t.dataset.torque].torqueNm = v === '' ? null : +v; }, `torque:${s.hintKey}:${t.dataset.torque}`);
});
$('#detail').addEventListener('change', (e) => { if (e.target.id === 'stepTitle') e.target.value = shortTitle(S.steps[S.sel]); }); // пустое название снова становится автоматическим
$('#detail').addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches('input')) e.target.blur(); });

// ---------- лента сборки ----------
function drawStrip() {
  const bad = new Map(); for (const x of issues()) if (x.level === 'err' || !bad.has(x.i)) bad.set(x.i, x.level);
  const box = $('#segs'), avg = box.clientWidth / Math.max(S.steps.length, 1);
  box.className = avg < 9 ? 'thin' : avg < 30 ? 'tight' : '';
  box.innerHTML = S.steps.map((s, i) => `<button data-i="${i}" tabindex="${i === S.sel ? 0 : -1}" style="flex-grow:${(1 + Math.sqrt(stepParts(s).length)).toFixed(2)}" title="Шаг ${i + 1}: ${esc(shortTitle(s))}" class="${i < S.sel ? 'done' : i === S.sel ? 'cur' : ''}${bad.has(i) ? ` flag ${bad.get(i)}` : ''}">${avg < 30 ? '' : i + 1}</button>`).join('');
  $('#count').textContent = `${S.sel + 1} из ${S.steps.length}`;
}
new ResizeObserver(() => { if (S.project) drawStrip(); }).observe($('#segs'));
const seg = (e) => document.elementFromPoint(e.clientX, e.clientY)?.closest('#segs button');
$('#segs').addEventListener('pointerdown', (e) => { const b = seg(e); if (b && e.button === 0) select(+b.dataset.i); });
$('#segs').addEventListener('pointermove', (e) => { if (e.buttons === 1) { const b = seg(e); if (b && +b.dataset.i !== S.sel) select(+b.dataset.i); } }); // вести мышью = листать
$('#segs').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b && !e.detail) select(+b.dataset.i); });

// ---------- проблемы ----------
function drawIssues() {
  const list = issues(), b = $('#issuesBtn'), err = list.filter((x) => x.level === 'err').length, warn = list.length - err;
  b.className = !list.length ? 'ok' : err ? 'err' : 'warn';
  b.innerHTML = list.length ? `${icon('triangle-alert')}${[err && `До публикации исправить: ${err}`, warn && `${err ? 'стоит' : 'Стоит'} проверить: ${warn}`].filter(Boolean).join(', ')}` : `${icon('circle-check')}Черновик без отмеченных проблем`;
  const miss = S.steps.filter((s) => !hintOf(s, 'ru').trim()).length;
  $('#issues').innerHTML = list.map((x) => `<button data-i="${x.i}"><span class="${x.level}">${icon(x.level === 'err' ? 'message-square-warning' : 'triangle-alert')}</span><span>Шаг ${x.i + 1}. ${esc(x.text[0].toUpperCase() + x.text.slice(1))}</span></button>`).join('')
    + (miss ? `<hr><button disabled data-fill>${icon('sparkles')}<span>Написать недостающие подсказки: ${miss}</span></button>` : '');
  if (!list.length) $('#issues').hidden = true;
  $('#stats').textContent = `${nParts(S.project.parts.length)}, ${nSteps(S.steps.length)}`;
  const st = S.project.stats || {};
  $('#stats').title = [`Треугольников: ${(st.triangles ?? 0).toLocaleString('ru')}`, st.timings ? `Расчёт: ${st.timings.totalSec} с` : '', st.interferences?.length ? `Пересечений в CAD: ${st.interferences.length}` : ''].filter(Boolean).join('\n');
}
export const showIssues = () => { closeMenus(); toggleMenu($('#issues'), $('#issuesBtn')); };
$('#issuesBtn').onclick = () => { if (issues().length) toggleMenu($('#issues'), $('#issuesBtn')); };
$('#issues').addEventListener('click', (e) => {
  const b = e.target.closest('button'); if (!b) return;
  if ('fill' in b.dataset) writeHints({ lang: 'ru', onlyMissing: true });
  else { if (S.lang !== 'ru') setLang('ru'); select(+b.dataset.i); }
});

// ---------- вид «как на очках»: текст как в StepText.java ----------
export function drawHud(visible) {
  const h = $('#hud'), s = S.steps[S.sel]; h.hidden = !visible;
  if (!visible || !s) return;
  const fix = [s.tool, ...fasteners(s).map((f) => `${f.name} ×${f.qty}${f.torqueNm != null ? `, ${f.torqueNm.toFixed(1)} Н·м` : ''}`)].filter(Boolean).join('  ·  ');
  h.innerHTML = `<div class="a">Шаг ${S.sel + 1} из ${S.steps.length}</div><div class="b">${esc(hintOf(s) || hintOf(s, 'ru'))}</div>${fix ? `<div class="c">${esc(fix)}</div>` : ''}${s.review && !resolved(s) ? `<div class="d">! Проверить: ${esc(s.review)}</div>` : ''}`;
}

// ---------- связь с состоянием ----------
function showSelected() {
  const i = S.sel;
  $$('#stepList .step').forEach((e) => { const on_ = +e.dataset.i === i; e.classList.toggle('sel', on_); if (on_) { e.setAttribute('aria-current', 'step'); e.scrollIntoView({ block: 'nearest' }); } else e.removeAttribute('aria-current'); });
  $$('#segs button').forEach((b, k) => { b.classList.toggle('done', k < i); b.classList.toggle('cur', k === i); b.tabIndex = k === i ? 0 : -1; });
  $('#count').textContent = `${i + 1} из ${S.steps.length}`;
}
on('project', () => { $('#query').value = ''; onlyIssues = false; pressed($('#onlyIssues'), false); showTab('steps'); drawSteps(); drawParts(); drawDetail(); drawStrip(); drawIssues(); });
on('steps', ({ typing }) => { drawSteps(); drawParts(); drawStrip(); drawIssues(); if (!typing) { drawDetail(); drawTip(); } });
on('select', () => { showSelected(); drawDetail(); drawTip(); });
on('lang', drawDetail);
on('pick', () => {
  $$('#partList .part').forEach((e) => { const p = S.picked.has(e.dataset.pid); e.classList.toggle('picked', p); e.setAttribute('aria-pressed', p); });
  $$('#detail .line').forEach((e) => { const p = e.dataset.pids.split(' ').every((x) => S.picked.has(x)); e.classList.toggle('picked', p); $('.nm', e).setAttribute('aria-pressed', p); });
  drawTip(); drawActs();
});
on('hover', () => {
  $$('.hot').forEach((e) => e.classList.remove('hot'));
  if (!S.hover) return;
  $$('#partList .part').find((e) => e.dataset.pid === S.hover)?.classList.add('hot');
  $$('#detail .line').find((e) => e.dataset.pids.split(' ').includes(S.hover))?.classList.add('hot');
  $(`#stepList [data-i="${stepOfPart(S.hover)}"]`)?.classList.add('hot');
});
for (const id of ['#partList', '#detail']) {
  $(id).addEventListener('pointerover', (e) => hover(e.target.closest('[data-pid]')?.dataset.pid || null));
  $(id).addEventListener('pointerleave', () => hover(null));
}

// ---------- сворачивание панелей ----------
export function togglePane(side, hidden = !$('#work').classList.contains(`no-${side}`)) {
  $('#work').classList.toggle(`no-${side}`, hidden); prefs.set(`no-${side}`, hidden);
  pressed($(`[data-pane=${side}]`), !hidden);
}
for (const side of ['left', 'right']) { togglePane(side, prefs.get(`no-${side}`, false)); $(`[data-pane=${side}]`).onclick = () => togglePane(side); }
export { partList };
