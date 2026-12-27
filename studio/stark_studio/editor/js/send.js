// Передача на очки: по кабелю (USB, adb) и по Wi‑Fi (QR), экспорт файла.
// Порядок и правила отправки проверяет tests/test_editor_ui.py.
import { $, api, esc, json, nSteps, plural } from './util.js';
import { S, flush, issues, on, select } from './state.js';
import { ask, guarded, toast, toggleMenu } from './ui.js';
import { showIssues } from './panels.js';

export const link = { status: null, addr: 0 };
const dlg = $('#linkDlg');
const ago = (s) => (s < 60 ? `${s} с` : s < 3600 ? `${Math.round(s / 60)} мин` : `${Math.round(s / 3600)} ч`);

function renderLink() {
  const st = link.status; if (!st) return;
  const online = st.devices.filter((d) => d.online);
  $('#linkDot').className = 'dot' + (online.length ? ' paired' : st.running ? ' on' : '');
  $('#linkText').textContent = online.length === 1 ? `${online[0].name} на связи` : online.length ? `На связи: ${online.length}` : st.running ? 'Очки не подключены' : 'Подключить очки';
  $('#sendWifiNote').textContent = online.length ? `На связи: ${online.map((d) => d.name).join(', ')}` : st.running ? 'Очки заберут пакет, когда подключатся' : 'Включит передачу по Wi‑Fi';
  $('#linkOff').hidden = st.running; $('#linkOn').hidden = !st.running;
  if (!st.running) return;
  link.addr = Math.max(0, Math.min(link.addr, st.urls.length - 1));
  const sel = $('#linkAddr');
  sel.hidden = st.urls.length < 2;
  if ([...sel.options].map((o) => o.dataset.u).join() !== st.urls.join()) sel.innerHTML = st.urls.map((u, k) => `<option value="${k}" data-u="${esc(u)}">Адрес ${esc(u.replace('http://', ''))}</option>`).join('');
  sel.value = link.addr;
  const qr = `/api/link/qr.svg?i=${link.addr}&k=${encodeURIComponent(st.pairUrls[link.addr])}`;
  if ($('#qrImg').dataset.src !== qr) { $('#qrImg').src = qr; $('#qrImg').dataset.src = qr; }
  $('#pairUrl').textContent = st.pairUrls[link.addr];
  const c = st.current;
  $('#linkCurrent').textContent = c ? `Отправлено: ${c.name}, версия ${c.version}, ${nSteps(c.steps)}, ${c.sentAt.replace('T', ' в ').slice(0, -3)}` : 'Сборку на очки ещё не отправляли.';
  $('#linkDevices').innerHTML = st.devices.map((d) => {
    const got = c && d.version === c.version ? 'загружена последняя версия' : d.version ? `загружена версия ${d.version}` : 'сборка ещё не загружена';
    return `<div class="devrow"><span class="dot ${d.online ? 'paired' : ''}"></span><span>${esc(d.name)}<small>${d.online ? 'На связи' : `Были на связи ${ago(d.secondsAgo)} назад`}, ${got}</small></span></div>`;
  }).join('') || '<div class="devrow"><span class="dot"></span><span>Очки ещё не подключались<small>Появятся здесь сразу после сканирования</small></span></div>';
}

export async function pollLink() {
  if (!legacy && !dlg.open) return;
  try { link.status = await api('/api/link'); renderLink(); } catch { /* сервер перезапускается */ }
}
let legacy = new URLSearchParams(location.search).get('legacy') === '1';
function legacyMode(active) {
  legacy = active; document.querySelectorAll('[data-legacy]').forEach((el) => { el.hidden = !active; });
  $('#legacyBtn span').textContent = active ? 'Скрыть режим очков' : 'Дополнительно: режим очков';
  if (active) pollLink();
}
legacyMode(legacy);
$('#legacyBtn').onclick = () => legacyMode(!legacy);
setInterval(pollLink, 3000);
const linkCall = (path, body) => async () => { link.status = await api(`/api/link/${path}`, body ? json('POST', body) : { method: 'POST' }); renderLink(); };

export function openLink() { pollLink(); if (!dlg.open) dlg.showModal(); }
$('#linkBtn').onclick = openLink;
$('#linkAddr').onchange = (e) => { link.addr = +e.target.value; renderLink(); };
$('#linkStart').onclick = () => guarded(linkCall('start', {}), 'Включаю…');
$('#linkStop').onclick = () => guarded(linkCall('stop'), 'Выключаю…');
$('#linkReset').onclick = async () => {
  if (await ask({ title: 'Сделать новый QR-код?', text: 'Уже подключённые очки потеряют доступ, их нужно будет подключить заново.', ok: 'Сделать новый', danger: true })) guarded(linkCall('reset'), 'Новый код…');
};

// ---------- отправка ----------
const packError = (e) => (e.body?.errors ? new Error(`Не отправлено: ${e.body.errors.join('; ')}`) : e);

