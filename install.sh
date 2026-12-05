#!/bin/zsh
set -euo pipefail

# ==============================================================================
# Gravador Call Studio — Instalador 1-Comando para macOS (Apple Silicon)
# 100% Local • 0 Tokens • MLX Whisper 4-bit + Biometria CAM++ + AEC Sem Fone
# ==============================================================================

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

echo "🎙️  Instalando Gravador Call Studio em: $ROOT_DIR"

# 1. Verifica Apple Silicon e ferramentas essenciais
ARCH="$(uname -m)"
if [[ "$ARCH" != "arm64" ]]; then
  echo "⚠️  Aviso: Este projeto usa Apple MLX (otimizado para Apple Silicon M1/M2/M3/M4/M5)."
fi

for cmd in ffmpeg swiftc npm; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "❌ Dependência ausente: '$cmd'."
    echo "   Instale via Homebrew / Xcode Command Line Tools (ex: brew install ffmpeg node)."
    exit 1
  fi
done

# 2. Cria ambiente Python 3.12 leve no backend/
echo "🐍 [1/5] Configurando ambiente Python em backend/.venv ..."
cd "$ROOT_DIR/backend"
if command -v uv >/dev/null 2>&1; then
  if [[ ! -d ".venv" ]]; then
    uv venv --python 3.12 .venv || uv venv .venv
  fi
  uv pip install --python .venv/bin/python -r requirements.txt
  # Remove pacotes PyTorch não usados pelo MLX em runtime (~600 MB economizados!)
  uv pip uninstall --python .venv/bin/python torch sympy networkx mpmath 2>/dev/null || true
  uv pip install --python .venv/bin/python filelock >/dev/null 2>&1 || true
else
  PYTHON_BIN="$(command -v python3.12 || command -v python3)"
  if [[ ! -d ".venv" ]]; then
    "$PYTHON_BIN" -m venv .venv
  fi
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt
  .venv/bin/pip uninstall -y torch sympy networkx mpmath 2>/dev/null || true
fi

# 3. Baixa modelo local de Biometria de Vozes (CAM++ 3D-Speaker ONNX — 27 MB, Apache 2.0)
echo "🗣️  [2/5] Verificando modelo biométrico CAM++ (27 MB)..."
mkdir -p "$ROOT_DIR/backend/models"
CAM_MODEL="$ROOT_DIR/backend/models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
if [[ ! -f "$CAM_MODEL" ]]; then
  curl -fL \
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx" \
    -o "$CAM_MODEL"
fi

# 4. Compila binário nativo de gravação dual-channel (ScreenCaptureKit + AVAudioEngine)
echo "⚙️  [3/5] Compilando gravador nativo Swift (gravador-call)..."
cd "$ROOT_DIR"

# Detecta SDK compatível caso o SDK padrão do CLT tenha divergência de versão Swift
SDK_FLAGS=()
if ! swiftc -parse-as-library -O Sources/GravadorCall.swift \
    -framework ScreenCaptureKit -framework AVFoundation -framework CoreMedia \
    -framework CoreAudio -framework QuartzCore -framework AppKit -o gravador-call 2>/dev/null; then
  for cand in $(ls -d /Library/Developer/CommandLineTools/SDKs/MacOSX*.sdk 2>/dev/null | grep -v 'MacOSX\.sdk$' | sort -Vr); do
    if swiftc -sdk "$cand" -parse-as-library -O Sources/GravadorCall.swift \
        -framework ScreenCaptureKit -framework AVFoundation -framework CoreMedia \
        -framework CoreAudio -framework QuartzCore -framework AppKit -o gravador-call 2>/dev/null; then
      SDK_FLAGS=(-sdk "$cand")
      break
    fi
  done
  if [[ ${#SDK_FLAGS[@]} -eq 0 ]]; then
    echo "❌ Falha ao compilar gravador-call com os SDKs instalados."
    exit 1
  fi
fi

# 5. Compila o aplicativo nativo macOS (Gravador Call Studio.app — zero Electron, ~90 KB)
echo "🖥️  [4/5] Compilando aplicativo nativo Gravador Call Studio.app..."
APP_BUNDLE="$ROOT_DIR/Gravador Call Studio.app"
mkdir -p "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources"
swiftc "${SDK_FLAGS[@]}" -parse-as-library -O Sources/GravadorStudioApp.swift \
  -framework Cocoa -framework WebKit \
  -o "$APP_BUNDLE/Contents/MacOS/GravadorStudioApp"

printf "%s\n" "$ROOT_DIR" > "$APP_BUNDLE/Contents/Resources/project_root.txt"

cat > "$APP_BUNDLE/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key>
    <string>GravadorStudioApp</string>
    <key>CFBundleIdentifier</key>
    <string>com.local.gravadorcallstudio</string>
    <key>CFBundleName</key>
    <string>Gravador Call Studio</string>
    <key>CFBundleDisplayName</key>
    <string>Gravador Call Studio</string>
    <key>CFBundleVersion</key>
    <string>2.0.0</string>
    <key>CFBundleShortVersionString</key>
    <string>2.0.0</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>NSMicrophoneUsageDescription</key>
    <string>Necessário para gravar sua voz separadamente nas reuniões.</string>
    <key>NSScreenCaptureUsageDescription</key>
    <string>Necessário para capturar o áudio do sistema (Zoom, Meet, Discord) sem drivers virtuais.</string>
    <key>NSHighResolutionCapable</key>
    <true/>
</dict>
</plist>
PLIST

# 6. Compila o frontend (React 19 + Chakra UI v3 + esbuild)
echo "🎨 [5/5] Compilando interface web (React + Chakra UI + esbuild)..."
cd "$ROOT_DIR/frontend"
npm install --no-audit --no-fund
npm run build

echo ""
echo "✅ Instalação concluída com sucesso!"
echo ""
echo "Como abrir:"
echo "  • App Nativo macOS : open \"$ROOT_DIR/Gravador Call Studio.app\""
echo "  • Ou pelo navegador: ./abrir-app.sh  →  http://localhost:4175"
echo ""
echo "💡 Na primeira transcrição, o modelo ultraleve Whisper Large-v3 Turbo 4-bit (~442 MB)"
echo "   será baixado automaticamente uma única vez para o cache local."
