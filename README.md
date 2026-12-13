# 🎙️ Gravador Call Studio — Apple Silicon (100% Local • 0 Tokens)

Gravador de reuniões, aulas e calls nativo para **macOS (Apple Silicon)** com **transcrição local em 0 tokens** (Apple MLX Whisper 4-bit), **separação automática de múltiplas vozes** (Biometria CAM++ ONNX), **cancelamento de eco sem fone** (6-Tap Wiener AEC) e **avatares reativos plug-and-play**.

> **Privacidade absoluta:** seus áudios, transcrições, vozes cadastradas e chaves ficam **100% no seu Mac**. Nenhuma gravação é enviada para nuvem.

![Palco ao vivo com fundo, avatares e escolha de projeto](docs/prints/ao-vivo.png)

<details>
<summary>Banco de vozes e avatares</summary>

![Contatos, vozes e avatares](docs/prints/contatos.png)

</details>

_Prints com dados fictícios._

---

## ✨ Destaques

- **🎧 Captura Dual-Channel Nativa (sem BlackHole / drivers virtuais):** usa `ScreenCaptureKit` + `AVAudioEngine` em Swift puro para gravar **seu microfone** (`apenas_voce.m4a`) e o **áudio da call** (`apenas_participantes.m4a`) em canais separados + mix completo (`call_completa.m4a`).
- **⚡ Transcrição 100% Local com 0 Tokens (`Apple MLX`):** roda **`whisper-large-v3-turbo-q4`** (`442 MB`) direto na GPU Metal do Apple Silicon (~89x tempo real no M5 Pro) com VAD suave (pula silêncio puro sem cortar falas).
- **🪶 Ultra-Leve na Memória RAM (Subprocesso Isolado):**
  - Gravando ou em repouso: **`~55–90 MB` de RAM · `0%` CPU** (o Whisper nem fica na memória!).
  - Ao transcrever: roda em subprocesso descartável e **devolve 100% da RAM** ao macOS assim que termina.
  - App nativo `WKWebView` (~90 KB, zero Electron): fechou a janela → **`0 MB` de RAM**, nada flutuando na tela.
- **👥 Diarização Multi-Vozes Inteligente (27 MB ONNX):**
  - Reconhece automaticamente participantes cadastrados em `vozes/*.m4a` usando biometria **CAM++ 3D-Speaker** com adaptação acústica à call.
  - Separa participantes novos como `Pessoa 1`, `Pessoa 2`... com renomeação em 1 clique + salvamento automático da amostra no Banco de Vozes.
  - Inclui botões de **`⇄ Inverter 2 Vozes`**, correção de frase isolada e preview **`▶️ Ouvir voz`** das amostras cadastradas.
- **🔇 Remoção de Eco (Modo Sem Fone):** detecta automaticamente vazamento do alto-falante no microfone via correlação FFT e aplica **6-Tap Frequency-Domain Wiener AEC** (~16 dB ERLE), gerando `call_limpa.m4a`.
- **📋 Exportação Pronta para IA (`~2k tokens` em vez de `120k`):** salva automaticamente `transcricao.json`, `transcricao.txt` e `transcricao.md`, com botão **Copiar p/ IA** (ata executiva ou revisão de aula de inglês) e player sincronizado com clique-para-pular.
- **🎨 Avatares Plug-and-Play (BYOK Opcional):** funciona 100% de graça com fotos locais ou iniciais. Opcionalmente, cada usuário pode colocar sua própria chave (`GEMINI_API_KEY` ou `OPENAI_API_KEY`) no `.env` local para gerar avatares estilizados (Calado + Falando) direto pela interface.

---

## 🏗️ Arquitetura

```text
gravador-call/
├── Sources/
│   ├── GravadorCall.swift        # CLI nativo macOS (ScreenCaptureKit + AVAudioEngine + níveis ao vivo)
│   └── GravadorStudioApp.swift   # App nativo macOS (WKWebView, sem Electron, encerra limpo ao fechar)
├── backend/
│   ├── server.py                 # API FastAPI + WebSocket adaptativo + worker isolado
│   ├── transcriber.py            # Motor MLX Whisper 4-bit + VAD suave + exports (.json/.txt/.md)
│   ├── diarizer.py               # Biometria CAM++ (27 MB ONNX) + Diarização híbrida em 2 estágios
│   ├── aec.py                    # Auto-detecção de eco (sem fone) + 6-Tap Wiener AEC
│   ├── gerar_avatar.py           # Gerador BYOK opcional (Gemini / OpenAI)
│   └── requirements.txt
├── frontend/                     # React 19 + Chakra UI v3 + esbuild
├── install.sh                    # Instalador 1-comando para macOS Apple Silicon
├── abrir-app.sh                  # Atalho para subir o servidor local na porta 4175
└── .env.example                  # Exemplo de chaves BYOK opcionais
```

