// Stark Studio: веб-редактор шагов сборки. Точка входа: экраны, проект, клавиатура.
//   state.js — данные, отмена, автосохранение;  ops.js — правки шагов;  viewer.js — 3D;
//   panels.js — панели;  hints.js — подсказки;  send.js — очки и экспорт;  home.js — список проектов.
import { $, $$, api, nSteps } from './util.js';
import { S, applyServer, canRedo, canUndo, closeProject, flush, isDirty, on, partLabel, pick, redo, select, setProject, stepOfPart, undo } from './state.js';
import { loadModel, onParts, saveThumb, setMode, setView, view } from './viewer.js';
import { drawHud, togglePane } from './panels.js';
import { ask, closeMenus, guarded, hideToast, icon, pressed, toast, toggleMenu } from './ui.js';
import { initHome, refreshHome, renameProject } from './home.js';
import { askHints } from './hints.js';
import { pollLink } from './send.js';

// ---------- экраны: #p=<id> открывает проект, без него список ----------
function show(home) {
  $('#home').hidden = !home; $('#work').hidden = home;
  document.title = home ? 'Stark Studio' : `${S.project.name} — Stark Studio`;
}
async function openProject(data) {
  play(false);
  if (S.project && S.project.id !== data.id) await flush();
  // сначала модель, потом экран: панели не должны показывать проект, который не открылся
  const prev = S.project;
  setProject(data);
  try { show(false); await loadModel(data.id); } catch (e) { S.project = prev; throw new Error(`Не удалось открыть модель. ${e.message}`); }
  $('#projectName').textContent = data.name;
  if (location.hash !== `#p=${data.id}`) history.pushState(null, '', `#p=${data.id}`);
  saveThumb();
}
let routing = Promise.resolve();
function route() {
  routing = routing.then(async () => {
    const id = /^#p=([\w-]+)$/u.exec(decodeURIComponent(location.hash))?.[1];
    if (id && id === S.project?.id) return show(false);
    closeMenus();
    if (id && await guarded(async () => openProject(await api(`/api/projects/${id}`)), 'Открываю…')) return undefined;
    play(false); hideToast();
    // правки не сохранились: остаёмся в проекте, иначе они пропадут
    if (S.project && !await guarded(closeProject)) { history.replaceState(null, '', `#p=${S.project.id}`); return show(false); }
    if (id) history.replaceState(null, '', '#');
    show(true);
    await pollLink();
    return guarded(refreshHome);
  });
  return routing;
}
addEventListener('hashchange', route); addEventListener('popstate', route);
addEventListener('beforeunload', (e) => { if (S.project && isDirty()) { flush().catch(() => {}); e.preventDefault(); e.returnValue = ''; } });
initHome(openProject);

// ---------- шапка ----------
$('#projectBtn').onclick = () => toggleMenu($('#projectMenu'), $('#projectBtn'));
$('[data-act=home]').onclick = () => { location.hash = ''; };
$('[data-act=rename]').onclick = async () => {
  await guarded(flush);
  const name = await renameProject(S.project);
  if (name) { S.project.name = name; $('#projectName').textContent = name; show(false); }
};
$('#hintsBtn').onclick = askHints;
$('#replanBtn').onclick = async () => {
  if (!await ask({ title: 'Пересчитать шаги из CAD?', text: 'Порядок, названия и подсказки будут построены заново. Ваши правки можно вернуть через Ctrl+Z, пока проект открыт.', ok: 'Пересчитать', danger: true })) return;
  guarded(async () => {
    await flush();
    const ids = S.project.parts.map((p) => p.id).join();
    const data = await api(`/api/projects/${S.project.id}/replan`, { method: 'POST' });
    if (data.parts.map((p) => p.id).join() === ids) { await loadModel(data.id); applyServer(data); select(0); } else await openProject(data);
    toast(`Шаги пересчитаны: ${nSteps(data.steps.length)}`, 'ok', { undo: canUndo() });
  }, 'Считаю порядок сборки…');
};
$('#undoBtn').onclick = () => { hideToast(); undo(); }; $('#redoBtn').onclick = redo;
on('steps project', () => { $('#undoBtn').disabled = !canUndo(); $('#redoBtn').disabled = !canRedo(); });
on('save project', () => {
  const b = $('#saved'), bad = !!S.saveError;
  b.className = bad ? 'err' : ''; b.disabled = !bad;
  b.textContent = bad ? 'Не сохранено. Повторить' : S.saving || isDirty() ? 'Сохраняю…' : 'Все изменения сохранены';
  b.title = bad ? S.saveError.message : '';
});
$('#saved').onclick = () => guarded(flush);

