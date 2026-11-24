#!/bin/zsh
# Inicia o Gravador Call Studio (Backend Local MLX Whisper + Painel Chakra UI v3)
DIR="$(cd "$(dirname "$0")" && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

echo "🎙️ Iniciando Gravador Call Studio em http://localhost:4175 ..."
cd "$DIR/backend" || exit 1
.venv/bin/python server.py
