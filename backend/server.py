#!/usr/bin/env python3
"""
Backend Local (FastAPI + WebSocket + Apple MLX Whisper) — Gravador Call
Zero tokens para transcrever, 100% local, pronto para Open Source (BYOK opcional).
"""
import asyncio
import json
import os
import re
import signal
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import unicodedata
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel

os.environ["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "")

from transcriber import DEFAULT_MODEL, compute_speaker_stats, fmt_time, transcribe_session, write_session_exports
from diarizer import clear_voicebank_cache, export_voice_sample_from_session
from mics import microfones_em_uso

ROOT_DIR = Path(__file__).resolve().parent.parent
GRAVACOES_DIR = ROOT_DIR / "gravacoes"
VOZES_DIR = ROOT_DIR / "vozes"
AVATARS_DIR = VOZES_DIR / "avatars"
BACKGROUNDS_DIR = VOZES_DIR / "backgrounds"
FRONTEND_DIR = ROOT_DIR / "frontend"
SCENES_DIR = FRONTEND_DIR / "assets" / "scenes"
BACKEND_DIR = ROOT_DIR / "backend"
GRAVADOR_BIN = ROOT_DIR / "gravador-call"
RECORDER_LOG = ROOT_DIR / "gravacoes" / ".gravador.log"
RECORDED_AUDIO_FILES = ("apenas_voce.m4a", "apenas_participantes.m4a", "call_completa.m4a")
RECORDER_PROC: Optional[subprocess.Popen] = None
SETTINGS_FILE = BACKEND_DIR / "settings.json"
CONTACTS_FILE = VOZES_DIR / "contacts.json"
ENV_FILE = ROOT_DIR / ".env"
HOOK_ATA_PRONTA = ROOT_DIR / "hooks" / "ata-pronta"
REUNIOES_DIR = ROOT_DIR / "reunioes"

GRAVACOES_DIR.mkdir(parents=True, exist_ok=True)
AVATARS_DIR.mkdir(parents=True, exist_ok=True)
BACKGROUNDS_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Gravador Call — Studio Local (0 Tokens)")
SERVER_PORT = 4175
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
ALLOWED_ORIGINS = {f"http://127.0.0.1:{SERVER_PORT}", f"http://localhost:{SERVER_PORT}"}


def origin_allowed(origin: Optional[str]) -> bool:
    return not origin or origin in ALLOWED_ORIGINS


app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)


@app.middleware("http")
async def block_foreign_origins(request, call_next):
    if not origin_allowed(request.headers.get("origin")):
        return JSONResponse({"detail": "Origem não permitida."}, status_code=403)
    return await call_next(request)

# Estado global em memória de gravação + job de transcrição
STATE = {
    "transcribing": False,
    "transcribe_session": None,
    "progress": 0,
    "progress_msg": "",
    "last_error": None,
    "last_completed_session": None,
    "active_participant": "Grupo (Auto-Detectar)",
    "active_participant_id": "equipe",
    "active_participant_ids": [],
    "active_multi_speaker": True,
    "active_mode": "reuniao",
    "active_language": "pt",
    "active_projeto": None,
}
STATE_LOCK = threading.Lock()
ATA_LOCK = threading.Lock()
ATA_EM_ANDAMENTO: set[str] = set()
INDICE_LOCK = threading.Lock()
TAREFAS_LOCK = threading.Lock()

AVAILABLE_MODELS = [
    {
        "id": "mlx-community/whisper-large-v3-turbo-q4",
        "name": "Whisper Large-v3 Turbo 4-bit (Padrão Ultra-Leve)",
        "tag": "⭐ Recomendado • 442 MB • 0 Tokens",
        "desc": "Equilíbrio ideal no Apple Silicon: 100% local e privado, roda em modo silencioso (E-cores + teto Metal 256 MB) e devolve 100% da RAM ao terminar.",
    },
    {
        "id": "groq/whisper-large-v3-turbo",
        "name": "☁️ Groq Whisper Large-v3 Turbo (BYOK • 0% GPU)",
        "tag": "Nuvem Opcional • ~3s • 0% CPU do Mac",
        "desc": "Usa sua própria GROQ_API_KEY (plano gratuito disponível). Transcreve sem encostar na GPU/RAM do Mac e ainda faz diarização de vozes localmente.",
    },
    {
        "id": "mlx-community/whisper-large-v3-turbo",
        "name": "Whisper Large-v3 Turbo FP16 (Local)",
        "tag": "Alta Fidelidade • 1.5 GB",
        "desc": "Precisão completa em 16-bit (~72x tempo real, pico ~1.78 GB durante a transcrição). Roda isolado e devolve 100% da RAM ao finalizar.",
    },
    {
        "id": "mlx-community/whisper-large-v3-mlx",
        "name": "Whisper Large-v3 Completo (MLX Local)",
        "tag": "Precisão Máxima • ~3 GB",
        "desc": "32 camadas no decoder. Ótimo só para áudios extremamente difíceis (~2,5x mais lento).",
    },
]


def bg_worker_cmd(args: list[str]) -> list[str]:
    """Executa tarefas pesadas nos E-cores (Background QoS) para nunca travar Google Meet/Chrome."""
    if os.path.exists("/usr/sbin/taskpolicy"):
        return ["/usr/sbin/taskpolicy", "-b", "nice", "-n", "15", *args]
    return ["nice", "-n", "15", *args]


def load_settings() -> dict:
    defaults = {
        "model": DEFAULT_MODEL,
        "mode": "reuniao",
        "language": "pt",
        "auto_transcribe": True,
        "user_name": "Você",
        "stage_scene": "magia",
    }
    if SETTINGS_FILE.exists():
        try:
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            defaults.update(saved)
        except Exception:
            pass
    return defaults


def save_settings(data: dict):
    SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def read_env_keys() -> dict:
    keys = {"GEMINI_API_KEY": "", "OPENAI_API_KEY": "", "GROQ_API_KEY": ""}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                k = k.strip()
                if k in keys:
                    keys[k] = v.strip().strip('"').strip("'")
    return keys


