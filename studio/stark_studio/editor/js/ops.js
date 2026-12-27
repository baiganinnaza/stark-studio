// Правки шагов: порядок, перенос деталей, разделение, объединение.
// Главное правило формата .stark: каждая деталь стоит ровно в одном шаге, и шагов без деталей нет.
import { S, LANGS, change, fasteners, hintOf, isFastener, partList, partName, baseName, stepParts } from './state.js';

/** Подсказка по шаблону, как template_hint в hints.py. По ней видно, писал ли подсказку человек или LLM. */
const WORDS = { ru: ['Установите', 'закрепите'], kk: ['Орнатыңыз', 'бекітіңіз:'], en: ['Place', 'fasten'] };
export function templateHint(s, lang) {
  const [put, fix] = WORDS[lang];
  let t = `${put}: ${s.unit || partList(s.parts).join(', ')}`;
  if (fasteners(s).length) t += `; ${fix} ` + fasteners(s).map((f) => `${f.name} ×${f.qty}`).join(', ');
  if (s.tool) t += ` (${s.tool})`;
  return t.slice(0, 80);
}

function newHintKey() {
  const used = new Set(S.steps.map((s) => s.hintKey));
  let n = 1;
  while (used.has(`H${String(n).padStart(3, '0')}`)) n++;
  return `H${String(n).padStart(3, '0')}`;
}

/**
 * Выполнить правку состава шагов и привести подсказки в порядок: шаблонные переписать под новый состав,
 * а написанные вручную или LLM не трогать и попросить проверить.
 */
function recompose(fn) {
  change(() => {
    const before = new Map(S.steps.map((s) => [s, {
      parts: stepParts(s).sort().join(),
      auto: LANGS.filter((l) => hintOf(s, l) && hintOf(s, l) === templateHint(s, l)),
    }]));
    const langs = ['ru', ...LANGS.filter((l) => l !== 'ru' && S.steps.some((s) => hintOf(s, l)))];
    fn();
    S.steps = S.steps.filter((s) => stepParts(s).length);
    for (const s of S.steps) {
      const b = before.get(s);
      if (b && b.parts === stepParts(s).sort().join()) continue;
      tidy(s);
      delete s.reviewResolution;
      if (!b) for (const l of langs) S.hints[l][s.hintKey] = templateHint(s, l);
      else {
        for (const l of b.auto) S.hints[l][s.hintKey] = templateHint(s, l);
        if (hintOf(s, 'ru') && !b.auto.includes('ru')) s.hintStale = true;
      }
    }
  });
}

/** Привести поля шага к его новому составу. */
function tidy(s) {
  s.fasteners = fasteners(s).filter((f) => f.partIds.length);
  for (const f of s.fasteners) f.qty = f.partIds.length;
  if (!s.parts.length) { // остался один крепёж: он и есть то, что ставят на этом шаге
    s.parts = s.fasteners.flatMap((f) => f.partIds);
    s.partPaths = Object.assign({}, ...s.fasteners.map((f) => f.partPaths));
    s.fasteners = [];
  }
  const all = stepParts(s);
  s.insertPath = s.partPaths?.[s.parts[0]] || null;
  if (!all.includes(s.camera?.focus)) s.camera = { explode: 0, ...s.camera, focus: s.parts[0] };
  if (s.unit) s.unit = s.parts.length > 1 ? [...new Set(s.parts.map((p) => baseName(partName(p))))].join(' + ') : undefined;
}

/** Вынуть детали из их шагов. Возвращает детали вместе с путём установки и моментом затяжки. */
function take(pids) {
  const want = new Set(pids), out = [];
  for (const s of S.steps) {
    for (const pid of s.parts) if (want.has(pid)) { out.push({ pid, path: s.partPaths?.[pid] ?? null, torque: null }); delete s.partPaths?.[pid]; }
    s.parts = s.parts.filter((p) => !want.has(p));
    for (const f of fasteners(s)) {
      for (const pid of f.partIds) if (want.has(pid)) { out.push({ pid, path: f.partPaths?.[pid] ?? null, torque: f.torqueNm ?? null, held: true }); delete f.partPaths?.[pid]; }
      f.partIds = f.partIds.filter((p) => !want.has(p));
    }
  }
  return out;
}