/** Опубликовать пакет для очков по Wi‑Fi (включает передачу, если она выключена). */
async function sendWifi() {
  try {
    const r = await api(`/api/projects/${S.project.id}/send`, { method: 'POST' });
    link.status = r.link; renderLink();
    const online = r.link.devices.filter((d) => d.online).length;
    return { warnings: r.warnings, msg: online ? `по Wi‑Fi: версия ${r.sent.version}, очки откроют её через пару секунд` : `по Wi‑Fi: версия ${r.sent.version}, очки заберут её, когда подключатся` };
  } catch (e) { throw packError(e); }
}

/** По кабелю: выбрать очки, если их несколько, и отправить. null — очков на кабеле нет или выбор отменён. */
async function sendUsb(g) {
  const ready = g.devices.filter((d) => d.state === 'device');
  if (!ready.length) return null;
  let { serial } = ready[0];
  if (ready.length > 1) {
    const f = await ask({ title: 'На какие очки отправить?', ok: 'Отправить', fill: (b) => { b.innerHTML = ready.map((d, i) => `<label class="opt"><input type="radio" name="serial" value="${esc(d.serial)}" ${i ? '' : 'checked'}><span>${esc(d.model || d.serial)}<small>${esc(d.serial)}</small></span></label>`).join(''); } });
    if (!f) return null;
    serial = f.get('serial');
  }
  try {
    const r = await api(`/api/projects/${S.project.id}/glasses`, json('POST', { serial })), where = r.model || r.serial;
    return { warnings: r.warnings, msg: (r.opened ? `по кабелю: открыто на ${where}` : `по кабелю: пакет на ${where}, откройте Stark на очках, он подхватит его сам`) + (r.linkPaired ? '. Дальше можно без кабеля' : '') };
  } catch (e) { throw packError(e); }
}

/** Сохранить правки и убедиться, что пакет соберётся. false — есть ошибки, инженер уже на нужном шаге. */
async function ready(what) {
  await flush();
  const bad = issues().filter((x) => x.level === 'err');
  if (!bad.length) return true;
  select(bad[0].i); showIssues();
  toast(`${what}: нет подсказки на русском, ${plural(bad.length, 'шаг', 'шага', 'шагов')}`, 'err');
  return false;
}
const usbProblem = (g) => g.error || (g.devices.length ? 'подтвердите «Разрешить отладку по USB» на очках' : 'по кабелю очков нет');
function report(results) {
  const n = new Set(results.flatMap((r) => r.warnings)).size;
  const text = results.map((r) => r.msg).join('; ');
  toast(`Отправлено ${text}${n ? `. Стоит проверить: ${n}` : ''}`);
}

$('#glassesBtn').onclick = () => guarded(async () => {
  if (!await ready('Не отправлено')) return;
  const [g, st] = await Promise.all([api('/api/glasses'), api('/api/link')]);
  link.status = st; renderLink();
  const out = [];
  // Wi‑Fi первым: очки на кабеле, сопряжённые для Wi‑Fi, получат тот же пакет и не откроют его дважды
  if (st.running) out.push(await sendWifi());
  const r = g.error ? null : await sendUsb(g);
  if (r) out.push(r);
  if (out.length) { report(out); return; }
  openLink();
  toast(`Не отправлено: ${usbProblem(g)}. Подключите кабель или включите Wi‑Fi`, 'err');
}, 'Отправка на очки…');

const wifiOnly = () => guarded(async () => {
  if (!S.project) throw new Error('Сначала откройте проект');
  if (!await ready('Не отправлено')) { dlg.close(); return; }
  report([await sendWifi()]);
}, 'Отправка на очки…');
$('#linkSend').onclick = wifiOnly; $('#sendWifi').onclick = wifiOnly;

$('#sendUsb').onclick = () => guarded(async () => {
  if (!await ready('Не отправлено')) return;
  const g = await api('/api/glasses'), r = g.error ? null : await sendUsb(g);
  if (r) report([r]);
  else if (g.error || !g.devices.some((d) => d.state === 'device')) throw new Error(`Не отправлено: ${usbProblem(g)}`);
}, 'Отправка на очки…');

$('#exportBtn').onclick = () => guarded(async () => {
  if (!await ready('Файл не собран')) return;
  const v = await api(`/api/projects/${S.project.id}/validate`);
  if (v.errors.length) throw new Error(`Файл не собран: ${v.errors.join('; ')}`);
  const a = document.createElement('a');
  a.href = URL.createObjectURL(await api(`/api/projects/${S.project.id}/export`)); a.download = `${S.project.id}.stark`; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  toast(`Файл .stark скачан${v.warnings.length ? `. Стоит проверить: ${v.warnings.length}` : ''}`);
}, 'Упаковка .stark…');

$('#sendMore').onclick = () => toggleMenu($('#sendMenu'), $('#sendMore'), 'right');
on('project', () => { $('#linkSend').hidden = false; });