def write_env_keys(updates: dict):
    current = read_env_keys()
    for k, v in updates.items():
        if k in current and v is not None:
            current[k] = v.strip()
    lines = [f"{k}={v}" for k, v in current.items() if v]
    ENV_FILE.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def bootstrap_contacts() -> list[dict]:
    """Garante vozes/contacts.json inicializado com perfil padrão genérico em instalações novas."""
    VOZES_DIR.mkdir(parents=True, exist_ok=True)
    if CONTACTS_FILE.exists():
        try:
            return json.loads(CONTACTS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass

    defaults = [
        {"id": "me", "name": "Você", "role": "Seu Microfone Local", "initials": "VC", "color": "#a5ff5b", "is_self": True, "voice_sample": None},
        {"id": "equipe", "name": "Participante / Equipe", "role": "Call Geral", "initials": "EQ", "color": "#94a3b8", "is_self": False, "voice_sample": None},
    ]
    CONTACTS_FILE.write_text(json.dumps(defaults, ensure_ascii=False, indent=2), encoding="utf-8")
    return defaults


def get_self_contact(contacts: list[dict]) -> dict:
    return next((c for c in contacts if c.get("is_self")), {"id": "me", "name": "Você"})


def enrich_contact(c: dict) -> dict:
    cid = c["id"]
    cdir = AVATARS_DIR / cid
    avatar = {}
    if cdir.exists():
        for k in ["idle", "blink", "mid", "ooh", "wide"]:
            for ext in (".jpg", ".png", ".webp"):
                f = cdir / f"{k}{ext}"
                if f.exists():
                    avatar[k] = f"/api/avatars/{cid}/{k}{ext}?t={int(f.stat().st_mtime)}"
                    break
    sample_name = c.get("voice_sample")
    sample_path = (VOZES_DIR / sample_name) if sample_name else None
    has_voice = bool(sample_path and sample_path.exists())
    voice_url = (
        f"/api/voices/{sample_name}?t={int(sample_path.stat().st_mtime)}"
        if has_voice
        else None
    )
    return {**c, "avatar": avatar, "has_voice_sample": has_voice, "voice_url": voice_url}


def get_recording_status() -> dict:
    pid_file = GRAVACOES_DIR / ".pid"
    started_file = GRAVACOES_DIR / ".started_at"
    live_file = GRAVACOES_DIR / ".live_levels.json"

    recording = False
    pid = None
    elapsed = 0.0
    mic = 0.0
    sys_lvl = 0.0
    session_name = None

    if pid_file.exists():
        try:
            pid = int(pid_file.read_text().strip())
            os.kill(pid, 0)
            recording = True
        except Exception:
            recording = False
            pid = None

    if recording:
        if started_file.exists():
            try:
                elapsed = max(0.0, time.time() - float(started_file.read_text().strip()))
            except Exception:
                pass
        if live_file.exists():
            try:
                lv = json.loads(live_file.read_text(encoding="utf-8"))
                if lv.get("recording"):
                    mic = float(lv.get("mic", 0.0))
                    sys_lvl = float(lv.get("sys", 0.0))
                    session_name = lv.get("session")
                    if lv.get("elapsed"):
                        elapsed = float(lv["elapsed"])
            except Exception:
                pass

    with STATE_LOCK:
        snap = dict(STATE)

    return {
        "recording": recording,
        "pid": pid,
        "elapsed": round(elapsed, 1),
        "elapsed_fmt": fmt_time(elapsed),
        "mic": round(mic, 3),
        "sys": round(sys_lvl, 3),
        "recording_session": session_name,
        **snap,
    }


def start_transcription_thread(
    session_name: str,
    mode: str,
    language: str,
    participant_name: str = "Participante",
    participant_id: str = "participante",
    multi_speaker: bool = True,
    selected_contact_ids: Optional[list[str]] = None,
    model_repo: Optional[str] = None,
):
    sdir = GRAVACOES_DIR / session_name
    if not sdir.exists():
        raise FileNotFoundError(f"Sessão não encontrada: {session_name}")

    settings = load_settings()
    chosen_model = model_repo or settings["model"]
    contacts = bootstrap_contacts()
    self_contact = get_self_contact(contacts)
    user_name = settings.get("user_name") or self_contact.get("name") or "Você"
    self_speaker_id = self_contact.get("id", "me")

    with STATE_LOCK:
        if STATE["transcribing"]:
            raise RuntimeError("Já existe uma transcrição local em andamento.")
        STATE["transcribing"] = True
        STATE["transcribe_session"] = session_name
        STATE["progress"] = 2
        STATE["progress_msg"] = "Iniciando motor MLX Whisper no Apple Silicon..."
        STATE["last_error"] = None

    def worker():
        """
        Executa a transcrição em um SUBPROCESSO ISOLADO para que 100% da memória Metal/GPU
        e do Python seja devolvida imediatamente ao macOS assim que a transcrição termina!
        """
        try:
            cmd = bg_worker_cmd([
                sys.executable,
                str(BACKEND_DIR / "transcriber.py"),
                str(sdir),
                "--model", chosen_model,
                "--mode", mode,
                "--lang", language or "auto",
                "--participante", participant_name,
                "--participant-id", participant_id,
                "--user-name", user_name,
                "--self-speaker-id", self_speaker_id,
                "--vozes-dir", str(VOZES_DIR),
                "--contacts-file", str(CONTACTS_FILE),
                "--json-progress",
            ])
            if multi_speaker:
                cmd.append("--multi-speaker")
            if selected_contact_ids:
                cmd += ["--selected-ids", json.dumps(selected_contact_ids)]

            worker_env = dict(os.environ)
            env_keys = read_env_keys()
            if env_keys.get("GROQ_API_KEY"):
                worker_env["GROQ_API_KEY"] = env_keys["GROQ_API_KEY"]

            proc = subprocess.Popen(
                cmd,
                env=worker_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if line.startswith("@@PROGRESS@@"):
                    try:
                        ev = json.loads(line[len("@@PROGRESS@@"):])
                        with STATE_LOCK:
                            STATE["progress"] = int(ev.get("pct", STATE["progress"]))
                            STATE["progress_msg"] = str(ev.get("msg", ""))
                    except Exception:
                        pass

            stderr_out = proc.stderr.read() if proc.stderr else ""
            rc = proc.wait()
            if rc != 0:
                err_tail = (stderr_out.strip().splitlines() or ["Erro no motor de transcrição"])[-1]
                raise RuntimeError(err_tail)

            with STATE_LOCK:
                STATE["transcribing"] = False
                STATE["progress"] = 100
                STATE["progress_msg"] = "Transcrição concluída com 0 tokens (RAM 100% liberada)!"
                STATE["last_completed_session"] = session_name
        except Exception as exc:
            with STATE_LOCK:
                STATE["transcribing"] = False
                STATE["progress"] = 0
                STATE["progress_msg"] = ""
                STATE["last_error"] = str(exc)

    t = threading.Thread(target=worker, daemon=True)
    t.start()


# --- Pydantic Models ---
class RecordStartReq(BaseModel):
    mode: str = "reuniao"
    language: str = "pt"
    multi_speaker: bool = True
    participant_ids: list[str] = []
    participant_id: str = "equipe"
    participant_name: str = "Grupo (Auto-Detectar)"
    custom_name: Optional[str] = None
    projeto: Optional[str] = None


class RecordStopReq(BaseModel):
    auto_transcribe: bool = True


class TranscribeReq(BaseModel):
    mode: str = "reuniao"
    language: str = "pt"
    multi_speaker: bool = True
    participant_ids: list[str] = []
    participant_id: str = "participante"
    participant_name: str = "Participante"
    model: Optional[str] = None


class RenameSpeakerReq(BaseModel):
    old_speaker_id: str
    new_name: str
    save_to_voicebank: bool = False


class SwapSpeakersReq(BaseModel):
    speaker_a_id: str
    speaker_b_id: str
    update_voicebank: bool = True


class ReassignSegmentReq(BaseModel):
    segment_index: int
    speaker_id: str
    speaker_name: str


class SettingsUpdateReq(BaseModel):
    model: Optional[str] = None
    mode: Optional[str] = None
    language: Optional[str] = None
    auto_transcribe: Optional[bool] = None
    user_name: Optional[str] = None
    stage_scene: Optional[str] = None
    gemini_api_key: Optional[str] = None
    openai_api_key: Optional[str] = None
    groq_api_key: Optional[str] = None


# --- API Routes ---

@app.get("/api/status")
def api_status():
    return get_recording_status()


@app.get("/api/mic")
def api_mic():
    st = get_recording_status()
    return microfones_em_uso(st["pid"] if st["recording"] else None)


@app.post("/api/record/start")
def api_record_start(req: RecordStartReq):
    st = get_recording_status()
    if st["recording"]:
        return {"ok": True, "already_recording": True, "status": st}

    with STATE_LOCK:
        STATE["active_mode"] = req.mode
        STATE["active_language"] = req.language
        STATE["active_multi_speaker"] = req.multi_speaker
        STATE["active_participant_ids"] = req.participant_ids
        STATE["active_participant_id"] = req.participant_id
        STATE["active_participant"] = req.participant_name
        STATE["active_projeto"] = req.projeto if req.projeto in list_projects() else None
        STATE["last_error"] = None

    args = [str(GRAVADOR_BIN), "record"]
    if req.custom_name:
        safe = "".join(c for c in req.custom_name if c.isalnum() or c in "-_")[:40]
        if safe:
            args += ["86400", safe]

    global RECORDER_PROC
    with open(RECORDER_LOG, "w", encoding="utf-8") as log:
        RECORDER_PROC = subprocess.Popen(
            args,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    proc = RECORDER_PROC
    deadline = time.time() + 3.0
    while time.time() < deadline:
        if proc.poll() is not None or "GRAVACAO_INICIADA" in read_recorder_log():
            break
        time.sleep(0.15)
    if proc.poll() is not None:
        message = recorder_failure_message(read_recorder_log(), proc.returncode)
        with STATE_LOCK:
            STATE["last_error"] = message
        return {"ok": False, "message": message, "status": get_recording_status()}
    return {"ok": True, "status": get_recording_status()}


def read_recorder_log() -> str:
    try:
        return RECORDER_LOG.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def recorder_failure_message(log_text: str, returncode: Optional[int]) -> str:
    if "TCC" in log_text:
        return (
            "O macOS bloqueou a captura do áudio da call. Ligue o Gravador Call Studio em Ajustes do Sistema › "
            "Privacidade e Segurança › Gravação do Áudio do Sistema e da Tela e abra o app de novo."
        )
    if returncode == -signal.SIGABRT:
        return (
            "O macOS encerrou o gravador ao pedir o microfone. Ligue o Gravador Call Studio em Ajustes do Sistema › "
            "Privacidade e Segurança › Microfone e abra o app de novo."
        )
    lines = [l for l in log_text.strip().splitlines() if l.strip()]
    detail = f": {lines[-1]}" if lines else "."
    return f"O gravador parou sem gravar áudio{detail}"


def session_has_audio(sdir: Path) -> bool:
    return any((sdir / f).exists() and (sdir / f).stat().st_size > 0 for f in RECORDED_AUDIO_FILES)


def wait_recorder_exit(timeout: float = 600.0) -> Optional[int]:
    proc = RECORDER_PROC
    pid_file = GRAVACOES_DIR / ".pid"
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc is not None:
            if proc.poll() is not None:
                return proc.returncode
        elif not pid_file.exists():
            return None
        time.sleep(0.5)
    return None


def finish_recording(session_name: Optional[str], auto_transcribe: bool, params: dict, projeto: Optional[str] = None):
    returncode = wait_recorder_exit()
    sdir = GRAVACOES_DIR / session_name if session_name else None
    if sdir is None or not sdir.exists() or not session_has_audio(sdir):
        with STATE_LOCK:
            STATE["last_error"] = recorder_failure_message(read_recorder_log(), returncode)
        return
    if projeto:
        (sdir / SESSION_PROJECT_FILE).write_text(projeto, encoding="utf-8")
    if not auto_transcribe:
        return
    try:
        start_transcription_thread(session_name, **params)
    except Exception as e:
        with STATE_LOCK:
            STATE["last_error"] = str(e)


@app.post("/api/record/stop")
def api_record_stop(req: RecordStopReq):
    st = get_recording_status()
    if not st["recording"]:
        return {"ok": False, "message": "Nenhuma gravação ativa no momento."}

    proc = subprocess.run([str(GRAVADOR_BIN), "stop"], capture_output=True, text=True, timeout=45)
    latest_file = GRAVACOES_DIR / "ultima_gravacao.txt"
    session_name = None
    if latest_file.exists():
        latest_path = Path(latest_file.read_text(encoding="utf-8").strip())
        session_name = latest_path.name

    with STATE_LOCK:
        params = {
            "mode": STATE["active_mode"],
            "language": STATE["active_language"],
            "participant_name": STATE["active_participant"],
            "participant_id": STATE["active_participant_id"],
            "multi_speaker": STATE["active_multi_speaker"],
            "selected_contact_ids": list(STATE["active_participant_ids"]),
        }
        projeto = STATE["active_projeto"]
    threading.Thread(
        target=finish_recording,
        args=(session_name, bool(req.auto_transcribe), params, projeto),
        daemon=True,
    ).start()

    return {
        "ok": True,
        "session": session_name,
        "auto_transcribe_started": bool(req.auto_transcribe and session_name),
        "stdout": proc.stdout.strip(),
    }


@app.post("/api/transcribe/{session_name}")
def api_transcribe(session_name: str, req: TranscribeReq):
    try:
        start_transcription_thread(
            session_name=session_name,
            mode=req.mode,
            language=req.language,
            participant_name=req.participant_name,
            participant_id=req.participant_id,
            multi_speaker=req.multi_speaker,
            selected_contact_ids=req.participant_ids,
            model_repo=req.model,
        )
        return {"ok": True, "session": session_name}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))


@app.post("/api/sessions/{session_name}/rename-speaker")
def api_rename_speaker(session_name: str, req: RenameSpeakerReq):
    """Renomeia todas as falas de um speaker (ex: Pessoa 1 -> Ana) e opcionalmente salva a voz em vozes/!"""
    sdir = (GRAVACOES_DIR / session_name).resolve()
    tr_file = sdir / "transcricao.json"
    if not str(sdir).startswith(str(GRAVACOES_DIR.resolve())) or not tr_file.exists():
        raise HTTPException(status_code=404, detail="Transcrição não encontrada.")

    new_name = req.new_name.strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="Nome inválido.")

    payload = json.loads(tr_file.read_text(encoding="utf-8"))
    segments = payload.get("segments", [])

    # Gera ou encontra contact_id para o novo nome
    contacts = bootstrap_contacts()
    existing = next((c for c in contacts if c["name"].lower() == new_name.lower()), None)
    new_id = existing["id"] if existing else (
        "".join(ch for ch in new_name.lower().replace(" ", "_") if ch.isalnum() or ch == "_")[:24] or f"contato_{int(time.time())}"
    )

    voice_saved = False
    if req.save_to_voicebank:
        voice_fname = f"{new_id}.m4a"
        voice_saved = export_voice_sample_from_session(
            session_dir=sdir,
            segments=segments,
            target_speaker_id=req.old_speaker_id,
            dst_m4a=VOZES_DIR / voice_fname,
        )
        if existing:
            if voice_saved:
                existing["voice_sample"] = voice_fname
        else:
            parts = [p for p in new_name.split() if p]
            initials = (parts[0][0] + (parts[1][0] if len(parts) > 1 else parts[0][1:2])).upper()
            palette = ["#38bdf8", "#c084fc", "#fbbf24", "#fb7185", "#14f195", "#60a5fa"]
            contacts.append({
                "id": new_id,
                "name": new_name,
                "role": "Reconhecido de Call",
                "initials": initials,
                "color": palette[len(contacts) % len(palette)],
                "is_self": False,
                "voice_sample": voice_fname if voice_saved else None,
            })
        CONTACTS_FILE.write_text(json.dumps(contacts, ensure_ascii=False, indent=2), encoding="utf-8")

    # Atualiza todos os segmentos daquele speaker
    for seg in segments:
        if seg.get("speaker_id") == req.old_speaker_id:
            seg["speaker_id"] = new_id
            seg["speaker"] = new_name

    payload["stats"] = compute_speaker_stats(segments)
    write_session_exports(sdir, payload)
    return {"ok": True, "voice_saved": voice_saved, "new_id": new_id, "transcript": payload}


