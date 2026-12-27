// Состояние редактора: проект, шаги, отмена, автосохранение. Экранов этот модуль не знает,
// он только сообщает о событиях:
//   project — открыт другой проект;  steps — изменились шаги или подсказки;  select — выбран другой шаг;
//   pick — отмечены детали;  hover — деталь под курсором;  lang — язык подсказок;  save — состояние сохранения.
import { api, json, prefs } from './util.js';

export const LANGS = ['ru', 'kk', 'en'];
export const MAX_HINT = 80;

export const S = {
  project: null,
  steps: [],
  hints: { ru: {}, kk: {}, en: {} },
  sel: 0,
  lang: prefs.get('hintLang', 'ru'),
  picked: new Set(),
  hover: null,
  saving: false,
  saveError: null,
};

const bus = new EventTarget();
export const on = (names, fn) => names.split(' ').forEach((n) => bus.addEventListener(n, (e) => fn(e.detail)));
export const emit = (name, detail) => bus.dispatchEvent(new CustomEvent(name, { detail }));

// ---------- чтение ----------
export const fasteners = (s) => s.fasteners || [];
export const stepParts = (s) => [...s.parts, ...fasteners(s).flatMap((f) => f.partIds)];
export const partPath = (s, pid) => s.partPaths?.[pid] || fasteners(s).map((f) => f.partPaths?.[pid]).find(Boolean) || null;
export const resolved = (s) => Boolean(s.reviewResolution?.reason?.trim() && s.reviewResolution?.reviewer?.trim());
export const hintOf = (s, lang = S.lang) => S.hints[lang]?.[s.hintKey] || '';

