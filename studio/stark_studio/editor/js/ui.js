// Общие части интерфейса: уведомления, ожидание, вопросы, меню.
import { $, $$, icon } from './util.js';
import { undo } from './state.js';

// ---------- уведомления ----------
let toastTimer = null;
/** kind: 'ok' | 'err' | ''. Ошибка не исчезает сама. opts.undo — кнопка «Отменить». */
export function toast(msg, kind = 'ok', opts = {}) {
  const t = $('#toast');
  t.className = kind; t.hidden = false;
  $('#toast use').setAttribute('href', `icons.svg#${kind === 'err' ? 'circle-x' : 'circle-check'}`);
  $('#status').textContent = msg;
  $('#toastUndo').hidden = !opts.undo;
  clearTimeout(toastTimer);
  if (kind !== 'err') toastTimer = setTimeout(() => { t.hidden = true; }, Math.max(4500, msg.length * 70));
  // открытое окно лежит поверх страницы, поэтому уведомление показываем внутри него
  (openDialogs().pop() || document.body).append(t);
}
export const hideToast = () => { $('#toast').hidden = true; };
$('#toastClose').onclick = hideToast;
$('#toastUndo').onclick = () => { hideToast(); undo(); };

const openDialogs = () => $$('dialog[open]');
$$('dialog').forEach((d) => d.addEventListener('close', () => { if (d.contains($('#toast'))) document.body.append($('#toast')); if (d.contains($('#busy'))) document.body.append($('#busy')); }));

// ---------- ожидание ----------
let ticking = null;
function busy(text) {
  const b = $('#busy');
  clearInterval(ticking);
  b.hidden = !text;
  // An overlay only catches pointers. Inert also prevents keyboard input into
  // a focused field while replan/generation/publication is reading the draft.
  for (const screen of ['#work', '#home']) $(screen).inert = Boolean(text);
  if (!text) return;
  (openDialogs().pop() || document.body).append(b);
  const t0 = Date.now();
  const show = () => { const s = Math.round((Date.now() - t0) / 1000); $('#busyText').textContent = text + (s >= 3 ? ` ${s} с` : ''); };
  show(); ticking = setInterval(show, 1000);
}
/** Выполнить действие, показав ожидание; ошибку вывести уведомлением. Возвращает true при успехе. */
export async function guarded(fn, text) {
  if ($('#toast').className === 'err') hideToast(); // прошлая ошибка больше не актуальна
  try { busy(text); await fn(); return true; } catch (e) { console.warn(e); toast(e.message, 'err'); return false; } finally { busy(null); }
}

// ---------- вопросы ----------
/** Спросить подтверждение. fill(body) может добавить поля. Возвращает данные формы или null. */
export function ask({ title, text = '', ok, danger = false, fill = null }) {
  const dlg = $('#askDlg'), body = $('#askBody'), btn = $('#askOk');
  $('#askTitle').textContent = title;
  body.innerHTML = ''; if (text) { const p = document.createElement('p'); p.textContent = text; body.append(p); }
  fill?.(body);
  btn.textContent = ok; btn.classList.toggle('danger', danger);
  dlg.returnValue = ''; dlg.showModal();
  (body.querySelector('input, select') || btn).focus();
  return new Promise((done) => dlg.addEventListener('close', () => done(dlg.returnValue === 'ok' ? new FormData(dlg.querySelector('form')) : null), { once: true }));
}
export async function askText(title, value, ok) {
  const f = await ask({ title, ok, fill: (b) => { b.innerHTML = '<input class="inp" name="v" maxlength="120" required>'; b.firstChild.value = value; b.firstChild.setAttribute('aria-label', title); setTimeout(() => b.firstChild.select()); } });
  return f && f.get('v').trim();
}

// окна закрываются щелчком мимо и кнопкой с крестиком
$$('dialog').forEach((d) => {
  d.addEventListener('pointerdown', (e) => { if (e.target === d) { const r = d.getBoundingClientRect(); if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) d.close(); } });
  $$('[data-close]', d).forEach((b) => { b.onclick = () => d.close(); });
});

// ---------- меню ----------
let opener = null;
export function closeMenus() { $$('.pop').forEach((p) => { p.hidden = true; }); opener = null; }
/** Открыть меню у кнопки (или закрыть, если оно уже открыто у неё). */
export function toggleMenu(pop, btn, align = 'left') {
  const same = !pop.hidden && opener === btn;
  closeMenus();
  if (same) return;
  pop.hidden = false; opener = btn;
  const b = btn.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight;
  pop.style.left = `${Math.max(8, Math.min(align === 'right' ? b.right - w : b.left, innerWidth - w - 8))}px`;
  pop.style.top = `${b.bottom + h + 8 > innerHeight ? Math.max(8, b.top - h - 4) : b.bottom + 4}px`;
}
document.addEventListener('click', (e) => {
  if (e.target.closest('.pop button')) closeMenus();
  else if (!e.target.closest('.pop, [aria-haspopup]')) closeMenus();
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && opener) { const b = opener; closeMenus(); b.focus(); } });

/** Кнопка-переключатель с aria-pressed. */
export function pressed(btn, value) { btn.setAttribute('aria-pressed', value); btn.classList.toggle('on', value); }
export { icon };