@app.post("/api/sessions/{session_name}/swap-speakers")
def api_swap_speakers(session_name: str, req: SwapSpeakersReq):
    """Inverte todas as falas de 2 participantes e opcionalmente corrige as amostras em vozes/."""
    sdir = (GRAVACOES_DIR / session_name).resolve()
    tr_file = sdir / "transcricao.json"
    if not str(sdir).startswith(str(GRAVACOES_DIR.resolve())) or not tr_file.exists():
        raise HTTPException(status_code=404, detail="Transcrição não encontrada.")
    if not req.speaker_a_id or not req.speaker_b_id or req.speaker_a_id == req.speaker_b_id:
        raise HTTPException(status_code=400, detail="Selecione dois participantes diferentes.")

    payload = json.loads(tr_file.read_text(encoding="utf-8"))
    segments = payload.get("segments", [])
    contacts = bootstrap_contacts()

    def resolve_name(sid: str) -> str:
        c = next((x for x in contacts if x["id"] == sid), None)
        if c:
            return c["name"]
        seg = next((s for s in segments if s.get("speaker_id") == sid), None)
        return seg["speaker"] if seg else sid

    name_a = resolve_name(req.speaker_a_id)
    name_b = resolve_name(req.speaker_b_id)

    swapped_count = 0
    for seg in segments:
        sid = seg.get("speaker_id")
        if sid == req.speaker_a_id:
            seg["speaker_id"] = req.speaker_b_id
            seg["speaker"] = name_b
            swapped_count += 1
        elif sid == req.speaker_b_id:
            seg["speaker_id"] = req.speaker_a_id
            seg["speaker"] = name_a
            swapped_count += 1

    voices_updated = []
    if req.update_voicebank:
        backup_dir = VOZES_DIR / ".backup_orig"
        backup_dir.mkdir(parents=True, exist_ok=True)
        self_id = get_self_contact(contacts).get("id", "me")
        for sid in (req.speaker_a_id, req.speaker_b_id):
            if sid in (self_id, "me"):
                continue
            c = next((x for x in contacts if x["id"] == sid), None)
            fname = (c.get("voice_sample") if c else None) or f"{sid}.m4a"
            dst = VOZES_DIR / fname
            if dst.exists() and not (backup_dir / fname).exists():
                shutil.copy2(dst, backup_dir / fname)
            ok = export_voice_sample_from_session(
                session_dir=sdir,
                segments=segments,
                target_speaker_id=sid,
                dst_m4a=dst,
            )
            if ok:
                voices_updated.append(fname)
                if c and not c.get("voice_sample"):
                    c["voice_sample"] = fname
        CONTACTS_FILE.write_text(json.dumps(contacts, ensure_ascii=False, indent=2), encoding="utf-8")
        clear_voicebank_cache()

    payload["stats"] = compute_speaker_stats(segments)
    write_session_exports(sdir, payload)
    return {
        "ok": True,
        "swapped_count": swapped_count,
        "voices_updated": voices_updated,
        "transcript": payload,
    }


@app.post("/api/sessions/{session_name}/reassign-segment")
def api_reassign_segment(session_name: str, req: ReassignSegmentReq):
    """Corrige quem falou em uma fala isolada específica da transcrição."""
    sdir = (GRAVACOES_DIR / session_name).resolve()
    tr_file = sdir / "transcricao.json"
    if not str(sdir).startswith(str(GRAVACOES_DIR.resolve())) or not tr_file.exists():
        raise HTTPException(status_code=404, detail="Transcrição não encontrada.")

    payload = json.loads(tr_file.read_text(encoding="utf-8"))
    segments = payload.get("segments", [])
    if req.segment_index < 0 or req.segment_index >= len(segments):
        raise HTTPException(status_code=400, detail="Índice de fala inválido.")

    segments[req.segment_index]["speaker_id"] = req.speaker_id
    segments[req.segment_index]["speaker"] = req.speaker_name
    payload["stats"] = compute_speaker_stats(segments)
    write_session_exports(sdir, payload)
    return {"ok": True, "transcript": payload}


