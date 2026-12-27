// Генерация подсказок: для одного шага, для пустых или для всех.
import { api, esc, json, nSteps } from './util.js';
import { S, LANGS, applyServer, flush, hintOf } from './state.js';
import { ask, guarded, toast } from './ui.js';

/** keys — только эти шаги; onlyMissing — написанное не трогать. */
export function writeHints({ lang, keys = null, onlyMissing = false, allowLLM = false }) {
  return guarded(async () => {
    await flush(); // сервер берёт шаги с диска
    const expected = S.project.draftVersion ?? 0, pid = S.project.id;
    const was = keys?.length === 1 ? S.hints[lang]?.[keys[0]] : null;
    const r = await api(`/api/projects/${S.project.id}/hints`, json('POST', { lang, keys, only_missing: onlyMissing, allow_llm: allowLLM, expected_version: S.project.draftVersion ?? 0 }));
    if (S.project?.id !== pid) throw new Error('Подсказки сохранены в исходном проекте. Сейчас открыт другой.');
    if (r.source === 'nothing') { toast(`Все подсказки (${lang}) уже написаны`); return; }
    const touched = new Set(keys || r.project.steps.filter((s) => r.project.hints[lang]?.[s.hintKey] !== S.hints[lang]?.[s.hintKey]).map((s) => s.hintKey));
    applyServer(r.project, expected);
    const llm = r.source === 'llm', mixed = r.source === 'mixed';
    if (was && was === r.project.hints[lang][keys[0]]) { toast(llm || mixed ? 'Предложен тот же текст' : 'Локальный шаблон предложил тот же текст'); return; }
    const failed = mixed ? ' Использованы и внешний ИИ, и локальные шаблоны.' : /LLM недоступен|STARK_LLM/.test(r.source) ? ' LLM недоступна, взят шаблон.' : llm ? '' : ' Локальный шаблон.';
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
        <label class="opt"><input type="radio" name="what" value="all"><span>Все заново<small>Заменит и то, что вы написали сами. Можно отменить через Ctrl+Z</small></span></label>
        <label class="opt"><input type="checkbox" name="allowLLM"><span>Разрешить внешний ИИ только для этого запроса<small>Настроенному провайдеру будут переданы сведения о шагах и деталях. Без разрешения используется локальный шаблон.</small></span></label>`;
      const upd = () => { b.querySelector('#missN').textContent = miss(b.querySelector('[name=lang]:checked').value); };
      b.onchange = upd; upd();
    },
  });
  if (f) await writeHints({ lang: f.get('lang'), onlyMissing: f.get('what') === 'missing', allowLLM: f.has('allowLLM') });
}