---

## 🚀 Instalação Rápida (macOS Apple Silicon)

### Pré-requisitos
- **macOS 14+** em chip **Apple Silicon** (`M1` / `M2` / `M3` / `M4` / `M5`)
- Xcode Command Line Tools (`xcode-select --install`)
- Homebrew com `ffmpeg`, `node` e `uv` (ou `python@3.12`):
  ```bash
  brew install ffmpeg node uv
  ```

### Instalar em 1 comando
```bash
git clone https://github.com/emanoel-rodrigues-dev/gravador-call.git
cd gravador-call
chmod +x install.sh abrir-app.sh
./install.sh
```

### Abrir o aplicativo
- **App Nativo macOS (recomendado):** dê dois cliques em **`Gravador Call Studio.app`** (ou rode `open "Gravador Call Studio.app"`).
- **Via navegador:** rode `./abrir-app.sh` e abra `http://localhost:4175`.

> Na primeira gravação, o macOS solicitará permissão de **Microfone** e **Gravação de Tela e Áudio do Sistema** (usada exclusivamente pelo `ScreenCaptureKit` para capturar o áudio da call sem instalar drivers virtuais).

### Permissões e solução de problemas

O app precisa de **Microfone** e de **Gravação de Tela e Áudio do Sistema** (Ajustes do Sistema › Privacidade e Segurança). Sem elas a gravação sai vazia, e a tela mostra o motivo ao parar.

- **A gravação saiu vazia:** veja a mensagem na tela e o log em `gravacoes/.gravador.log`.
- **O macOS parou de aceitar a permissão** (acontece quando o app é recompilado e a assinatura muda): reinicie as permissões e abra o app de novo:
  ```bash
  tccutil reset ScreenCapture com.local.gravadorcallstudio
  tccutil reset Microphone com.local.gravadorcallstudio
  ```
- **Eco do alto-falante no microfone:** use fone, ou deixe o volume do Mac no mudo. O áudio da call é capturado antes do volume, então o mudo não atrapalha a gravação (testado com os alto-falantes do MacBook).

### Quem é quem na transcrição

- **Quem está na reunião vazio (descobrir sozinho):** o app separa as vozes da call e só usa um nome do banco de vozes quando a voz bate forte e sem empate com outra voz cadastrada. O resto vira `Pessoa 1`, `Pessoa 2`… e você renomeia uma vez no ✏️.
- **Pessoas marcadas:** o app escolhe só entre elas. Quem não foi marcado e falar será atribuído a um dos marcados, e com uma só pessoa marcada a call inteira vai para ela.
- **Limites conhecidos:** vozes muito parecidas podem se confundir; respostas curtas ("sim", "cinco anos") ficam dentro da fala de quem perguntou; o canal do microfone é sempre "você" (o app não identifica outras pessoas falando perto do seu microfone).

---

## 📊 Benchmarks Reais (Apple M5 Pro · 24 GB)

| Métrica | Resultado Medido |
|---|---|
| Modelo padrão (`whisper-large-v3-turbo-q4`) | `442 MB` em disco |
| Velocidade (`65s` áudio real PT-BR/EN) | `0,73s` (**`89.5x`** tempo real por canal) |
| RAM em repouso / gravando | **`54–90 MB`** (`0.0%` CPU) |
| RAM após fechar o App Nativo | **`0 MB`** |
| Tokens gastos na transcrição | **`0 tokens`** |
| Cancelamento de eco sem fone (`aec.py`) | **`16,6 dB ERLE`** (~98% da energia de eco removida) |

---

## 🎨 Avatares Animados (Plug-and-Play • BYOK Opcional)

O palco ao vivo funciona **100% de graça sem nenhuma chave** (com iniciais reativas ou fotos locais). Se você quiser transformar fotos da sua equipe em **avatares animados de 4 frames** (`idle` calado, `blink` piscando, `mid` semi-aberto e `wide` falando) com 1 clique:

1. Abra a aba **Contatos & Configs** no app e cole sua própria chave em **Chaves BYOK Opcionais**:
   - **`GEMINI_API_KEY`** (Google AI Studio — `gemini-2.5-flash-image`), **e/ou**
   - **`OPENAI_API_KEY`** (OpenAI — `gpt-image-1`).
   *(Salvas apenas no seu `.env` local, ignorado pelo `.gitignore`; se ambas estiverem configuradas, há fallback automático.)*