@app.get("/api/sessions")
def api_sessions(offset: int = 0, limit: Optional[int] = None):
    items = []
    if not GRAVACOES_DIR.exists():
        return {"sessions": [], "total": 0}

    dirs = [
        d
        for d in sorted(GRAVACOES_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
        if d.is_dir()
        and not d.name.startswith(".")
        and any((d / f).exists() for f in ("call_completa.m4a", "apenas_voce.m4a", "apenas_participantes.m4a"))
    ]
    total = len(dirs)
    offset = max(0, offset)
    page = dirs[offset:] if limit is None else dirs[offset : offset + max(0, limit)]

    for d in page:
        tr_file = d / "transcricao.json"
        tr_meta = None
        if tr_file.exists():
            try:
                tr = json.loads(tr_file.read_text(encoding="utf-8"))
                tr_meta = {
                    "model": tr.get("model"),
                    "mode": tr.get("mode"),
                    "audio_duration_sec": tr.get("audio_duration_sec"),
                    "elapsed_sec": tr.get("elapsed_sec"),
                    "speed_factor": tr.get("speed_factor"),
                    "stats": tr.get("stats"),
                }
            except Exception:
                pass

        total_mb = round(sum(f.stat().st_size for f in d.glob("*.m4a")) / (1024 * 1024), 1)
        items.append(
            {
                "id": d.name,
                "created_ts": int(d.stat().st_mtime),
                "has_transcript": tr_file.exists(),
                "dual_channel": (d / "apenas_voce.m4a").exists() and (d / "apenas_participantes.m4a").exists(),
                "size_mb": total_mb,
                "meta": tr_meta,
            }
        )
    return {"sessions": items, "total": total}


@app.get("/api/sessions/{session_name}")
def api_session_detail(session_name: str):
    sdir = (GRAVACOES_DIR / session_name).resolve()
    if not str(sdir).startswith(str(GRAVACOES_DIR.resolve())) or not sdir.is_dir():
        raise HTTPException(status_code=404, detail="Sessão não encontrada.")

    tr_json = None
    tr_file = sdir / "transcricao.json"
    if tr_file.exists():
        tr_json = json.loads(tr_file.read_text(encoding="utf-8"))

    audio_files = [f.name for f in sorted(sdir.glob("*.m4a"))]
    has_clean_audio = (sdir / "call_limpa.m4a").exists()
    preferred_audio = (
        "call_limpa.m4a"
        if has_clean_audio
        else ("call_completa.m4a" if (sdir / "call_completa.m4a").exists() else (audio_files[0] if audio_files else None))
    )

    return {
        "id": session_name,
        "has_transcript": tr_json is not None,
        "transcript": tr_json,
        "audio_files": audio_files,
        "has_clean_audio": has_clean_audio,
        "dual_channel": (sdir / "apenas_voce.m4a").exists() and (sdir / "apenas_participantes.m4a").exists(),
        "preferred_audio_url": f"/api/audio/{session_name}/{preferred_audio}?t={int((sdir / preferred_audio).stat().st_mtime)}" if preferred_audio else None,
        "has_txt": (sdir / "transcricao.txt").exists(),
        "has_md": (sdir / "transcricao.md").exists(),
        "ata_file": _ata_file(sdir),
        "ata_tarefas": _ata_tarefas(sdir),
    }


def _ata_tarefas(sdir: Path) -> Optional[list[dict]]:
    try:
        return json.loads((sdir / "ata.json").read_text(encoding="utf-8")).get("tarefas")
    except (OSError, json.JSONDecodeError):
        return None


def _ata_file(sdir: Path) -> Optional[str]:
    try:
        nome = json.loads((sdir / "ata.json").read_text(encoding="utf-8")).get("arquivo")
    except Exception:
        return None
    if not nome:
        return None
    raiz = REUNIOES_DIR.resolve()
    alvo = (REUNIOES_DIR / nome).resolve()
    return nome if alvo.is_relative_to(raiz) and alvo.is_file() else None


@app.delete("/api/sessions/{session_name}")
def api_delete_session(session_name: str):
    """Remove uma gravação e sua transcrição do disco local."""
    sdir = (GRAVACOES_DIR / session_name).resolve()
    if not str(sdir).startswith(str(GRAVACOES_DIR.resolve())) or sdir == GRAVACOES_DIR.resolve() or not sdir.is_dir():
        raise HTTPException(status_code=404, detail="Sessão não encontrada.")
    with STATE_LOCK:
        if STATE["transcribing"] and STATE["transcribe_session"] == session_name:
            raise HTTPException(status_code=409, detail="Aguarde a transcrição terminar antes de excluir.")
    shutil.rmtree(sdir)
    return {"ok": True, "deleted": session_name}


@app.post("/api/sessions/{session_name}/clean-echo")
def api_clean_echo(session_name: str):
    """Aplica Cancelamento de Eco Acústico (Streaming 6-Tap Wiener AEC) em SUBPROCESSO ISOLADO (0 MB retidos no servidor!)."""
    sdir = (GRAVACOES_DIR / session_name).resolve()
    mic_p = sdir / "apenas_voce.m4a"
    sys_p = sdir / "apenas_participantes.m4a"
    if not str(sdir).startswith(str(GRAVACOES_DIR.resolve())) or not (mic_p.exists() and sys_p.exists()):
        raise HTTPException(status_code=400, detail="Sessão precisa ter os 2 canais (apenas_voce.m4a e apenas_participantes.m4a).")

    cmd = bg_worker_cmd([sys.executable, str(BACKEND_DIR / "aec.py"), str(sdir)])
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        err = (proc.stderr.strip().splitlines() or ["Falha ao remover eco."])[-1]
        raise HTTPException(status_code=500, detail=err)

    info = {"bleed_detected": True, "corr": 0.0, "lag_ms": 0.0, "erle_db": 0.0}
    for ln in proc.stdout.splitlines():
        if ln.startswith("@@AEC@@"):
            try:
                info = json.loads(ln[len("@@AEC@@"):])
            except Exception:
                pass
    return {"ok": True, "aec": info, "preferred_audio_url": f"/api/audio/{session_name}/call_limpa.m4a?t={int(time.time())}"}


@app.get("/api/sessions/{session_name}/export/{fmt}")
def api_export(session_name: str, fmt: str):
    sdir = (GRAVACOES_DIR / session_name).resolve()
    if not str(sdir).startswith(str(GRAVACOES_DIR.resolve())) or not sdir.is_dir():
        raise HTTPException(status_code=404, detail="Sessão não encontrada.")
    fname = "transcricao.md" if fmt == "md" else "transcricao.txt"
    fpath = sdir / fname
    if not fpath.exists():
        raise HTTPException(status_code=404, detail="Transcrição ainda não gerada.")
    return FileResponse(fpath, filename=f"{session_name}_{fname}", media_type="text/plain; charset=utf-8")


ATA_SCHEMA = {
    "type": "object",
    "properties": {
        "titulo": {"type": "string"},
        "cliente": {"type": "string"},
        "participantes": {"type": "array", "items": {"type": "string"}},
        "resumo_curto": {"type": "string"},
        "corpo_markdown": {"type": "string"},
        "tarefas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "descricao": {"type": "string"},
                    "responsavel": {"type": "string"},
                    "prazo": {"type": "string"},
                    "minuto": {"type": "string"},
                    "trecho": {"type": "string"},
                },
                "required": ["descricao", "responsavel", "prazo", "minuto", "trecho"],
            },
        },
    },
    "required": ["titulo", "cliente", "participantes", "resumo_curto", "corpo_markdown", "tarefas"],
}
NAO_IDENTIFICADO = "não identificado"
SEM_PRAZO = "sem prazo"
TAREFAS_INICIO = "<!-- tarefas:inicio -->"
TAREFAS_FIM = "<!-- tarefas:fim -->"
SEM_PROJETO = "_sem_projeto"
SESSION_PROJECT_FILE = "projeto.txt"
INDICE_NOME = "INDICE_REUNIOES.md"


def list_projects() -> list[str]:
    if not REUNIOES_DIR.is_dir():
        return []
    return sorted(p.name for p in REUNIOES_DIR.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))


