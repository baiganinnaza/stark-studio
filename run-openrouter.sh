#!/usr/bin/env bash
# Запуск Stark Studio с подсказками через OpenRouter.
# Первый раз спросит API-ключ (ввод скрыт) и запишет его в .env в корне проекта
# (права 600, файл в .gitignore). Дальше ключ спрашивать не будет.
# Сервер сам читает .env (stark_studio.cli.load_dotenv), значение ключа нигде не печатается.
#
#   ./run-openrouter.sh            запустить (порт 8040 или первый свободный дальше)
#   ./run-openrouter.sh --reset    ввести ключ заново
#   PORT=8050 ./run-openrouter.sh  явный порт
#
# Геометрия и STEP-файл в LLM не уходят: только названия изделия, деталей, инструмент и крепёж.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STUDIO="$ROOT/studio"
VENV="$STUDIO/.venv"
ENV_FILE="$ROOT/.env"

# --- окружение Python ---
# .venv может быть собран другим Python (например, 3.13 в песочнице VS Code, а здесь 3.14):
# тогда пакет не импортируется. В этом случае берём/создаём отдельный .venv-host под этот Python.
venv_ok() { (cd / && "$1/bin/python" -c "import stark_studio" >/dev/null 2>&1); }

if ! venv_ok "$VENV"; then
  VENV="$STUDIO/.venv-host"
  if ! venv_ok "$VENV"; then
    PY=""
    for c in python3.13 python3.12 python3.11 python3; do   # 3.13: под него есть колёса OpenCascade
      command -v "$c" >/dev/null 2>&1 && { PY="$c"; break; }
    done
    [ -n "$PY" ] || { echo "Не найден python3 (нужен 3.11+)."; exit 1; }
    echo "Собираю окружение $VENV ($($PY --version)) — первый раз это несколько минут ..."
    rm -rf "$VENV"
    "$PY" -m venv "$VENV"
    if ! "$VENV/bin/pip" install -q -e "$STUDIO[dev]"; then
      echo "Не удалось поставить зависимости под $($PY --version)."
      echo "Для OpenCascade/FCL нужны готовые колёса: попробуйте Python 3.13 (sudo dnf install python3.13)."
      rm -rf "$VENV"; exit 1
    fi
  fi
fi

# --- ключ ---
KEY=""
if [ "${1:-}" != "--reset" ] && [ -f "$ENV_FILE" ]; then
  KEY="$(sed -n 's/^OPENROUTER_API_KEY=//p' "$ENV_FILE" | tail -n1 | tr -d "[:space:]\"'")"
  case "$KEY" in your_*) KEY="" ;; esac   # значение-заглушка из .env.example
fi

check_key() {  # 0 = OpenRouter принял ключ, 1 = отверг, 2 = нет связи
  OR_KEY="$1" "$VENV/bin/python" -I - <<'PY'
import os, sys, urllib.request, urllib.error
req = urllib.request.Request("https://openrouter.ai/api/v1/auth/key",
                             headers={"Authorization": "Bearer " + os.environ["OR_KEY"]})
try:
    urllib.request.urlopen(req, timeout=10)
except urllib.error.HTTPError as e:
    sys.exit(1 if e.code in (401, 403) else 2)
except Exception:
    sys.exit(2)
PY
}

while true; do
  if [ -z "$KEY" ]; then
    printf 'Вставьте OpenRouter API-ключ (sk-or-...), ввод скрыт: '
    read -rs KEY; echo
    KEY="$(printf '%s' "$KEY" | tr -d '[:space:]')"
    [ -n "$KEY" ] || { echo "Пустой ключ."; continue; }
  fi
  rc=0; check_key "$KEY" || rc=$?
  case $rc in
    0) echo "Ключ принят."; break ;;
    1) echo "OpenRouter отверг ключ (401/403). Попробуйте ещё раз."; KEY="" ;;
    *) echo "Нет связи с openrouter.ai — не смог проверить ключ, продолжаю без проверки."; break ;;
  esac
done

# записать ключ в .env: остальные строки сохраняем, старый OPENROUTER_API_KEY заменяем
umask 077
tmp="$(mktemp "$ROOT/.env.XXXXXX")"
{ [ -f "$ENV_FILE" ] && grep -v '^OPENROUTER_API_KEY=' "$ENV_FILE" || true
  printf 'OPENROUTER_API_KEY=%s\n' "$KEY"; } > "$tmp"
mv "$tmp" "$ENV_FILE"
chmod 600 "$ENV_FILE"

# --- порт: заданный, иначе первый свободный начиная с 8040 ---
free_port() {
  "$VENV/bin/python" -I - "$1" <<'PY'
import socket, sys
p = int(sys.argv[1])
while True:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", p)); s.close(); print(p); break
    except OSError:
        s.close(); p += 1
PY
}
PORT="$(free_port "${PORT:-8040}")"

export OPENROUTER_API_KEY="$KEY"
export STARK_LLM_PROVIDER=openrouter
# модель: STARK_LLM_MODEL, иначе anthropic/claude-opus-5.5 (по умолчанию в hints.py)

echo "LLM: OpenRouter, модель ${STARK_LLM_MODEL:-anthropic/claude-opus-5.5}"
cd "$STUDIO"
exec "$VENV/bin/stark-studio" serve --port "$PORT"