2. Escolha o estilo desejado (**Sticker Pop-Art**, **Ilustrado** ou **Pixel Art**) — todos os prompts já vêm embutidos em [`backend/gerar_avatar.py`](backend/gerar_avatar.py).
3. Clique em **`✨ Foto → Sticker`** em qualquer contato (ou ative **`✨ Estilizar Sticker: ON`** ao cadastrar alguém novo) e selecione uma foto:
   - O gerador usa automaticamente o **avatar do perfil principal** como referência visual de estilo para manter toda a equipe padronizada no mesmo traço.
4. **Sem chave de API?** Clique em **`📋 Copiar Prompt (Gemini / ChatGPT)`** na própria tela para copiar os prompts oficiais, gerar grátis pela web e subir as imagens manualmente.

---

## 🎨 Fundos do palco

O palco ao vivo vem com 12 fundos originais (desenhados em SVG), agrupados em abas: **Básicos**, **Natureza** e **Ambientes** (mar, praia, floresta, jardim japonês, biblioteca, escritório, cidade cyberpunk, espaço, restaurante e mais).

Para usar imagens suas, crie pastas dentro de `vozes/backgrounds/`: **cada pasta vira uma aba** com o nome dela, e cada imagem (`.jpg`, `.png` ou `.webp`) vira um botão. O botão **Subir Fundo** também aceita uma imagem direto pela tela e a guarda na aba "Meus fundos". Imagens de 2400 px de largura ou mais ficam mais nítidas em telas Retina.

A pasta `vozes/` fica fora do git, então as suas imagens nunca sobem para o repositório.

---

## 📝 Atas com Claude Code (opcional)

O botão **Gerar ata** usa o seu próprio [Claude Code](https://claude.com/claude-code) (comando `claude` no PATH, ou `GRAVADOR_CLAUDE_BIN`), sem ferramentas, sem MCP e sem hooks. O modelo padrão é `sonnet` (`GRAVADOR_CLAUDE_MODEL` troca). A ata é salva em `reunioes/<projeto>/` e entra no `INDICE_REUNIOES.md`.

- **Projeto da reunião:** na tela de gravação, escolha uma das pastas de `reunioes/` (ou "Claude decide"). A escolha vale antes do palpite do Claude.
- Sem o Claude Code instalado, o botão **Copiar p/ IA** continua funcionando.

---

## 🔐 Segurança & Open Source (BYOK)

O servidor escuta só em `127.0.0.1:4175`, aceita apenas os hosts `127.0.0.1` e `localhost` e recusa pedidos vindos de outros sites (Origin), então uma página aberta no navegador não consegue ler suas gravações nem iniciar uma gravação.

O arquivo [`.gitignore`](.gitignore) protege automaticamente:
- `.env` e `backend/settings.json` (chaves e preferências locais)
- `gravacoes/` (suas gravações e transcrições)
- `vozes/` (amostras de voz e avatares da sua equipe)
- `reunioes/` (suas atas)
- `hooks/` (scripts locais seus)

**Aviso de ata pronta (opcional):** se existir um executável em `hooks/ata-pronta`, o app o chama quando uma ata é gerada, com um JSON no stdin (`projeto`, `titulo`, `data`, `resumo_curto`, `arquivo`). Use para mandar uma notificação para onde quiser.

---

## 🧪 Testes

```bash
cd backend
.venv/bin/python -m unittest discover -s tests
```

---

## 🙏 Créditos e licenças

O projeto usa, sem redistribuir, o código e os modelos abaixo (os modelos são baixados na instalação). Todos têm licença permissiva:

| Componente | Licença |
|---|---|
| [MLX Whisper](https://github.com/ml-explore/mlx-examples/tree/main/whisper) | MIT |
| Whisper large-v3-turbo (OpenAI), convertido para MLX por `mlx-community` (o modelo convertido não traz licença própria; vale a do original) | MIT |
| [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | Apache-2.0 |
| Modelo de voz CAM++ do [3D-Speaker](https://github.com/modelscope/3D-Speaker) | Apache-2.0 |
| FastAPI, uvicorn, python-multipart, SciPy, NumPy | MIT, BSD-3-Clause, Apache-2.0, BSD, BSD |
| React, Chakra UI, Emotion, esbuild | MIT |

---

## 📄 Licença

Distribuído sob a licença **MIT**. Veja [`LICENSE`](LICENSE) para mais detalhes.