def session_project(sdir: Path) -> Optional[str]:
    try:
        nome = (sdir / SESSION_PROJECT_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return nome if nome in list_projects() else None


@app.get("/api/projects")
def api_projects():
    return {"projects": list_projects()}


def ata_schema(projetos: list[str]) -> dict:
    schema = json.loads(json.dumps(ATA_SCHEMA))
    if projetos:
        schema["properties"]["projeto"] = {"type": "string", "enum": projetos + [SEM_PROJETO]}
        schema["required"].append("projeto")
    return schema


def find_claude_cli() -> Optional[str]:
    custom = os.environ.get("GRAVADOR_CLAUDE_BIN", "").strip()
    if custom and Path(custom).is_file():
        return custom
    found = shutil.which("claude")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "claude"
    return str(local) if local.is_file() else None


def build_ata_prompt(transcript: dict, self_name: str, projetos: list[str]) -> str:
    if transcript.get("mode") == "ingles":
        tarefa = (
            "Analise esta transcrição da minha aula de inglês e gere: 1) Resumo do que foi ensinado e dever de casa; "
            "2) Tabela de erros de gramática (Como falei ❌ vs Forma correta ✅); 3) Vocabulário e treinos práticos. "
            "Deixe tarefas como lista vazia."
        )
    else:
        tarefa = (
            "Analise esta transcrição de reunião e gere uma Ata Executiva com as seções "
            "## Resumo Executivo e Regras de Negócio e ## Decisões. Em cada decisão, cite o [timestamp]. "
            "Não escreva seção de tarefas no corpo_markdown: as tarefas vão só no campo tarefas, como sugestões "
            "que eu vou confirmar depois. Em tarefas, liste cada ação combinada ou pedida na reunião com: "
            "descricao (curta, no infinitivo); "
            f"responsavel (só quando a fala diz claramente quem vai fazer, com o nome como aparece na transcrição; "
            f"eu sou {self_name}; se não estiver claro, \"{NAO_IDENTIFICADO}\"); "
            f"prazo (só se foi dito, senão \"{SEM_PRAZO}\"); "
            "minuto (o timestamp da fala onde a tarefa aparece, no formato mm:ss, sem colchetes); "
            "trecho (cópia literal de uma parte dessa fala, até 200 caracteres, sem corrigir nem resumir). "
            "Não invente o que não foi dito."
        )
    regras = (
        "Responda em português do Brasil. Preencha: titulo (curto, sem data), cliente (empresa ou projeto "
        "principal citado, ou \"não identificado\"), participantes (nomes como aparecem na transcrição), "
        "resumo_curto (1 ou 2 frases para o índice de reuniões) e "
        "corpo_markdown (só as seções, sem título nem cabeçalho)."
    )
    if projetos:
        regras += (
            f" Preencha também projeto, escolhendo um destes: {', '.join(projetos)}. Se a reunião tratar de mais "
            f"de um, escolha o principal; se não der para saber, use {SEM_PROJETO}."
        )
    body = "\n".join(f"[{s.get('timestamp', '')}] {s.get('speaker', '')}: {s.get('text', '')}" for s in transcript.get("segments", []))
    return f"{tarefa}\n\n{regras}\n\nTranscrição:\n{body}\n"


def slugify(text: str) -> str:
    import re
    import unicodedata

    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "_", norm).strip("_")[:60] or "sem_titulo"


def _celula(texto: str) -> str:
    return " ".join(str(texto).split()).replace("|", "/")


def notify_ata_pronta(info: dict) -> None:
    if not os.access(HOOK_ATA_PRONTA, os.X_OK):
        return

    def run():
        try:
            subprocess.run([str(HOOK_ATA_PRONTA)], input=json.dumps(info, ensure_ascii=False), text=True,
                           capture_output=True, timeout=60)
        except (subprocess.SubprocessError, OSError):
            pass

    threading.Thread(target=run, daemon=True).start()


def update_index(linha: str, rel_anterior: Optional[str]) -> None:
    """Acrescenta a linha da ata no índice; ao gerar a ata de novo, troca a linha da ata anterior."""
    indice = REUNIOES_DIR / INDICE_NOME
    cabecalho = (
        "# Índice de reuniões\n\n"
        "| Data | Projeto / Assunto | Participantes | Resumo | Arquivo da Ata |\n"
        "| :--- | :--- | :--- | :--- | :--- |\n"
    )
    with INDICE_LOCK:
        linhas = indice.read_text(encoding="utf-8").splitlines() if indice.exists() else cabecalho.splitlines()
        alvo = f"]({quote(rel_anterior)})" if rel_anterior else None
        pos = next((i for i, l in enumerate(linhas) if alvo and l.startswith("|") and alvo in l), None)
        if pos is not None:
            linhas[pos] = linha
        else:
            ultima = max((i for i, l in enumerate(linhas) if l.startswith("|")), default=None)
            if ultima is None:
                linhas += [""] + cabecalho.splitlines()
                ultima = len(linhas) - 1
            linhas.insert(ultima + 1, linha)
        indice.write_text("\n".join(linhas) + "\n", encoding="utf-8")


def _linha(texto) -> str:
    return " ".join(str(texto or "").split())


def _normaliza(texto: str) -> str:
    texto = "".join(c for c in unicodedata.normalize("NFKD", texto.lower()) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w\s]", " ", texto).split())


def _segundos(minuto: str) -> Optional[float]:
    partes = minuto.strip("[] ").split(":")
    if not 2 <= len(partes) <= 3 or not all(p.isdigit() for p in partes):
        return None
    total = 0
    for p in partes:
        total = total * 60 + int(p)
    return float(total)


def trecho_confere(transcript: dict, minuto: str, trecho: str) -> bool:
    """O trecho citado pelo Claude existe na transcrição, perto do minuto informado?"""
    pedacos = [p for p in (_normaliza(x) for x in re.split(r"\.\.\.|…", trecho)) if p]
    if not pedacos:
        return False
    t = _segundos(minuto)
    segs = [s for s in transcript.get("segments", []) if t is None or abs(float(s.get("start") or 0) - t) <= 90]
    texto = _normaliza(" ".join(s.get("text", "") for s in segs))
    return all(p in texto for p in pedacos)


def preparar_tarefas(transcript: dict, ata: dict) -> list[dict]:
    tarefas = []
    for t in ata.get("tarefas") or []:
        descricao = _linha(t.get("descricao"))
        if not descricao:
            continue
        minuto = _linha(t.get("minuto")).strip("[]")
        trecho = _linha(t.get("trecho"))
        tarefas.append({
            "id": len(tarefas) + 1,
            "descricao": descricao,
            "responsavel": _linha(t.get("responsavel")) or NAO_IDENTIFICADO,
            "prazo": _linha(t.get("prazo")) or SEM_PRAZO,
            "minuto": minuto,
            "trecho": trecho,
            "trecho_ok": trecho_confere(transcript, minuto, trecho),
            "status": "sugerida",
        })
    return tarefas


def _tarefa_md(n: int, t: dict) -> str:
    minuto = f" · [{t['minuto']}]" if t.get("minuto") else ""
    linha = f"{n}. **{t['descricao']}** · responsável: {t['responsavel']} · prazo: {t['prazo']}{minuto}"
    if t.get("trecho"):
        aviso = "" if t.get("trecho_ok") else " ⚠ _trecho não encontrado na transcrição_"
        linha += f"\n   > \"{t['trecho']}\"{aviso}"
    return linha


def render_tarefas_md(tarefas: list[dict]) -> str:
    """Seção de tarefas da ata: as confirmadas na tela e as sugestões do Claude ainda sem confirmação."""
    confirmadas = [t for t in tarefas if t.get("status") == "confirmada"]
    sugeridas = [t for t in tarefas if t.get("status") == "sugerida"]
    partes = [TAREFAS_INICIO]
    if confirmadas:
        partes += ["## Tarefas confirmadas", "", *(_tarefa_md(n, t) for n, t in enumerate(confirmadas, 1)), ""]
    if sugeridas or not confirmadas:
        partes += ["## Tarefas a confirmar", ""]
        if sugeridas:
            partes += [
                "_Sugestões do Claude a partir da transcrição, ainda não confirmadas. "
                "Confirme, corrija ou descarte cada uma na tela do Gravador._",
                "",
                *(_tarefa_md(n, t) for n, t in enumerate(sugeridas, 1)),
                "",
            ]
        else:
            partes += ["_Todas as sugestões foram descartadas._" if tarefas else "_Nenhuma tarefa sugerida._", ""]
    partes.append(TAREFAS_FIM)
    return "\n".join(partes) + "\n"


