// Мелкие общие функции: DOM, запросы к серверу, слова.

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

export const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
export const icon = (name) => `<svg class="i" aria-hidden="true"><use href="icons.svg#${name}"/></svg>`;

export async function api(path, opts = {}) {
  let r;
  try { r = await fetch(path, opts); } catch { throw new Error('Studio не отвечает. Проверьте, что программа запущена'); }
  const ct = r.headers.get('content-type') || '';
  const body = ct.includes('json') ? await r.json() : await r.blob();
  if (!r.ok) {
    const info = body.detail ?? body.errors;
    const msg = Array.isArray(info) ? info.map((v) => typeof v === 'string' ? v : v.msg || v.message || 'Некорректные данные').join('; ')
      : typeof info === 'string' ? info : info?.errors?.join('; ') || r.statusText;
    throw Object.assign(new Error(msg), { body, status: r.status });
  }
  return body;
}
export const json = (method, data) => ({ method, headers: { 'content-type': 'application/json' }, body: JSON.stringify(data) });

/** plural(5, 'шаг', 'шага', 'шагов') → '5 шагов' */
export function plural(n, one, few, many) {
  const a = n % 10, b = n % 100;
  return `${n} ${a === 1 && b !== 11 ? one : a >= 2 && a <= 4 && (b < 12 || b > 14) ? few : many}`;
}
export const nSteps = (n) => plural(n, 'шаг', 'шага', 'шагов');
export const nParts = (n) => plural(n, 'деталь', 'детали', 'деталей');

// настройки этого браузера; в приватном режиме хранилища может не быть
export const prefs = {
  get(key, def = null) { try { return JSON.parse(localStorage.getItem('stark.' + key)) ?? def; } catch { return def; } },
  set(key, v) { try { localStorage.setItem('stark.' + key, JSON.stringify(v)); } catch { /* не сохранится, и ладно */ } },
};

export const calmMotion = matchMedia('(prefers-reduced-motion: reduce)');
