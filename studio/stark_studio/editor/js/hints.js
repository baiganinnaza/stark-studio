// Генерация подсказок: для одного шага, для пустых или для всех.
import { api, esc, json, nSteps } from './util.js';
import { S, LANGS, applyServer, flush, hintOf } from './state.js';
import { ask, guarded, toast } from './ui.js';

/** keys — только эти шаги; onlyMissing — написанное не трогать. */
export function writeHints({ lang, keys = null, onlyMissing = false }) {
  return guarded(async () => {
    await flush(); // сервер берёт шаги с диска
    const was = keys?.length === 1 ? S.hints[lang]?.[keys[0]] : null;
    const r = await api(`/api/projects/${S.project.id}/hints`, json('POST', { lang, keys, only_missing: onlyMissing }));
    if (r.source === 'nothing') { toast(`Все подсказки (${lang}) уже написаны`); return; }
    const touched = new Set(keys || r.project.steps.filter((s) => r.project.hints[lang]?.[s.hintKey] !== S.hints[lang]?.[s.hintKey]).map((s) => s.hintKey));
    if (lang === 'ru') for (const s of r.project.steps) if (touched.has(s.hintKey)) delete s.hintStale;
    applyServer(r.project);
    const llm = r.source === 'llm';
    if (was && was === r.project.hints[lang][keys[0]]) { toast(llm ? 'Модель предложила тот же текст' : 'Без ключа LLM подсказка пишется по шаблону, она уже такая'); return; }
    const failed = /LLM недоступен|STARK_LLM/.test(r.source) ? ' LLM недоступна, взят шаблон.' : llm ? '' : ' По шаблону: ключ LLM не задан.';
    toast((keys ? 'Подсказка написана.' : `Подсказки (${lang}) написаны: ${nSteps(touched.size)}.`) + failed, 'ok', { undo: true });
  }, keys ? 'Пишу подсказку…' : 'Пишу подсказки…');
}

/** Окно «Написать подсказки»: язык и что делать с уже написанными. */
export async function askHints() {
  const miss = (l) => S.steps.filter((s) => !hintOf(s, l).trim()).length;
  const f = await ask({
    title: 'Написать подсказки', ok: 'Написать',
    fill: (b) => {
      b.innerHTML = `<fieldset class="axis"><legend>Язык</legend>${LANGS.map((l) => `<label><input type="radio" name="lang" value="${l}" ${l === S.lang ? 'checked' : ''}><span>${esc(l)}</span></label>`).join('')}</fieldset>
        <label class="opt"><input type="radio" name="what" value="missing" checked><span>Только недостающие <b id="missN"></b><small>Написанное останется как есть</small></span></label>
        <label class="opt"><input type="radio" name="what" value="all"><span>Все заново<small>Заменит и то, что вы написали сами. Можно отменить через Ctrl+Z</small></span></label>`;
      const upd = () => { b.querySelector('#missN').textContent = miss(b.querySelector('[name=lang]:checked').value); };
      b.addEventListener('change', upd); upd();
    },
  });
  if (f) await writeHints({ lang: f.get('lang'), onlyMissing: f.get('what') === 'missing' });
}
