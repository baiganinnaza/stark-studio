// Stark Studio: веб-редактор шагов сборки. Точка входа: экраны, проект, клавиатура.
//   state.js — данные, отмена, автосохранение;  ops.js — правки шагов;  viewer.js — 3D;
//   panels.js — панели;  hints.js — подсказки;  send.js — очки и экспорт;  home.js — список проектов.
import { $, $$, api, esc, json, nSteps } from './util.js';
import { S, applyServer, canRedo, canUndo, closeProject, draftCopy, flush, issues, isDirty, on, partLabel, pick, redo, select, setProject, stepOfPart, undo } from './state.js';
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
  try { await loadModel(data.id, data.parts); } catch (e) { throw new Error(`Не удалось открыть модель. ${e.message}`); }
  setProject(data); show(false);
  $('#projectName').textContent = data.name;
  if (location.hash !== `#p=${data.id}`) history.pushState(null, '', `#p=${data.id}`);
  saveThumb();
}
let routing = Promise.resolve();
function route() {
  routing = routing.catch(() => {}).then(async () => {
    const id = /^#p=([\w-]+)$/u.exec(location.hash)?.[1];
    if (id && id === S.project?.id) return show(false);
    closeMenus();
    if (id) {
      if (await guarded(async () => openProject(await api(`/api/projects/${id}`)), 'Открываю…')) return;
      history.replaceState(null, '', S.project ? `#p=${S.project.id}` : '#');
      show(!S.project); if (!S.project) await refreshHome().catch(() => {});
      return; // keep the error message and the previous editable state
    }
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
  if (!await guarded(flush)) return;
  const name = await renameProject(S.project);
  if (name) { S.project.name = name; $('#projectName').textContent = name; show(false); }
};
$('#hintsBtn').onclick = askHints;
$('#replanBtn').onclick = async () => {
  if (!await ask({ title: 'Пересчитать шаги из CAD?', text: 'Порядок, названия и подсказки будут построены заново. Ваши правки можно вернуть через Ctrl+Z, пока проект открыт.', ok: 'Пересчитать', danger: true })) return;
  guarded(async () => {
    await flush();
    const expected = S.project.draftVersion ?? 0;
    const ids = S.project.parts.map((p) => p.id).join();
    const data = await api(`/api/projects/${S.project.id}/replan?expected_version=${S.project.draftVersion ?? 0}`, { method: 'POST' });
    if (S.project?.id !== data.id) throw new Error('Пересчитан исходный проект. Сейчас открыт другой.');
    if (data.parts.map((p) => p.id).join() === ids) { await loadModel(data.id); applyServer(data, expected); select(0); }
    else { if (isDirty() || (S.project.draftVersion ?? 0) !== expected) throw new Error('Во время расчёта черновик изменился. Сохраните свои правки перед обновлением.'); await openProject(data); }
    toast(`Шаги пересчитаны: ${nSteps(data.steps.length)}`, 'ok', { undo: canUndo() });
  }, 'Считаю порядок сборки…');
};
$('#undoBtn').onclick = () => { hideToast(); undo(); }; $('#redoBtn').onclick = redo;
on('steps project', () => { $('#undoBtn').disabled = !canUndo(); $('#redoBtn').disabled = !canRedo(); });
on('save project', () => {
  const b = $('#saved'), bad = !!S.saveError;
  b.className = bad ? 'err' : ''; b.disabled = false;
  b.textContent = S.saveError?.status === 409 ? 'Конфликт версий' : bad ? 'Не сохранено. Повторить' : S.saving || isDirty() ? 'Сохраняю…' : 'Все изменения сохранены';
  b.title = bad ? S.saveError.message : 'Проверить состояние сохранения черновика';
});
$('#saved').onclick = () => {
  if (S.saveError?.status !== 409) return guarded(async () => { await flush(); toast('Все изменения сохранены'); });
  return guarded(async () => {
    const copy = draftCopy(), a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([JSON.stringify(copy, null, 2)], { type: 'application/json' }));
    a.download = `${copy.id}-unsaved-draft.json`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    if (!await ask({ title: 'Открыть серверную версию?', text: 'Локальные правки выгружены в JSON. Убедитесь, что файл скачан. Если продолжить, редактор заменит локальный черновик версией с сервера. Отмена оставит правки в окне.', ok: 'Загрузить версию сервера', danger: true })) return;
    const fresh = await api(`/api/projects/${encodeURIComponent(copy.id)}`);
    await openProject(fresh);
  });
};

// ---------- выпуск инструкции ----------
const baseURL = (id) => `/api/projects/${encodeURIComponent(id)}`;
function displayRevision(row, pid) {
  const rev = String(row.revision), encoded = encodeURIComponent(rev), href = `${baseURL(pid)}/revisions/${encoded}`;
  const url = `/player.html?project=${encodeURIComponent(pid)}&revision=${encoded}`;
  const ts = new Date(row.createdAt);
  return `<article class="revision"><div><strong>${esc(row.label)}</strong><small>${esc(rev)} · ${esc(row.approvedBy)} · ${Number.isNaN(ts.getTime()) ? esc(row.createdAt) : esc(ts.toLocaleString('ru'))}</small></div>
    <nav aria-label="Файлы версии ${esc(rev)}"><a class="btn main" target="_blank" rel="noopener" href="${esc(url)}">Открыть инструкцию</a>
    <a class="btn" href="${esc(href)}/pdf" download>PDF</a><a class="btn" href="${esc(href)}/export" download>.stark</a><a class="btn" href="${esc(href)}" download="${esc(pid)}-${esc(rev)}.json">JSON</a></nav></article>`;
}
async function showHistory(justPublished = null) {
  const dialog = $('#historyDlg'), pid = S.project.id, list = $('#revisionList');
  list.replaceChildren(); if (!dialog.open) dialog.showModal();
  const notify = document.createElement('p'); notify.textContent = justPublished ? `Опубликовано: ${justPublished.label}` : 'Загружаю версии…'; list.append(notify);
  try {
    const rows = await api(`${baseURL(pid)}/revisions`); if (S.project?.id !== pid) return;
    const rest = rows.filter((r) => r.revision !== justPublished?.revision).sort((a, b) => String(b.createdAt).localeCompare(String(a.createdAt)));
    list.innerHTML = (justPublished ? '<p class="ok">Инструкция опубликована. Черновик можно редактировать дальше.</p>' : '') +
      (justPublished ? [justPublished, ...rest] : rest).map((r) => displayRevision(r, pid)).join('') || '<p>Версий пока нет. Проверьте черновик, затем нажмите «Опубликовать».</p>';
  } catch (e) {
    list.innerHTML = (justPublished ? displayRevision(justPublished, pid) : '') + `<p role="alert">Не удалось загрузить историю: ${esc(e.message)}</p>`;
  }
}
$('#historyBtn').onclick = () => showHistory();
$('#draftPdfBtn').onclick = () => {
  const pid = S.project.id;
  closeMenus();
  return guarded(async () => {
    await flush();
    if (S.project?.id !== pid) throw new Error('Открыт другой проект');
    const version = S.project.draftVersion ?? 0;
    const blob = await api(`${baseURL(pid)}/draft.pdf?expected_version=${version}`);
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = `${pid}-DRAFT.pdf`;
    a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    toast('PDF-черновик скачан. Не является утверждённой инструкцией.');
  }, 'Создаю PDF-черновик…');
};
$('#publishBtn').onclick = async () => {
  const pid = S.project.id;
  if (!await guarded(flush)) return;
  const blockers = issues().filter((x) => x.level === 'err' || x.block);
  if (blockers.length) {
    togglePane('right', false); select(blockers[0].i);
    toast(`Публикация заблокирована. Шаг ${blockers[0].i + 1}: ${blockers[0].text}`, 'err'); return;
  }
  const f = await ask({ title: 'Опубликовать инструкцию', text: 'Будет сохранена отдельная неизменяемая версия для оператора. Это не проверка безопасности со стороны Studio.', ok: 'Утвердить и опубликовать', fill: (b) => {
    b.insertAdjacentHTML('beforeend', '<label class="field">Название версии<input class="inp" name="label" maxlength="120" required placeholder="Например, Редакция 1"></label><label class="field">Утвердил(а)<input required maxlength="120" class="inp" name="approved_by" autocomplete="off" placeholder="Имя технолога"></label>');
  } });
  if (!f || S.project?.id !== pid) return;
  let published = null;
  const ok = await guarded(async () => {
    await flush();
    const label = f.get('label').trim(), approved_by = f.get('approved_by').trim();
    if (!approved_by || !label) throw new Error('Нужны название версии и имя утвердившего.');
    published = await api(`${baseURL(pid)}/publish`, json('POST', { label, approved_by, expected_version: S.project.draftVersion ?? 0 }));
  }, 'Публикую проверенную версию…');
  if (ok && S.project?.id === pid) await showHistory(published);
};
$('#diagnosticsBtn').onclick = () => {
  const project = S.project, info = project.importDiagnostics || project.stats?.importDiagnostics;
  const warnings = Array.isArray(info?.warnings) ? info.warnings : [];
  $('#reportBody').innerHTML = `<p><strong>${esc(project.sourceFile || project.name)}</strong></p><p>Деталей: ${project.parts.length} · Шагов: ${project.steps.length}</p>` +
    (info ? `<p>Единицы координат: ${esc(info.coordinateUnit || 'не указаны')} · Экземпляров: ${esc(info.instances ?? '—')} · Уникальных форм: ${esc(info.uniqueShapes ?? '—')}</p>` + (warnings.length ? `<h3>Замечания</h3><ul>${warnings.map((w) => `<li>${esc(typeof w === 'string' ? w : w.message || w.code)}</li>`).join('')}</ul>` : '<p>Импортёр не сообщил о замечаниях.</p>') : '<p>Для этого проекта отчёт импортёра отсутствует.</p>');
  $('#reportDlg').showModal();
};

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