export const baseName = (n) => n.replace(/([:#]\d+|_\d+)$/, '').trim(); // как base_name в steps.py
let partById = new Map();
export const part = (pid) => partById.get(pid);
export const partName = (pid) => partById.get(pid)?.name || pid;
/** 'Болт M6:3' → 'Болт M6 №3': чтобы одинаковые детали различались в списке */
export const partLabel = (pid) => partName(pid).replace(/[:#](\d+)$/, ' №$1');
export const isFastener = (pid) => !!part(pid)?.tags?.includes('fastener');

/** ['Кронштейн ×2', 'Корпус'] — как part_list в steps.py */
export function partList(pids) {
  const c = new Map();
  for (const p of pids) { const n = baseName(partName(p)); c.set(n, (c.get(n) || 0) + 1); }
  return [...c].map(([n, k]) => (k > 1 ? `${n} ×${k}` : n));
}
/** Короткое имя шага для списков: без «Установить» и крепежа */
export const shortTitle = (s) => (s.autoTitle === false ? s.title : s.unit ? `Узел: ${s.unit}` : partList(s.parts).join(', '));

let whereMap = null;
/** деталь → [номер шага, крепёж ли она в нём]; пересчитывается только после правок */
export function where() {
  if (!whereMap) {
    whereMap = new Map();
    S.steps.forEach((s, i) => {
      for (const pid of s.parts) whereMap.set(pid, [i, false]);
      for (const f of fasteners(s)) for (const pid of f.partIds) whereMap.set(pid, [i, true]);
    });
  }
  return whereMap;
}
export const stepOfPart = (pid) => where().get(pid)?.[0] ?? -1;

/** Что мешает отправить сборку (err) и на что стоит взглянуть (warn). Правила те же, что в package.validate. */
export function issues() {
  const out = [];
  S.steps.forEach((s, i) => {
    const ru = hintOf(s, 'ru').trim();
    if (!ru) out.push({ i, level: 'err', text: 'Нет подсказки на русском' });
    if (s.review && !resolved(s)) out.push({ i, level: 'warn', block: true, text: s.review });
    if (s.hintStale && ru) out.push({ i, level: 'warn', block: true, text: 'Состав шага изменился, проверьте подсказку' });
    if (ru.length > MAX_HINT) out.push({ i, level: 'warn', text: `Подсказка длиннее ${MAX_HINT} символов` });
  });
  return out;
}

// ---------- выбор ----------
export function select(i) {
  if (!S.steps.length) return;
  S.sel = Math.max(0, Math.min(i, S.steps.length - 1));
  emit('select');
}
export function pick(pids, mode = 'set') {
  if (mode === 'set') S.picked = new Set(pids);
  else for (const p of pids) if (mode === 'add' || !S.picked.has(p)) S.picked.add(p); else S.picked.delete(p);
  emit('pick');
}
export function hover(pid) { if (S.hover !== pid) { S.hover = pid; emit('hover'); } }
export function setLang(lang) { S.lang = lang; prefs.set('hintLang', lang); emit('lang'); }

// ---------- правки и отмена ----------
const undoStack = [], redoStack = [];
const MAX_UNDO = 60;
let lastKey = null, lastAt = 0;
const snap = () => JSON.stringify({ steps: S.steps, hints: S.hints, sel: S.sel });

/** Номера и автоматические названия шагов: так же, как renumber в steps.py. */
export function relabel() {
  S.steps.forEach((s, i) => {
    s.id = `S${String(i + 1).padStart(2, '0')}`;
    if (s.autoTitle !== false || !s.title) {
      s.autoTitle = true;
      s.title = (s.unit ? `Установить узел: ${s.unit}` : `Установить: ${partList(s.parts).join(', ')}`)
        + fasteners(s).map((f) => `, закрепить ${f.name} ×${f.qty}`).join('');
    }
  });
}

/**
 * Любая правка проходит здесь: снимок для отмены, номера шагов, автосохранение.
 * key — правка текста: подряд идущие нажатия в одном поле отменяются вместе.
 */
export function change(fn, key = null) {
  const now = Date.now();
  if (!key || key !== lastKey || now - lastAt > 3000) {
    undoStack.push(snap());
    if (undoStack.length > MAX_UNDO) undoStack.shift();
  }
  lastKey = key; lastAt = now; redoStack.length = 0;
  fn();
  afterChange(!!key);
}

function afterChange(typing) {
  whereMap = null;
  relabel();
  S.sel = Math.max(0, Math.min(S.sel, S.steps.length - 1));
  touch();
  emit('steps', { typing });
}

function travel(from, to) {
  if (!from.length) return;
  to.push(snap());
  const s = JSON.parse(from.pop());
  S.steps = s.steps; S.hints = s.hints; S.sel = s.sel; lastKey = null;
  afterChange(false);
  emit('select');
}
export const undo = () => travel(undoStack, redoStack);
export const redo = () => travel(redoStack, undoStack);
export const canUndo = () => undoStack.length > 0;
export const canRedo = () => redoStack.length > 0;

// ---------- автосохранение ----------
let rev = 0, savedRev = 0, timer = null, chain = Promise.resolve();
export const isDirty = () => rev !== savedRev;

function touch() {
  rev++;
  clearTimeout(timer);
  if (S.saveError?.status !== 409) timer = setTimeout(() => flush().catch(() => {}), 700);
  emit('save');
}

/** Дождаться, пока всё сохранится. Обязательно перед отправкой, экспортом и подсказками: сервер берёт шаги с диска. */
const canRedrawDetail = () => !document.activeElement?.matches('#detail input, #detail textarea');
export function draftCopy() {
  return { ...S.project, steps: structuredClone(S.steps), hints: structuredClone(S.hints), recovery: true };
}
export function flush() {
  clearTimeout(timer);
  chain = chain.catch(() => {}).then(async () => {
    if (!S.project || rev === savedRev) return;
    const project = S.project;
    if (S.saveError?.status === 409) throw S.saveError; // never silently overwrite another editor
    S.saving = true; emit('save');
    try {
      while (project === S.project && rev !== savedRev) {
        const saving = rev;
        const data = await api(`/api/projects/${encodeURIComponent(project.id)}/steps`,
          json('PUT', { steps: S.steps, hints: S.hints, expected_version: project.draftVersion ?? 0 }));
        if (project !== S.project) return;
        savedRev = saving; S.saveError = null; project.draftVersion = data.draftVersion ?? project.draftVersion;
        project.stats = data.stats;
        // The backend may restore a protected flag or invalidate an old sign-off.
        // Never replace in-flight typing with the earlier server snapshot.
        if (saving === rev && data.steps) {
          const byKey = new Map(data.steps.map((s) => [s.hintKey, s]));
          let refresh = false;
          for (const s of S.steps) {
            const accepted = byKey.get(s.hintKey); if (!accepted) continue;
            for (const k of ['review', 'reviewResolution', 'hintStale']) {
              if (JSON.stringify(s[k]) === JSON.stringify(accepted[k])) continue;
              if (accepted[k] === undefined) delete s[k]; else s[k] = accepted[k];
              refresh = true;
            }
          }
          if (refresh) emit('steps', { typing: !canRedrawDetail() });
        }
      }
    } catch (e) {
      const error = Object.assign(new Error(e.status === 409 ? 'Черновик изменён в другом окне. Скачайте свои правки, затем откройте актуальную версию.' : `Не удалось сохранить правки. ${e.message}`), { status: e.status });
      S.saveError = error; clearTimeout(timer);
      if (!e.status || e.status >= 500) timer = setTimeout(() => flush().catch(() => {}), 5000);
      throw error;
    } finally { S.saving = false; emit('save'); }
  });
  return chain;
}

// ---------- проект ----------
function adopt(data) {
  S.project = data;
  S.steps = structuredClone(data.steps);
  S.hints = { ru: {}, kk: {}, en: {}, ...structuredClone(data.hints) };
  partById = new Map(data.parts.map((p) => [p.id, p]));
  whereMap = null;
}

export function setProject(data) {
  adopt(data);
  S.sel = 0; S.picked = new Set(); S.hover = null; S.saveError = null;
  undoStack.length = redoStack.length = 0; lastKey = null;
  clearTimeout(timer); rev = savedRev = 0;
  emit('project');
}

/** Сервер пересчитал шаги или подсказки и уже сохранил их. Предыдущее состояние остаётся в отмене. */
export function applyServer(data, expectedVersion = null) {
  // A back/forward navigation or another save may finish before a slow server
  // transformation. Do not attach its result to a different or newer draft.
  if (S.project?.id !== data.id) throw new Error('Результат сохранён в исходном проекте; открыт другой проект.');
  if (isDirty() || (expectedVersion !== null && (S.project.draftVersion ?? 0) !== expectedVersion)) {
    S.saveError = Object.assign(new Error('Версия изменилась во время расчёта. Скачайте текущие правки перед обновлением.'), {status:409});
    emit('save'); throw S.saveError;
  }
  undoStack.push(snap()); redoStack.length = 0; lastKey = null;
  adopt(data);
  S.sel = Math.max(0, Math.min(S.sel, S.steps.length - 1));
  S.picked = new Set([...S.picked].filter((p) => partById.has(p)));
  savedRev = rev;
  emit('steps', { typing: false }); emit('select'); emit('save');
}

/** Уйти из проекта, не потеряв правки. */
export async function closeProject() {
  await flush();
  S.project = null;
}
