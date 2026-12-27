"""Короткие подсказки к шагам (≤80 символов): локальный шаблон по умолчанию, LLM только при явном согласии.

Провайдеры LLM: Anthropic (Claude API) и OpenRouter (OpenAI-совместимый API, через него
доступны модели разных поставщиков). Выбор: `STARK_LLM_PROVIDER`, иначе по заданному ключу.

При согласии в LLM уходят названия деталей/узла, крепёж, инструмент и проверки шага. Геометрия и
сам CAD-файл компьютер не покидают (NDA).
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

from .steps import part_list

MAX_LEN = 80
LANGS = ("ru", "kk", "en")
PROVIDERS = ("anthropic", "openrouter")
DEFAULT_MODELS = {"anthropic": "claude-opus-5-6", "openrouter": "anthropic/claude-opus-5.6"}
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


def llm_provider() -> str | None:
    """Какой провайдер LLM использовать: из `STARK_LLM_PROVIDER` или по заданному ключу API."""
    p = os.environ.get("STARK_LLM_PROVIDER", "").strip().lower()
    if p:
        if p not in PROVIDERS:
            raise ValueError(f"STARK_LLM_PROVIDER={p!r}: допустимо {', '.join(PROVIDERS)}")
        return p
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return "anthropic"
    if os.environ.get("OPENROUTER_API_KEY"):
        return "openrouter"
    return None


def llm_model(provider: str) -> str:
    return os.environ.get("STARK_LLM_MODEL") or DEFAULT_MODELS[provider]


def template_hint(step: dict, names: dict[str, str], lang: str = "ru") -> str:
    # подсборка целиком: называем узел, а не его детали
    n = step.get("unit") or ", ".join(part_list(step["parts"], names))
    fast = step.get("fasteners", [])
    if lang == "en":
        t = f"Place: {n}"
        if fast:
            t += "; fasten " + ", ".join(f"{f['name']} ×{f['qty']}" for f in fast)
    elif lang == "kk":
        t = f"Орнатыңыз: {n}"
        if fast:
            t += "; бекітіңіз: " + ", ".join(f"{f['name']} ×{f['qty']}" for f in fast)
    else:
        t = f"Установите: {n}"
        if fast:
            t += "; закрепите " + ", ".join(f"{f['name']} ×{f['qty']}" for f in fast)
    if step.get("tool"):
        t += f" ({step['tool']})"
    if len(t) <= MAX_LEN:
        return t
    # Never truncate a quantity, thread designation or tool size mid-field.
    return {"en": "Use the parts list, tools and checks shown for this step.",
            "kk": "Осы қадамның бөлшектер тізімін, құралдары мен тексерулерін қараңыз."}.get(
                lang, "Сверьтесь с перечнем деталей, инструментом и проверками этого шага.")


LLM_CHUNK = 40      # шагов в одном запросе: 300 шагов в одном ответе не влезают в max_tokens, JSON обрывался
LLM_WORKERS = 4


NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")
# Torque must come from the torque field, never a coincidental number in a part name.
TORQUE_UNIT = r"(?:[НHn]\s*[·⋅*×.\-]?\s*[мm]|ньютон[а-я]*[ -]*метр[а-я]*|newton[ -]*met(?:er|re)s?)"
TORQUE_RE = re.compile(r"(?<![-−.,\d])(\d+(?:[.,]\d+)?)\s*" + TORQUE_UNIT + r"(?!\w)", re.I)
TORQUE_WORD = re.compile(TORQUE_UNIT + r"(?!\w)|момент(?:ом|у|а)?\s+затяжки|torque|айналдыру момент", re.I)


def grounded(hint: str, facts: dict) -> bool:
    """Reject unknown numbers; only explicit, unambiguous torque data may justify a torque.

    A filter, not certification: instructions still require human review before publication.
    """
    if not hint.strip() or len(hint) > MAX_LEN or any(ord(c) < 32 for c in hint):
        return False
    if TORQUE_WORD.search(hint):
        records = facts.get("fasteners") or []
        values = [f.get("torqueNm") for f in records]
        if not values or any(type(x) not in (int, float) or not 0 < x < float("inf") for x in values):
            return False
        numbers = [float(x.replace(",", ".")) for x in TORQUE_RE.findall(hint)]
        if len(set(values)) != 1 or not numbers or any(x != values[0] for x in numbers):
            return False
        # Every torque unit must be attached to a recognised positive value.
        if re.search(TORQUE_UNIT + r"(?!\w)", TORQUE_RE.sub("", hint), re.I):
            return False
    known_text = json.dumps({k: v for k, v in facts.items() if k != "key"}, ensure_ascii=False)
    known = {float(x.replace(",", ".")) for x in NUMBER_RE.findall(known_text)}
    return all(float(x.replace(",", ".")) in known for x in NUMBER_RE.findall(hint))


def _llm_payload(product: str, steps: list[dict], names: dict[str, str]) -> list[dict]:
    out = []
    for st in steps:
        out.append({
            "key": st["hintKey"],
            "parts": part_list(st["parts"], names),
            **({"assembly": st["unit"]} if st.get("unit") else {}),  # ставится целым узлом
            "fasteners": [{"name": f["name"], "qty": f["qty"], "torqueNm": f.get("torqueNm")} for f in st.get("fasteners", [])],
            "tool": st.get("tool") or None,
            "checks": st.get("checks") or [],
        })
    return out


LANG_NAMES = {"ru": "русском", "kk": "казахском", "en": "английском"}


def _ask_anthropic(prompt: str) -> str:
    import anthropic

    client = anthropic.Anthropic()
    kwargs = dict(
        model=llm_model("anthropic"),
        max_tokens=8000,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": prompt}],
    )
    try:
        resp = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
    except (TypeError, anthropic.BadRequestError):
        resp = client.messages.create(**kwargs)
    if resp.stop_reason == "refusal":
        raise RuntimeError("Модель отказалась отвечать")
    return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")


def _ask_openrouter(prompt: str) -> str:
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise RuntimeError("Не задан OPENROUTER_API_KEY")
    body = json.dumps({
        "model": llm_model("openrouter"),
        "max_tokens": 8000,
        "messages": [{"role": "user", "content": prompt}],
    }).encode()
    req = urllib.request.Request(
        os.environ.get("OPENROUTER_BASE_URL", OPENROUTER_URL), data=body, method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "X-Title": "Stark Studio"},
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            resp = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"OpenRouter HTTP {e.code}: {e.read().decode(errors='replace')[:300]}") from e
    if "error" in resp:
        raise RuntimeError(f"OpenRouter: {resp['error']}")
    choice = (resp.get("choices") or [{}])[0]
    if choice.get("finish_reason") in ("content_filter", "refusal"):
        raise RuntimeError("Модель отказалась отвечать")
    return (choice.get("message") or {}).get("content") or ""


def llm_hints(product: str, steps: list[dict], names: dict[str, str], lang: str = "ru",
              provider: str | None = None) -> dict[str, str]:
    """Сгенерировать подсказки через LLM (Anthropic или OpenRouter), частями по LLM_CHUNK шагов (параллельно).

    Бросает исключение, только если не удалась ни одна часть; иначе возвращает то, что получилось.
    """
    from concurrent.futures import ThreadPoolExecutor

    provider = provider or llm_provider() or "anthropic"
    chunks = [steps[i:i + LLM_CHUNK] for i in range(0, len(steps), LLM_CHUNK)] or [[]]
    if len(chunks) == 1:
        return _llm_chunk(provider, product, chunks[0], names, lang)
    out: dict[str, str] = {}
    errors: list[Exception] = []
    with ThreadPoolExecutor(max_workers=LLM_WORKERS) as ex:
        futs = [ex.submit(_llm_chunk, provider, product, c, names, lang) for c in chunks]
        for f in futs:
            try:
                out.update(f.result())
            except Exception as e:  # noqa: BLE001 - остальные части всё равно пригодятся
                errors.append(e)
    if not out and errors:
        raise errors[0]
    return out


def _llm_chunk(provider: str, product: str, steps: list[dict], names: dict[str, str], lang: str) -> dict[str, str]:
    """Один запрос к LLM на часть шагов."""
    payload = _llm_payload(product, steps, names)
    prompt = (
        f"Ниже шаги сборки в JSON. Для каждого шага напиши подсказку сборщику на {LANG_NAMES.get(lang, 'русском')} языке, "
        f"для просмотра на экране во время работы: 1 короткое предложение, повелительное наклонение, "
        f"не длиннее {MAX_LEN} символов, без кавычек и нумерации. Упомяни крепёж с количеством и момент затяжки, если он указан. "
        "Если в checks сказано придержать деталь, подвести её снизу или вставить крепёж заранее, скажи об этом в первую очередь. "
        "Не выдумывай инструмент и размеры, которых нет в данных.\n"
        'Ответ: только JSON-объект вида {"<key>": "<подсказка>"} для каждого key.\n\n'
        + json.dumps(payload, ensure_ascii=False)
    )
    text = _ask_openrouter(prompt) if provider == "openrouter" else _ask_anthropic(prompt)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise RuntimeError("LLM вернул ответ без JSON")
    data = json.loads(m.group(0))
    facts = {p["key"]: p for p in payload}
    return {k: v.strip() for k, v in data.items()
            if isinstance(v, str) and k in facts and grounded(v, facts[k])}


def generate_hints(product: str, steps: list[dict], names: dict[str, str], lang: str = "ru",
                   use_llm: bool | None = None) -> tuple[dict[str, str], str]:
    """Возвращает (подсказки, источник: 'llm' | 'template ...')."""
    hints = {st["hintKey"]: template_hint(st, names, lang) for st in steps}
    if use_llm is not True or not steps:
        return hints, "template"
    try:
        provider = llm_provider()
        if provider is None:
            return hints, "template (LLM недоступен: нет провайдера)"
        got = llm_hints(product, steps, names, lang, provider)
        accepted = {k: v for k, v in got.items() if k in hints and v}
        hints.update(accepted)
        if not accepted:
            return hints, "template (ответ LLM не прошёл проверку)"
        return hints, "llm" if len(accepted) == len(hints) else "mixed"
    except Exception as e:  # never log user names, prompts, keys or raw provider errors
        return hints, f"template (LLM недоступен: {type(e).__name__})"