def atualizar_secao_tarefas(arquivo: Path, tarefas: list[dict]) -> None:
    md = arquivo.read_text(encoding="utf-8")
    bloco = render_tarefas_md(tarefas).rstrip("\n")
    ini, fim = md.find(TAREFAS_INICIO), md.find(TAREFAS_FIM)
    if ini != -1 and fim > ini:
        md = md[:ini] + bloco + md[fim + len(TAREFAS_FIM):]
    else:
        md = md.rstrip("\n") + "\n\n" + bloco + "\n"
    arquivo.write_text(md, encoding="utf-8")


def render_ata(session_name: str, transcript: dict, ata: dict, tarefas: list[dict]) -> tuple[str, str, str, str]:
    stamp = session_name.removeprefix("call_")
    data_iso = stamp[:10] if len(stamp) >= 10 else time.strftime("%Y-%m-%d")
    hora = stamp[11:16].replace("-", ":") if len(stamp) >= 16 else ""
    y, m, d = (data_iso.split("-") + ["", "", ""])[:3]
    dur = int(transcript.get("audio_duration_sec") or 0)
    tipo = "aula_ingles" if transcript.get("mode") == "ingles" else "reuniao"
    cabecalho = "📚 Aula de Inglês" if tipo == "aula_ingles" else "📋 Ata de Reunião"
    titulo = ata["titulo"].strip()
    participantes = ", ".join(p.strip() for p in ata.get("participantes", []) if p.strip()) or "não identificado"

    md = (
        f"# {cabecalho} — {titulo}\n\n"
        f"- **Cliente/Projeto:** {ata['cliente'].strip()}\n"
        f"- **Data:** {d}/{m}/{y}{f' ({hora})' if hora else ''}\n"
        f"- **Duração:** {dur // 60}m{dur % 60:02d}s\n"
        f"- **Gravação:** `{session_name}`\n"
        f"- **Participantes:** {participantes}\n\n"
        "---\n\n"
        f"{ata['corpo_markdown'].strip()}\n"
    )
    if tipo == "reuniao":
        md += "\n" + render_tarefas_md(tarefas)
    nome = f"{data_iso}_{tipo}_{slugify(titulo)}.md"
    return nome, md, f"{d}/{m}/{y}", participantes


@app.post("/api/sessions/{session_name}/ata")
def api_generate_ata(session_name: str):
    """Gera a ata com o `claude` do próprio usuário (Claude Code) e salva em reunioes/."""
    sdir = (GRAVACOES_DIR / session_name).resolve()
    if not str(sdir).startswith(str(GRAVACOES_DIR.resolve())) or not sdir.is_dir():
        raise HTTPException(status_code=404, detail="Sessão não encontrada.")
    tr_file = sdir / "transcricao.json"
    if not tr_file.exists():
        raise HTTPException(status_code=400, detail="Transcreva a gravação antes de gerar a ata.")

    claude_bin = find_claude_cli()
    if not claude_bin:
        raise HTTPException(
            status_code=501,
            detail="Claude Code (comando `claude`) não encontrado. Instale e faça login, ou use o botão Copiar p/ IA.",
        )

    with ATA_LOCK:
        if session_name in ATA_EM_ANDAMENTO:
            raise HTTPException(status_code=409, detail="A ata desta gravação já está sendo gerada.")
        ATA_EM_ANDAMENTO.add(session_name)

    try:
        transcript = json.loads(tr_file.read_text(encoding="utf-8"))
        if not transcript.get("segments"):
            raise HTTPException(status_code=400, detail="A transcrição está vazia.")
        self_name = get_self_contact(bootstrap_contacts()).get("name") or "Você"
        projetos = list_projects()
        prompt = build_ata_prompt(transcript, self_name, projetos)

        cmd = [
            claude_bin, "-p",
            "--model", os.environ.get("GRAVADOR_CLAUDE_MODEL", "sonnet"),
            "--output-format", "json",
            "--json-schema", json.dumps(ata_schema(projetos)),
            "--tools", "",
            "--strict-mcp-config",
            "--settings", json.dumps({"disableAllHooks": True}),
            "--no-session-persistence",
        ]
        workdir = Path(tempfile.gettempdir()) / "gravador-ata"
        workdir.mkdir(exist_ok=True)
        try:
            proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=600, cwd=workdir)
        except subprocess.TimeoutExpired:
            raise HTTPException(status_code=504, detail="O Claude demorou mais de 10 minutos. Tente de novo.")

        try:
            out = json.loads(proc.stdout)
        except json.JSONDecodeError:
            out = {}
        ata = out.get("structured_output")
        if proc.returncode != 0 or out.get("is_error") or not isinstance(ata, dict):
            motivo = (out.get("result") or proc.stderr or proc.stdout or "sem detalhes").strip()[:300]
            raise HTTPException(status_code=502, detail=f"O Claude não gerou a ata: {motivo}")

        tarefas = preparar_tarefas(transcript, ata) if transcript.get("mode") != "ingles" else []
        nome, md, data_br, participantes = render_ata(session_name, transcript, ata, tarefas)
        projeto = session_project(sdir) or (
            ata.get("projeto") if ata.get("projeto") in projetos else (SEM_PROJETO if projetos else "")
        )
        pasta = REUNIOES_DIR / projeto if projeto else REUNIOES_DIR
        pasta.mkdir(parents=True, exist_ok=True)
        destino = pasta / nome
        n = 2
        while destino.exists():
            destino = pasta / f"{Path(nome).stem}_{n}.md"
            n += 1
        destino.write_text(md, encoding="utf-8")
        rel = destino.relative_to(REUNIOES_DIR).as_posix()
        rel_anterior = _ata_file(sdir)
        with TAREFAS_LOCK:
            (sdir / "ata.json").write_text(
                json.dumps({"arquivo": rel, "tarefas": tarefas}, ensure_ascii=False, indent=2), encoding="utf-8"
            )

        assunto = f"**{projeto}** — {ata['titulo']}" if projeto and projeto != SEM_PROJETO else ata["titulo"]
        linha = (
            f"| {data_br} | {_celula(assunto)} | {_celula(participantes)} | {_celula(ata.get('resumo_curto', ''))} "
            f"| [{destino.name}]({quote(rel)}) |"
        )
        update_index(linha, rel_anterior)
        notify_ata_pronta({
            "projeto": projeto if projeto != SEM_PROJETO else "",
            "titulo": ata["titulo"],
            "data": data_br,
            "resumo_curto": ata.get("resumo_curto", ""),
            "arquivo": str(destino),
        })
        return {"ok": True, "arquivo": rel, "tarefas": tarefas}
    finally:
        with ATA_LOCK:
            ATA_EM_ANDAMENTO.discard(session_name)


class TarefaReq(BaseModel):
    acao: str
    descricao: Optional[str] = None
    responsavel: Optional[str] = None
    prazo: Optional[str] = None


@app.patch("/api/sessions/{session_name}/ata/tarefas/{tarefa_id}")
def api_update_tarefa(session_name: str, tarefa_id: int, req: TarefaReq):
    """Confirma (com ou sem correção), descarta ou volta para sugestão uma tarefa da ata."""
    sdir = (GRAVACOES_DIR / session_name).resolve()
    if not str(sdir).startswith(str(GRAVACOES_DIR.resolve())) or not sdir.is_dir():
        raise HTTPException(status_code=404, detail="Sessão não encontrada.")
    if req.acao not in {"confirmar", "descartar", "reabrir"}:
        raise HTTPException(status_code=400, detail="Ação inválida.")
    with ATA_LOCK:
        if session_name in ATA_EM_ANDAMENTO:
            raise HTTPException(status_code=409, detail="A ata desta gravação está sendo gerada de novo.")

    with TAREFAS_LOCK:
        ata_json = sdir / "ata.json"
        try:
            info = json.loads(ata_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise HTTPException(status_code=404, detail="Gere a ata antes.")
        tarefas = info.get("tarefas") or []
        tarefa = next((t for t in tarefas if t.get("id") == tarefa_id), None)
        if tarefa is None:
            raise HTTPException(status_code=404, detail="Tarefa não encontrada.")

        if req.acao == "confirmar":
            novos = {}
            if req.descricao is not None:
                novos["descricao"] = _linha(req.descricao)
                if not novos["descricao"]:
                    raise HTTPException(status_code=400, detail="A descrição não pode ficar vazia.")
            if req.responsavel is not None:
                novos["responsavel"] = _linha(req.responsavel) or NAO_IDENTIFICADO
            if req.prazo is not None:
                novos["prazo"] = _linha(req.prazo) or SEM_PRAZO
            mudou = {k: v for k, v in novos.items() if v != tarefa.get(k)}
            if mudou and "sugerido" not in tarefa:
                tarefa["sugerido"] = {k: tarefa.get(k) for k in ("descricao", "responsavel", "prazo")}
            tarefa.update(mudou)
            tarefa["status"] = "confirmada"
        else:
            tarefa["status"] = "descartada" if req.acao == "descartar" else "sugerida"

        rel = _ata_file(sdir)
        if rel:
            atualizar_secao_tarefas(REUNIOES_DIR / rel, tarefas)
        ata_json.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "tarefas": tarefas, "md_atualizado": bool(rel)}


