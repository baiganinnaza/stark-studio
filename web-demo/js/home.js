// Стартовый экран: список проектов, импорт STEP, переименование и удаление.
import { $, $$, api, esc, icon, json, nParts, nSteps, plural } from './util.js';
import { S } from './state.js';
import { ask, askText, guarded, toast, toggleMenu } from './ui.js';
import { openLink } from './send.js';

let list = [];
let openProject = () => {};

function when(iso) {
  const d = new Date(iso), day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const n = Math.round((day(new Date()) - day(d)) / 864e5), t = d.toLocaleTimeString('ru', { hour: '2-digit', minute: '2-digit' });
  return n === 0 ? `сегодня, ${t}` : n === 1 ? `вчера, ${t}` : d.toLocaleDateString('ru', { day: 'numeric', month: 'long', ...(d.getFullYear() !== new Date().getFullYear() && { year: 'numeric' }) });
}
function readiness(p) {
  if (p.noHint) return ['err', 'message-square-warning', `Нет подсказок: ${plural(p.noHint, 'шаг', 'шага', 'шагов')}`];
  if (p.review) return ['warn', 'triangle-alert', `Проверить: ${plural(p.review, 'шаг', 'шага', 'шагов')}`];
  return ['ok', 'circle-check', 'Черновик без отмеченных проблем'];
}
function draw() {
  const q = $('#projectQuery').value.trim().toLowerCase();
  const rows = list.filter((p) => !q || `${p.name} ${p.sourceFile}`.toLowerCase().includes(q));
  $('#projects').hidden = !list.length; $('#noProjects').hidden = rows.length > 0;
  $('#projectRows').innerHTML = rows.map((p) => {
    const [cls, ic, text] = readiness(p);
    return `<tr data-id="${esc(p.id)}"><td class="c0"><div class="th">${p.thumb ? `<img alt="" loading="lazy" src="/api/projects/${esc(p.id)}/thumb.png?${encodeURIComponent(p.updatedAt)}">` : icon('box')}</div></td>
      <td><a href="#p=${esc(p.id)}">${esc(p.name)}</a><small>${esc(p.sourceFile || '')}</small></td><td>${nParts(p.parts)}, ${nSteps(p.steps)}</td>
      <td><span class="st ${cls}">${icon(ic)}${text}</span></td><td>${when(p.updatedAt)}</td>
      <td class="c5"><button class="btn quiet icon" aria-haspopup="true" aria-label="Действия с проектом ${esc(p.name)}">${icon('ellipsis')}</button></td></tr>`;
  }).join('');
}
export async function refreshHome() { list = await api('/api/projects'); draw(); }
$('#projectQuery').oninput = draw;

let menuFor = null;
$('#projectRows').addEventListener('click', (e) => {
  const tr = e.target.closest('tr'), more = e.target.closest('button');
  if (more) { menuFor = tr.dataset.id; toggleMenu($('#rowMenu'), more, 'right'); } else if (!e.target.closest('a')) location.hash = `p=${tr.dataset.id}`;
});
$$('#rowMenu button').forEach((b) => {
  b.onclick = async () => {
    const p = list.find((x) => x.id === menuFor); if (!p) return;
    if (b.dataset.row === 'rename') { if (await renameProject(p)) guarded(refreshHome); return; }
    if (!await ask({ title: `Удалить «${p.name}»?`, text: 'Удалятся исходный STEP и черновик. Проекты с опубликованными версиями удалить нельзя.', ok: 'Удалить', danger: true })) return;
    guarded(async () => { await api(`/api/projects/${p.id}`, { method: 'DELETE' }); await refreshHome(); toast(`Удалено: ${p.name}`); }, 'Удаляю…');
  };
});
/** Спросить и сохранить новое название. Возвращает его или null. */
export async function renameProject(p) {
  const name = await askText('Название сборки', p.name, 'Переименовать');
  if (!name || name === p.name) return null;
  let okName = null;
  await guarded(async () => {
    const data = await api(`/api/projects/${p.id}`, json('PATCH', { name, expected_version: p.draftVersion ?? null }));
    // Keep the old token if another session edited before this rename; its
    // changed steps have not been loaded and must not be overwritten.
    if (data.draftVersion === (p.draftVersion ?? 0) + 1) p.draftVersion = data.draftVersion;
    okName = data.name;
  });
  return okName;
}

// ---------- импорт ----------
const isStep = (f) => /\.(step|stp)$/i.test(f.name);
async function importFile(f) {
  if (!isStep(f)) { toast(`${f.name}: нужен файл .step или .stp`, 'err'); return; }
  const dlg = $('#importDlg');
  $('#importName').textContent = f.name;
  dlg.returnValue = ''; dlg.showModal();
  await new Promise((r) => dlg.addEventListener('close', r, { once: true }));
  if (dlg.returnValue !== 'ok') return;
  const fd = new FormData(); fd.append('file', f); fd.append('up_axis', $('[name=up]:checked', dlg).value);
  guarded(async () => {
    const data = await api('/api/projects', { method: 'POST', body: fd });
    await openProject(data);
    toast(`Импортировано: ${nParts(data.parts.length)}, ${nSteps(data.steps.length)}.${data.importDiagnostics?.warnings?.length ? " Есть замечания: откройте отчёт об импорте в меню проекта." : ""}`);
  }, 'Разбираю сборку и считаю порядок…');
}
$('#fileBtn').onclick = () => $('#fileInput').click();
$('#fileInput').onchange = (e) => { const f = e.target.files[0]; e.target.value = ''; if (f) importFile(f); };

const hasFile = (e) => e.dataTransfer?.types.includes('Files');
document.addEventListener('dragover', (e) => { if (hasFile(e)) e.preventDefault(); });
document.addEventListener('dragleave', (e) => { if (!e.relatedTarget) $('#drop').classList.remove('over'); });
document.addEventListener('drop', (e) => {
  if (!hasFile(e)) return;
  e.preventDefault(); $('#drop').classList.remove('over'); // иначе браузер откроет файл вместо студии
  if (!$('dialog[open]') && e.dataTransfer.files[0]) importFile(e.dataTransfer.files[0]);
});

$('#sampleBtn').onclick = () => { location.hash='p=opentorque'; };
$('#gearboxBtn').onclick = () => { location.hash='p=gearbox'; };
$('#fileBtn').disabled = true;
document.addEventListener('drop', e => {e.preventDefault(); e.stopImmediatePropagation();},true);
$('#drop').classList.remove('over');
/* Unavailable server import code is not used in this demo. */
const unusedSample = () => {
  const old = list.find((p) => p.sourceFile === 'gearbox_module.step'); // не плодим копии примера
  if (old) location.hash = `p=${old.id}`;
  else guarded(async () => openProject(await api('/api/samples/gearbox', { method: 'POST' })), 'Создаю пример…');
};
$('#home [data-act=link]').onclick = () => { $('#linkSend').hidden = !S.project; openLink(); };

export function initHome(open) { openProject = open; }
