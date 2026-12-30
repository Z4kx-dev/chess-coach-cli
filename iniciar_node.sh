#!/data/data/com.termux/files/usr/bin/bash
# Inicializador do Chess Coach Node para Termux.
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "$0")" && pwd)"
cd "$ROOT"

ENV_FILE="$ROOT/.env.node"
SERVER_DEFAULT="https://chess-coach-web-snbb.onrender.com"

echo "=== Chess Coach | Inicialização automática ==="\n\n# Mantém a CPU acordada quando o Termux:API estiver instalado.\nif command -v termux-wake-lock >/dev/null 2>&1; then\n  termux-wake-lock || true\n  echo "Wake lock ativo."\nelse\n  echo "Aviso: termux-wake-lock indisponível; instale Termux:API para reduzir suspensões."\nfi

# Carrega configurações locais sem imprimir segredos.
if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi

export CHESS_COACH_SERVER="${CHESS_COACH_SERVER:-$SERVER_DEFAULT}"
export OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434/api/chat}"
export OLLAMA_MODEL="${OLLAMA_MODEL:-llama3.2:3b}"
export OLLAMA_TIMEOUT="${OLLAMA_TIMEOUT:-240}"

if [[ -z "${CHESS_COACH_NODE_TOKEN:-}" ]]; then
  echo "Primeira configuração: informe o token CHESS_COACH_NODE_TOKEN do Render."
  echo "O token será salvo apenas neste celular, em .env.node (não será enviado ao GitHub)."
  read -r -s -p "Token do Render: " CHESS_COACH_NODE_TOKEN
  echo
  if [[ -z "$CHESS_COACH_NODE_TOKEN" ]]; then
    echo "Token vazio. Inicialização cancelada."
    exit 1
  fi
  umask 077
  {
    printf 'CHESS_COACH_NODE_TOKEN=%q\n' "$CHESS_COACH_NODE_TOKEN"
    printf 'CHESS_COACH_SERVER=%q\n' "$CHESS_COACH_SERVER"
    printf 'OLLAMA_URL=%q\n' "$OLLAMA_URL"
    printf 'OLLAMA_MODEL=%q\n' "$OLLAMA_MODEL"
    printf 'OLLAMA_TIMEOUT=%q\n' "$OLLAMA_TIMEOUT"
  } > "$ENV_FILE"
  chmod 600 "$ENV_FILE"
fi

if [[ -z "${CHESS_COACH_NODE_TOKEN:-}" ]]; then
  echo "CHESS_COACH_NODE_TOKEN não configurado em $ENV_FILE."
  exit 1
fi

# Confirma que o Ollama está acessível; tenta iniciá-lo se necessário.
if ! curl -fsS --max-time 2 "http://127.0.0.1:11434/api/tags" >/dev/null 2>&1; then
  if command -v ollama >/dev/null 2>&1; then
    echo "Ollama não respondeu. Tentando iniciar ollama serve..."
    (ollama serve >/dev/null 2>&1 &) || true
    for _ in $(seq 1 15); do
      if curl -fsS --max-time 2 "http://127.0.0.1:11434/api/tags" >/dev/null 2>&1; then
        break
      fi
      sleep 1
    done
  fi
fi

if ! curl -fsS --max-time 2 "http://127.0.0.1:11434/api/tags" >/dev/null 2>&1; then
  echo "Aviso: Ollama ainda não está acessível em 127.0.0.1:11434."
  echo "Inicie o Ollama e execute ./iniciar_node.sh novamente."
  exit 1
fi

echo "Servidor: $CHESS_COACH_SERVER"
echo "Modelo: $OLLAMA_MODEL"
echo "Iniciando o Node..."
while true; do\n  echo "Iniciando o processo Node..."\n  python node/chess_coach_node.py\n  code=$?\n  echo "O Node encerrou (código $code). Nova tentativa em 5 segundos..."\n  sleep 5\ndone