@app.get("/api/audio/{session_name}/{filename}")
def api_audio(session_name: str, filename: str):
    fpath = (GRAVACOES_DIR / session_name / filename).resolve()
    if not str(fpath).startswith(str(GRAVACOES_DIR.resolve())) or not fpath.is_file():
        raise HTTPException(status_code=404, detail="Áudio não encontrado.")
    return FileResponse(fpath, media_type="audio/mp4")


@app.get("/api/contacts")
def api_contacts():
    contacts = bootstrap_contacts()
    return {"contacts": [enrich_contact(c) for c in contacts]}


def _find_style_reference(exclude_contact_id: str) -> Optional[Path]:
    """Usa o avatar do perfil principal (is_self) como referência visual de estilo para manter o time padronizado."""
    contacts = bootstrap_contacts()
    owner = next((c for c in contacts if c.get("is_self")), None)
    if not owner or owner.get("id") == exclude_contact_id:
        return None
    owner_dir = AVATARS_DIR / owner["id"]
    if not owner_dir.is_dir():
        return None
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        cand = owner_dir / f"idle{ext}"
        if cand.is_file():
            return cand
    return None


@app.post("/api/contacts")
async def api_create_contact(
    name: str = Form(...),
    role: str = Form("Participante"),
    color: str = Form("#38bdf8"),
    stylize: bool = Form(False),
    style: str = Form("sticker"),
    avatar: Optional[UploadFile] = File(None),
):
    contacts = bootstrap_contacts()
    cid = "".join(ch for ch in name.lower().replace(" ", "_") if ch.isalnum() or ch == "_")[:24] or f"pessoa_{int(time.time())}"
    if any(c["id"] == cid for c in contacts):
        cid = f"{cid}_{int(time.time()) % 1000}"

    parts = [p for p in name.strip().split() if p]
    initials = (parts[0][0] + (parts[1][0] if len(parts) > 1 else parts[0][1:2])).upper()

    new_c = {
        "id": cid,
        "name": name.strip(),
        "role": role.strip(),
        "initials": initials,
        "color": color,
        "is_self": False,
        "voice_sample": None,
    }
    contacts.append(new_c)
    CONTACTS_FILE.write_text(json.dumps(contacts, ensure_ascii=False, indent=2), encoding="utf-8")

    generated_info = None
    if avatar and avatar.filename:
        cdir = AVATARS_DIR / cid
        cdir.mkdir(parents=True, exist_ok=True)
        ext = Path(avatar.filename).suffix.lower() or ".jpg"
        if ext not in (".jpg", ".jpeg", ".png", ".webp"):
            ext = ".jpg"
        data = await avatar.read()
        env = read_env_keys()
        if stylize and (env["GEMINI_API_KEY"] or env["OPENAI_API_KEY"]):
            import tempfile
            from gerar_avatar import generate_avatar_pair

            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
                tmp.write(data)
                tmp_path = Path(tmp.name)
            try:
                generated_info = await asyncio.to_thread(
                    generate_avatar_pair,
                    photo_path=tmp_path,
                    out_dir=cdir,
                    style=style,
                    provider="auto",
                    gemini_key=env["GEMINI_API_KEY"],
                    openai_key=env["OPENAI_API_KEY"],
                    style_ref_path=_find_style_reference(cid),
                )
            except Exception as exc:
                # Salva a foto crua como fallback para não perder o cadastro
                (cdir / f"idle{ext}").write_bytes(data)
                return {
                    "ok": True,
                    "contact": enrich_contact(new_c),
                    "warning": f"Contato salvo com foto original (erro ao estilizar: {exc})",
                }
            finally:
                tmp_path.unlink(missing_ok=True)
        else:
            (cdir / f"idle{ext}").write_bytes(data)

    return {"ok": True, "contact": enrich_contact(new_c), "generated": generated_info}


@app.post("/api/contacts/{contact_id}/avatar")
async def api_upload_avatar(
    contact_id: str,
    slot: str = Form("idle"),
    file: UploadFile = File(...),
):
    if slot not in ("idle", "blink", "mid", "ooh", "wide"):
        raise HTTPException(status_code=400, detail="Slot inválido.")
    cdir = (AVATARS_DIR / contact_id).resolve()
    if not str(cdir).startswith(str(AVATARS_DIR.resolve())):
        raise HTTPException(status_code=400, detail="ID inválido.")
    cdir.mkdir(parents=True, exist_ok=True)
    # Limpa extensões anteriores daquele slot
    for old in cdir.glob(f"{slot}.*"):
        old.unlink(missing_ok=True)
    ext = Path(file.filename or "img.jpg").suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".jpg"
    (cdir / f"{slot}{ext}").write_bytes(await file.read())
    contacts = bootstrap_contacts()
    match = next((c for c in contacts if c["id"] == contact_id), None)
    return {"ok": True, "contact": enrich_contact(match) if match else None}


