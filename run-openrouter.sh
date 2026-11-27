#!/usr/bin/env bash
# Запуск Stark Studio с подсказками через OpenRouter.
# Первый раз спросит API-ключ (ввод скрыт) и сохранит его вне репозитория:
#   ~/.config/stark-studio/openrouter.key  (права 600). Дальше ключ спрашивать не будет.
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
KEY_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/stark-studio/openrouter.key"

# --- окружение Python ---
if [ ! -x "$VENV/bin/stark-studio" ]; then
  echo "Ставлю Stark Studio в $VENV ..."
  [ -d "$VENV" ] || python3 -m venv "$VENV"
  "$VENV/bin/pip" install -q -e "$STUDIO[dev]"
fi

# --- ключ ---
if [ "${1:-}" = "--reset" ]; then rm -f "$KEY_FILE"; fi

KEY=""
[ -f "$KEY_FILE" ] && KEY="$(tr -d '[:space:]' < "$KEY_FILE")"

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

mkdir -p "$(dirname "$KEY_FILE")"
umask 077
printf '%s\n' "$KEY" > "$KEY_FILE"
chmod 600 "$KEY_FILE"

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