function put(s, items) {
  const plain = items.filter((x) => !(x.held || isFastener(x.pid)));
  s.partPaths ||= {}; s.fasteners ||= [];
  if (s.parts.length && s.parts.every(isFastener)) { // шаг из одного крепежа: к деталям он становится крепежом шага
    const own = s.parts.map((pid) => ({ pid, path: s.partPaths[pid] ?? null, torque: null, held: true }));
    if (!plain.length && new Set([...own, ...items].map((x) => baseName(partName(x.pid)))).size === 1) {
      for (const x of items) { s.parts.push(x.pid); s.partPaths[x.pid] = x.path; } // те же болты: просто больше штук
      return;
    }
    if (plain.length) { s.parts = []; s.partPaths = {}; items = [...own, ...items]; }
  }
  for (const x of plain) { s.parts.push(x.pid); s.partPaths[x.pid] = x.path; }
  for (const x of items) {
    if (plain.includes(x)) continue;
    const name = baseName(partName(x.pid));
    let f = s.fasteners.find((g) => g.name === name && (g.torqueNm == null || x.torque == null || g.torqueNm === x.torque));
    if (!f) s.fasteners.push(f = { partIds: [], name, qty: 0, torqueNm: null, partPaths: {} });
    f.partIds.push(x.pid); (f.partPaths ||= {})[x.pid] = x.path; f.torqueNm ??= x.torque;
  }
}

/** Перенести детали в шаг to. */
export function moveParts(pids, to) {
  const target = S.steps[to];
  const moving = pids.filter((p) => !stepParts(target).includes(p));
  if (!moving.length) return false;
  recompose(() => { put(target, take(moving)); S.sel = S.steps.filter((s) => stepParts(s).length).indexOf(target); });
  return true;
}

/** Вынести детали в новый шаг сразу после текущего. */
export function partsToNewStep(pids) {
  const after = S.steps[S.sel];
  recompose(() => {
    const s = { parts: [], fasteners: [], insertPath: null, partPaths: {}, tool: '', checks: [], camera: null, review: null, title: '', autoTitle: true, hintKey: newHintKey() };
    put(s, take(pids));
    S.steps.splice(S.steps.indexOf(after) + 1, 0, s);
    S.sel = S.steps.filter((x) => stepParts(x).length).indexOf(s);
  });
}

/** Влить шаг from в шаг to вместе с проверками, инструментом и пометкой. */
export function mergeSteps(from, to) {
  const a = S.steps[to], b = S.steps[from];
  recompose(() => {
    a.checks = [...new Set([...(a.checks || []), ...(b.checks || [])])];
    a.tool = [...new Set([a.tool, b.tool].filter(Boolean))].join(', ');
    a.review = [...new Set([a.review, b.review].filter(Boolean))].join('; ') || null;
    put(a, take(stepParts(b)));
    S.sel = S.steps.filter((s) => s !== b).indexOf(a);
  });
}
/** Удалить шаг: его детали переходят в соседний, чтобы ничего не потерялось. */
export const deleteStep = (i) => mergeSteps(i, i > 0 ? i - 1 : 1);

export function moveStep(from, to) {
  if (from === to || !S.steps[from] || !S.steps[to]) return;
  change(() => {
    const [s] = S.steps.splice(from, 1); S.steps.splice(to, 0, s); S.sel = to;
    for (const step of S.steps.slice(Math.min(from, to), Math.max(from, to) + 1)) delete step.reviewResolution;
  });
}

/** Waypoints entered in scene axes (Y up) in millimetres. Stored path is in metres,
 * ends at the installed position, and never claims a collision check. */
export function manualPath(text) {
  const lines = text.trim().split(/\r?\n/);
  if (!text.trim() || lines.length > 64) throw new Error('Укажите от 1 до 64 промежуточных точек.');
  const path = lines.map((line) => {
    const xyz = line.trim().split(/\s+/);
    if (xyz.length !== 3 || !xyz.every((n) => /^[+-]?(?:\d+(?:[.,]\d+)?|[.,]\d+)$/.test(n)))
      throw new Error('Каждая строка: три числа X Y Z в миллиметрах через пробел.');
    const p = xyz.map((n) => Number(n.replace(',', '.')) / 1000);
    if (p.some((n) => !Number.isFinite(n) || Math.abs(n) > 10000)) throw new Error('Координата вне допустимого диапазона.');
    return p;
  });
  if (!path.some((p) => p.some((n) => n !== 0))) throw new Error('Укажите начальное смещение от собранного положения.');
  if (path.at(-1).some((n) => n !== 0)) path.push([0, 0, 0]);
  return path;
}
export function setManualPath(s, pid, path) {
  const group = s.parts.includes(pid) ? s : fasteners(s).find((f) => f.partIds.includes(pid));
  if (!group) throw new Error('Детали больше нет в шаге.');
  change(() => {
    (group.partPaths ||= {})[pid] = path;
    if (pid === s.parts[0]) s.insertPath = path;
    const note = 'Траектория изменена вручную; проверьте последовательность и зазоры.';
    if (!String(s.review || '').includes(note)) s.review = [s.review, note].filter(Boolean).join('; ');
    delete s.reviewResolution;
  });
}