@app.delete("/api/contacts/{contact_id}")
def api_delete_contact(contact_id: str):
    """Remove um contato cadastrado (protege o perfil próprio e Equipe)."""
    contacts = bootstrap_contacts()
    target = next((c for c in contacts if c["id"] == contact_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Contato não encontrado.")
    if target.get("is_self") or contact_id == "equipe":
        raise HTTPException(status_code=400, detail="Este perfil padrão não pode ser excluído.")

    contacts = [c for c in contacts if c["id"] != contact_id]
    CONTACTS_FILE.write_text(json.dumps(contacts, ensure_ascii=False, indent=2), encoding="utf-8")

    cdir = (AVATARS_DIR / contact_id).resolve()
    if str(cdir).startswith(str(AVATARS_DIR.resolve())) and cdir.exists():
        shutil.rmtree(cdir, ignore_errors=True)
    clear_voicebank_cache()
    return {"ok": True, "deleted": contact_id}


@app.get("/api/avatar-prompts")
def api_avatar_prompts():
    """Retorna os prompts oficiais embutidos para geração de avatares animados (BYOK ou manual)."""
    from gerar_avatar import STYLE_PROMPTS, STYLE_REF_ADDENDUM, BLINK_PROMPT, MID_PROMPT, TALK_PROMPT

    return {
        "styles": STYLE_PROMPTS,
        "style_ref_addendum": STYLE_REF_ADDENDUM,
        "frames": {
            "blink": BLINK_PROMPT,
            "mid": MID_PROMPT,
            "wide": TALK_PROMPT,
        },
    }


@app.post("/api/contacts/{contact_id}/generate-avatar")
async def api_generate_avatar(
    contact_id: str,
    style: str = Form("sticker"),
    provider: str = Form("auto"),
    file: UploadFile = File(...),
):
    """Gera avatar animado (calado + falando) via BYOK (Gemini ou OpenAI do .env do próprio usuário)."""
    cdir = (AVATARS_DIR / contact_id).resolve()
    if not str(cdir).startswith(str(AVATARS_DIR.resolve())):
        raise HTTPException(status_code=400, detail="ID inválido.")

    env = read_env_keys()
    if not env["GEMINI_API_KEY"] and not env["OPENAI_API_KEY"]:
        raise HTTPException(
            status_code=400,
            detail="Configure sua GEMINI_API_KEY ou OPENAI_API_KEY em Chaves BYOK abaixo para gerar avatares com IA.",
        )

    import tempfile
    from gerar_avatar import generate_avatar_pair

    ext = Path(file.filename or "photo.jpg").suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".jpg"

    raw_bytes = await file.read()
    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
        tmp.write(raw_bytes)
        tmp_path = Path(tmp.name)

    try:
        info = await asyncio.to_thread(
            generate_avatar_pair,
            photo_path=tmp_path,
            out_dir=cdir,
            style=style,
            provider=provider,
            gemini_key=env["GEMINI_API_KEY"],
            openai_key=env["OPENAI_API_KEY"],
            style_ref_path=_find_style_reference(contact_id),
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    finally:
        tmp_path.unlink(missing_ok=True)

    contacts = bootstrap_contacts()
    match = next((c for c in contacts if c["id"] == contact_id), None)
    return {"ok": True, "generated": info, "contact": enrich_contact(match) if match else None}


@app.get("/api/avatars/{path:path}")
def api_serve_avatar(path: str):
    fpath = (AVATARS_DIR / path).resolve()
    if not str(fpath).startswith(str(AVATARS_DIR.resolve())) or not fpath.is_file():
        raise HTTPException(status_code=404, detail="Avatar não encontrado.")
    return FileResponse(fpath)


@app.get("/api/voices/{filename}")
def api_serve_voice(filename: str):
    fpath = (VOZES_DIR / filename).resolve()
    if not str(fpath).startswith(str(VOZES_DIR.resolve())) or not fpath.is_file():
        raise HTTPException(status_code=404, detail="Amostra de voz não encontrada.")
    return FileResponse(fpath, media_type="audio/mp4")


def list_stage_scenes() -> list[dict]:
    scenes = [
        {"id": "cyber", "name": "💻 Console", "url": None, "group": "Básicos"},
    ]
    scene_groups = {
        "magia": "Básicos", "podcast": "Básicos", "lofi": "Básicos",
        "mar": "Natureza", "praia": "Natureza", "floresta": "Natureza", "jardim-japones": "Natureza",
        "restaurante": "Ambientes", "biblioteca": "Ambientes", "escritorio": "Ambientes",
        "cidade-cyberpunk": "Ambientes", "espaco": "Ambientes",
    }
    builtins = [
        ("magia", "🏰 Salão Mágico"),
        ("podcast", "🎙️ Podcast Neon"),
        ("lofi", "☕ Café Lo-Fi"),
        ("mar", "🌊 Fundo do Mar"),
        ("restaurante", "🍽️ Restaurante"),
        ("espaco", "🚀 Espaço"),
        ("cidade-cyberpunk", "🌃 Cidade Cyberpunk"),
        ("praia", "🏖️ Praia"),
        ("biblioteca", "📚 Biblioteca"),
        ("floresta", "🌲 Floresta"),
        ("jardim-japones", "🌸 Jardim Japonês"),
        ("escritorio", "🏠 Escritório"),
    ]
    for sid, label in builtins:
        for ext in (".jpg", ".png", ".webp", ".svg"):
            fpath = SCENES_DIR / f"{sid}{ext}"
            if fpath.exists():
                scenes.append({"id": sid, "name": label, "group": scene_groups.get(sid, "Básicos"), "url": f"/assets/scenes/{sid}{ext}?t={int(fpath.stat().st_mtime)}"})
                break

    if BACKGROUNDS_DIR.is_dir():
        image_exts = (".jpg", ".jpeg", ".png", ".webp")

        def personal_scene(cf: Path, group: str, scene_id: str, rel: str) -> dict:
            label = "Meu Fundo" if cf.stem == "custom" else cf.stem.removeprefix("meu-").replace("-", " ").strip().title() or "Meu Fundo"
            return {"id": scene_id, "name": f"🖼️ {label}", "group": group,
                    "url": f"/api/backgrounds/{urllib.parse.quote(rel)}?t={int(cf.stat().st_mtime)}"}

        def slug(text: str) -> str:
            return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "x"

        folders = sorted((d for d in BACKGROUNDS_DIR.iterdir() if d.is_dir() and not d.name.startswith(".")), key=lambda d: d.name.lower())
        for folder in folders:
            for cf in sorted(folder.iterdir(), key=lambda f: f.name.lower()):
                if cf.suffix.lower() in image_exts and not cf.name.startswith("."):
                    scenes.append(personal_scene(cf, folder.name, f"meu-{slug(folder.name)}--{slug(cf.stem.removeprefix('meu-'))}", f"{folder.name}/{cf.name}"))
        for cf in sorted(BACKGROUNDS_DIR.iterdir(), key=lambda f: f.stat().st_mtime):
            if cf.is_file() and cf.suffix.lower() in image_exts and not cf.name.startswith("."):
                scenes.append(personal_scene(cf, "Meus fundos", cf.stem, cf.name))
    return scenes


@app.get("/api/scenes")
def api_get_scenes():
    s = load_settings()
    return {"active": s.get("stage_scene", "magia"), "scenes": list_stage_scenes()}


@app.post("/api/scenes/upload")
async def api_upload_scene(file: UploadFile = File(...)):
    """Permite subir qualquer imagem personalizada como cenário do palco (salva localmente em vozes/backgrounds/)."""
    BACKGROUNDS_DIR.mkdir(parents=True, exist_ok=True)
    original = Path(file.filename or "bg.jpg")
    ext = original.suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".jpg"
    slug = re.sub(r"[^a-z0-9]+", "-", original.stem.lower()).strip("-")[:30] or "fundo"
    scene_id = f"meu-{slug}"
    for old in BACKGROUNDS_DIR.glob(f"{scene_id}.*"):
        old.unlink(missing_ok=True)
    (BACKGROUNDS_DIR / f"{scene_id}{ext}").write_bytes(await file.read())
    s = load_settings()
    s["stage_scene"] = scene_id
    save_settings(s)
    return {"ok": True, "active": scene_id, "scenes": list_stage_scenes()}


@app.get("/api/backgrounds/{filename:path}")
def api_serve_background(filename: str):
    fpath = (BACKGROUNDS_DIR / filename).resolve()
    if not str(fpath).startswith(str(BACKGROUNDS_DIR.resolve())) or not fpath.is_file():
        raise HTTPException(status_code=404, detail="Fundo não encontrado.")
    return FileResponse(fpath)


@app.get("/assets/scenes/{filename}")
def api_serve_builtin_scene(filename: str):
    fpath = (SCENES_DIR / filename).resolve()
    if not str(fpath).startswith(str(SCENES_DIR.resolve())) or not fpath.is_file():
        raise HTTPException(status_code=404, detail="Cenário não encontrado.")
    media = "image/svg+xml" if fpath.suffix.lower() == ".svg" else None
    return FileResponse(fpath, media_type=media)


@app.get("/api/settings")
def api_get_settings():
    s = load_settings()
    env = read_env_keys()
    return {
        "settings": s,
        "models": AVAILABLE_MODELS,
        "scenes": list_stage_scenes(),
        "byok": {
            "has_gemini_key": bool(env["GEMINI_API_KEY"]),
            "has_openai_key": bool(env["OPENAI_API_KEY"]),
            "has_groq_key": bool(env["GROQ_API_KEY"]),
        },
    }


@app.post("/api/settings")
def api_save_settings(req: SettingsUpdateReq):
    s = load_settings()
    for field in ("model", "mode", "language", "auto_transcribe", "user_name", "stage_scene"):
        val = getattr(req, field)
        if val is not None:
            s[field] = val.strip() if isinstance(val, str) else val
    save_settings(s)

    # Sincroniza o nome próprio no perfil is_self de vozes/contacts.json
    if req.user_name is not None and req.user_name.strip():
        clean_name = req.user_name.strip()
        contacts = bootstrap_contacts()
        for c in contacts:
            if c.get("is_self"):
                c["name"] = clean_name
                parts = [p for p in clean_name.split() if p]
                c["initials"] = (parts[0][0] + (parts[1][0] if len(parts) > 1 else parts[0][1:2])).upper()
                break
        CONTACTS_FILE.write_text(json.dumps(contacts, ensure_ascii=False, indent=2), encoding="utf-8")

    env_updates = {}
    if req.gemini_api_key is not None:
        env_updates["GEMINI_API_KEY"] = req.gemini_api_key
    if req.openai_api_key is not None:
        env_updates["OPENAI_API_KEY"] = req.openai_api_key
    if req.groq_api_key is not None:
        env_updates["GROQ_API_KEY"] = req.groq_api_key
    if env_updates:
        write_env_keys(env_updates)

    return api_get_settings()


@app.websocket("/ws/live")
async def ws_live(websocket: WebSocket):
    if not origin_allowed(websocket.headers.get("origin")):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    try:
        while True:
            st = get_recording_status()
            await websocket.send_json(st)
            if st["recording"]:
                await asyncio.sleep(0.08)
            elif st["transcribing"]:
                await asyncio.sleep(0.35)
            else:
                await asyncio.sleep(0.85)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass


# --- Frontend Static Serving ---
@app.get("/")
def serve_index():
    idx = FRONTEND_DIR / "index.html"
    if not idx.exists():
        return HTMLResponse("<h1>Frontend ainda não compilado.</h1>", status_code=503)
    return FileResponse(idx, headers={"Cache-Control": "no-cache"})


@app.get("/dist/{filename}")
def serve_dist(filename: str):
    fpath = (FRONTEND_DIR / "dist" / filename).resolve()
    if not str(fpath).startswith(str((FRONTEND_DIR / "dist").resolve())) or not fpath.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(fpath, headers={"Cache-Control": "no-cache"})


@app.get("/src/{filename}")
def serve_src(filename: str):
    fpath = (FRONTEND_DIR / "src" / filename).resolve()
    if not str(fpath).startswith(str((FRONTEND_DIR / "src").resolve())) or not fpath.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(fpath)


if __name__ == "__main__":
    import uvicorn
    bootstrap_contacts()
    uvicorn.run(app, host="127.0.0.1", port=SERVER_PORT, log_level="warning")