// ---------- 3D ----------
const hud = () => drawHud(view.asGlasses);
$$('[data-view]').forEach((b) => { b.onclick = () => setView(b.dataset.view); });
$('#explode').oninput = (e) => setMode({ explode: +e.target.value });
for (const id of ['autoFocus', 'hideFuture', 'isolate', 'asGlasses']) {
  pressed($(`#${id}`), view[id]);
  $(`#${id}`).onclick = () => { setMode({ [id]: !view[id] }); pressed($(`#${id}`), view[id]); hud(); };
}
on('project steps select lang', hud);
onParts({
  onPick(pid, { add }) {
    if (!pid) { if (!add) pick([]); return; }
    if (add) { pick([pid], 'toggle'); return; }
    pick([]); if (stepOfPart(pid) >= 0) select(stepOfPart(pid));
  },
  onPoint(pid, x, y) {
    const t = $('#tag3d'); t.hidden = !pid; if (!pid) return;
    t.textContent = partLabel(pid) + (stepOfPart(pid) >= 0 ? `, шаг ${stepOfPart(pid) + 1}` : '');
    t.style.left = `${Math.min(x, $('#stage').clientWidth - t.offsetWidth - 24)}px`; t.style.top = `${y}px`;
  },
});

// ---------- проигрывание ----------
let playing = null;
function play(on_) {
  clearInterval(playing); playing = null;
  if (on_) {
    if (S.sel >= S.steps.length - 1) select(0);
    playing = setInterval(() => (S.sel >= S.steps.length - 1 ? play(false) : select(S.sel + 1)), 2600);
  }
  $('#playBtn').innerHTML = icon(playing ? 'pause' : 'play');
  $('#playBtn').setAttribute('aria-label', playing ? 'Пауза' : 'Проиграть сборку');
}
$('#prevBtn').onclick = () => select(S.sel - 1); $('#nextBtn').onclick = () => select(S.sel + 1);
$('#playBtn').onclick = () => play(!playing);

// ---------- клавиатура ----------
document.addEventListener('keydown', (e) => {
  if ($('#work').hidden || $('dialog[open]') || !$('#busy').hidden) return;
  const el = document.activeElement, typing = el?.matches('textarea, select, input:not([type=range])'), mod = e.ctrlKey || e.metaKey;
  if (mod && e.code === 'KeyS') { e.preventDefault(); flush().catch((x) => toast(x.message, 'err')); return; }
  if (typing) { if (e.key === 'Escape') el.blur(); return; } // в полях работают обычные клавиши, в том числе Ctrl+Z
  if (mod && (e.code === 'KeyY' || (e.code === 'KeyZ' && e.shiftKey))) { e.preventDefault(); redo(); return; }
  if (mod && e.code === 'KeyZ') { e.preventDefault(); undo(); return; }
  if (mod || e.altKey) return;
  const go = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
  if (go && el?.type !== 'range') { e.preventDefault(); select(S.sel + go); }
  if (e.code === 'Space' && !el?.matches('button, a')) { e.preventDefault(); play(!playing); }
  if (e.code === 'KeyF') setView('fit');
  if (e.code === 'BracketLeft') togglePane('left');
  if (e.code === 'BracketRight') togglePane('right');
  if (e.key === 'Escape' && S.picked.size) pick([]);
});

route();
