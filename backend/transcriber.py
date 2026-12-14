#!/usr/bin/env python3
"""
Motor Local de Transcrição Dual-Channel (0 Tokens) — Gravador Call
Usa Apple MLX (mlx-whisper + whisper-large-v3-turbo) rodando na GPU do Apple Silicon.

Diferenciais:
1. Transcreve separadamente `apenas_voce.m4a` (Microfone) e `apenas_participantes.m4a` (Áudio da Call).
2. Deduplicação acústica de vazamento/eco (quando o usuário não está de fone e o som da call vaza pro mic).
3. Anti-alucinação (`condition_on_previous_text=False`, filtros de logprob/no_speech_prob).
4. Gera automaticamente: `transcricao.json`, `transcricao.txt` e `resumo_base.md`.
"""
import argparse
import difflib
import gc
import json
import os
import resource
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Callable, Optional

# Garante ffmpeg do Homebrew no PATH mesmo fora de shell interativo
os.environ["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "")

import numpy as np

DEFAULT_MODEL = "mlx-community/whisper-large-v3-turbo-q4"

MODE_PROMPTS = {
    "reuniao": (
        "Reunião técnica de programação e negócios em português do Brasil com termos em inglês "
        "(API, endpoint, deploy, React, Docker, banco de dados, sprint, webhook, cliente, backend, frontend)."
    ),
    "ingles": (
        "English lesson mixing English and Portuguese between teacher and student. "
        "Transcribe every word faithfully in the language spoken without translating."
    ),
    "geral": (
        "Conversa natural em português do Brasil com possíveis termos técnicos ou expressões em inglês."
    ),
}

HALLUCINATION_PHRASES = {
    "obrigado por assistir",
    "obrigado por assistir!",
    "obrigada por assistir",
    "inscreva-se no canal",
    "legendas pela comunidade",
    "amara.org",
    "thank you for watching",
    "thanks for watching",
    "subtitles by",
    "...",
    "…",
}


def fmt_time(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    m, sec = divmod(s, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{sec:02d}"
    return f"{m:02d}:{sec:02d}"


def load_audio_mono_16k(path: str, start_sec: float = 0.0, duration_sec: Optional[float] = None) -> np.ndarray:
    """Decodifica áudio via ffmpeg para float32 mono 16 kHz em memória (super rápido)."""
    cmd = ["ffmpeg", "-nostdin", "-threads", "0"]
    if start_sec > 0:
        cmd += ["-ss", str(start_sec)]
    cmd += ["-i", str(path)]
    if duration_sec is not None and duration_sec > 0:
        cmd += ["-t", str(duration_sec)]
    cmd += ["-f", "s16le", "-ac", "1", "-acodec", "pcm_s16le", "-ar", "16000", "-"]

    proc = subprocess.run(cmd, capture_output=True, check=True)
    audio = np.frombuffer(proc.stdout, np.int16).astype(np.float32) / 32768.0
    return audio


def channel_rms(audio: np.ndarray, start_s: float, end_s: float, sr: int = 16000) -> float:
    i0 = max(0, int(start_s * sr))
    i1 = min(len(audio), int(end_s * sr))
    if i1 <= i0:
        return 0.0
    seg = audio[i0:i1]
    return float(np.sqrt(np.mean(seg * seg)))


ECHO_CORR_MIN = 0.7
ENV_FPS = 50


def band_envelope(audio: np.ndarray, sr: int = 16000) -> np.ndarray:
    n_fft, hop = 640, 320
    if len(audio) < n_fft:
        return np.zeros(0, dtype=np.float32)
    win = np.hanning(n_fft).astype(np.float32)
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    band = (freqs >= 300) & (freqs <= 3400)
    frames = np.lib.stride_tricks.sliding_window_view(audio.astype(np.float32, copy=False), n_fft)[::hop]
    out = np.empty(len(frames), dtype=np.float32)
    for i in range(0, len(frames), 4096):
        spec = np.fft.rfft(frames[i:i + 4096] * win, axis=1)
        out[i:i + 4096] = np.log1p(1e3 * np.sum(np.abs(spec[:, band]) ** 2, axis=1))
    return out


def echo_correlation(mic_env: np.ndarray, sys_env: np.ndarray, start_s: float, end_s: float, max_lag: int = 15) -> Optional[float]:
    """Quanto o som do microfone acompanha o da call no tempo (eco do alto-falante => perto de 1)."""
    a, b = int(start_s * ENV_FPS), int(end_s * ENV_FPS)
    if b - a < 25 or b > len(mic_env) or b > len(sys_env):
        return None
    x = mic_env[a:b] - mic_env[a:b].mean()
    best = None
    for lag in range(-max_lag, max_lag + 1):
        a2, b2 = a + lag, b + lag
        if a2 < 0 or b2 > len(sys_env):
            continue
        y = sys_env[a2:b2] - sys_env[a2:b2].mean()
        den = float(np.sqrt((x * x).sum() * (y * y).sum()))
        if den > 0:
            c = float((x * y).sum() / den)
            best = c if best is None else max(best, c)
    return best


SHORT_NOISE_PHRASES = {
    "e aí", "e ai", "e aí e aí", "e ai e ai", "é", "aí", "ah", "hm", "hmm", "uh", "tá", "ok",
}


def is_hallucination(text: str, seg: dict, dur: float = 1.0, rms: float = 0.02) -> bool:
    clean = text.strip().lower().strip(".!?,;:")
    if not clean or len(clean) < 2:
        return True
    if clean in HALLUCINATION_PHRASES:
        return True
    # Whisper turbo em PT-BR costuma alucinar "E aí" em silêncio pós-AEC ou ruído de fundo baixo
    words = clean.split()
    if clean in SHORT_NOISE_PHRASES and (rms < 0.011 or dur >= 3.0):
        return True
    if len(words) <= 4 and dur >= 5.5 and rms < 0.012:
        return True
    # Filtra silêncio/alucinação com confiança muito baixa
    no_speech = seg.get("no_speech_prob", 0.0)
    avg_logprob = seg.get("avg_logprob", 0.0)
    compression = seg.get("compression_ratio", 1.0)
    if no_speech > 0.78 and avg_logprob < -0.9:
        return True
    if compression > 2.6:
        return True
    return False


def text_similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.lower().strip(), b.lower().strip()).ratio()


def _build_contiguous_chunks(
    audio: np.ndarray,
    sr: int = 16000,
    target_chunk_sec: float = 90.0,
) -> list[tuple[np.ndarray, float]]:
    """
    Divide o áudio em blocos CONTÍGUOS (~90s) cortando em pausas de silêncio e pulando
    trechos inteiros de silêncio puro.
    Por serem fatias contíguas reais do áudio original, o offset de timestamp é 100% EXATO
    (`orig_start + seg['start']`), garantindo sincronização perfeita com o diarizador e anti-eco!
    """
    total_sec = len(audio) / float(sr)
    if total_sec <= 45.0:
        return [(audio, 0.0)]

    hop = int(sr * 0.05)  # 50ms
    n = len(audio) // hop
    if n < 10:
        return [(audio, 0.0)]

    rms = np.sqrt(np.mean(audio[: n * hop].reshape(n, hop) ** 2, axis=1))
    p10 = float(np.percentile(rms, 10))
    thr = max(0.0020, min(0.0042, p10 * 2.2 + 0.0010))
    active = rms >= thr

    # Dilata 0.7s em cada ponta e mantém contíguo se pausa <= 3.5s (70 frames)
    pad = 14
    dilated = np.convolve(active.astype(np.int32), np.ones(pad * 2 + 1, dtype=np.int32), mode="same") > 0

    ivs: list[list[int]] = []
    in_s, st = False, 0
    for i, v in enumerate(dilated):
        if v and not in_s:
            st, in_s = i, True
        elif not v and in_s:
            ivs.append([st, i])
            in_s = False
    if in_s:
        ivs.append([st, len(dilated)])

    if not ivs:
        return []

    merged: list[list[int]] = []
    for iv in ivs:
        if merged and (iv[0] - merged[-1][1]) <= 70:
            merged[-1][1] = iv[1]
        else:
            merged.append(iv)

    # Agrupa intervalos contíguos próximos ou quebra blocos longos (> target_chunk_sec) no ponto mais silencioso!
    chunks: list[tuple[np.ndarray, float]] = []
    max_frames = int(target_chunk_sec / 0.05)
    min_split = int(55.0 / 0.05)

    for s_f, e_f in merged:
        cur_s = s_f
        while (e_f - cur_s) > max_frames:
            # Procura o frame de menor energia RMS entre cur_s+min_split e cur_s+max_frames
            win_s = cur_s + min_split
            win_e = min(e_f, cur_s + max_frames)
            cut = win_s + int(np.argmin(rms[win_s:win_e]))
            s_i = cur_s * hop
            e_i = min(len(audio), cut * hop)
            if (e_i - s_i) >= int(0.4 * sr):
                chunks.append((audio[s_i:e_i], s_i / float(sr)))
            cur_s = cut
        s_i = cur_s * hop
        e_i = min(len(audio), e_f * hop)
        if (e_i - s_i) >= int(0.4 * sr):
            chunks.append((audio[s_i:e_i], s_i / float(sr)))

    return chunks


def _transcribe_channel_groq(
    audio: np.ndarray,
    speaker_id: str,
    speaker_name: str,
    language: Optional[str],
    offset_sec: float = 0.0,
    on_fraction: Optional[Callable[[float], None]] = None,
) -> list[dict]:
    """
    Modo BYOK opcional (0% GPU/CPU no Mac): envia áudio comprimido (32 kbps mono) para
    Groq Whisper Large-v3 Turbo usando a GROQ_API_KEY do próprio usuário no .env local.
    """
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "GROQ_API_KEY não configurada. Adicione sua chave em Contatos & Configs ou volte para o modelo Local (0 tokens)."
        )

    # Quebra em blocos de até 25 min (~6 MB em 32 kbps AAC — bem abaixo do limite de 25 MB da Groq)
    sr = 16000
    chunk_samples = 25 * 60 * sr
    total = len(audio)
    n_parts = max(1, (total + chunk_samples - 1) // chunk_samples)
    segments = []

    for idx in range(n_parts):
        s_i = idx * chunk_samples
        e_i = min(total, s_i + chunk_samples)
        part = audio[s_i:e_i]
        part_orig_start = s_i / float(sr)
        if float(np.sqrt(np.mean(part * part))) < 0.0012:
            if on_fraction:
                on_fraction((idx + 1) / float(n_parts))
            continue

        pcm = np.clip(part * 32767.0, -32768, 32767).astype(np.int16)
        with tempfile.NamedTemporaryFile(suffix=".m4a", delete=False) as tf:
            tmp_path = Path(tf.name)
        try:
            encoded = False
            for codec in ("aac_at", "aac"):
                cmd = [
                    "ffmpeg", "-y", "-nostdin",
                    "-f", "s16le", "-ar", str(sr), "-ac", "1", "-i", "-",
                    "-c:a", codec, "-b:a", "32k", str(tmp_path),
                ]
                proc = subprocess.run(cmd, input=pcm.tobytes(), capture_output=True)
                if proc.returncode == 0 and tmp_path.exists() and tmp_path.stat().st_size > 0:
                    encoded = True
                    break
            if not encoded:
                raise RuntimeError("Falha ao comprimir áudio para envio à Groq.")

            file_bytes = tmp_path.read_bytes()
        finally:
            tmp_path.unlink(missing_ok=True)

        boundary = f"----GravadorGroq{uuid.uuid4().hex}"
        body = bytearray()
        fields = {
            "model": "whisper-large-v3-turbo",
            "response_format": "verbose_json",
            "temperature": "0",
        }
        if language and language != "auto":
            fields["language"] = language
        for k, v in fields.items():
            body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
        body.extend(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"audio.m4a\"\r\nContent-Type: audio/mp4\r\n\r\n".encode("utf-8")
        )
        body.extend(file_bytes)
        body.extend(f"\r\n--{boundary}--\r\n".encode("utf-8"))

        req = urllib.request.Request(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            data=bytes(body),
            method="POST",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                res = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            err = e.read().decode("utf-8", errors="replace")[:260]
            raise RuntimeError(f"Erro Groq HTTP {e.code}: {err}") from e

        detected_lang = res.get("language", language or "auto")
        part_dur = len(part) / float(sr)
        for seg in res.get("segments", []):
            txt = (seg.get("text") or "").strip()
            loc_s0 = max(0.0, min(part_dur, float(seg.get("start", 0.0))))
            loc_s1 = max(loc_s0 + 0.15, min(part_dur, float(seg.get("end", loc_s0 + 0.5))))
            s0 = part_orig_start + loc_s0
            s1 = part_orig_start + loc_s1
            rms = channel_rms(audio, s0, s1)
            if rms < 0.002 or is_hallucination(txt, seg, dur=(s1 - s0), rms=rms):
                continue
            segments.append(
                {
                    "start": round(s0 + offset_sec, 2),
                    "end": round(s1 + offset_sec, 2),
                    "rel_start": s0,
                    "rel_end": s1,
                    "speaker_id": speaker_id,
                    "speaker": speaker_name,
                    "text": txt,
                    "rms": round(rms, 5),
                    "language": detected_lang,
                }
            )
        if on_fraction:
            on_fraction((idx + 1) / float(n_parts))

    return segments


def transcribe_channel(
    audio: np.ndarray,
    speaker_id: str,
    speaker_name: str,
    model_repo: str,
    language: Optional[str],
    initial_prompt: str,
    offset_sec: float = 0.0,
    on_fraction: Optional[Callable[[float], None]] = None,
) -> list[dict]:
    # Se o canal estiver praticamente mudo inteiro, pula sem gastar tempo
    overall_rms = float(np.sqrt(np.mean(audio * audio))) if len(audio) > 0 else 0.0
    if overall_rms < 0.0012:
        return []

    if model_repo.startswith("groq/"):
        return _transcribe_channel_groq(
            audio=audio,
            speaker_id=speaker_id,
            speaker_name=speaker_name,
            language=language,
            offset_sec=offset_sec,
            on_fraction=on_fraction,
        )

    import mlx_whisper
    # Teto de cache Metal em 256 MB para manter pico de RAM enxuto sem perda de qualidade
    try:
        import mlx.core as mx
        if hasattr(mx, "set_cache_limit"):
            mx.set_cache_limit(256 * 1024 * 1024)
    except Exception:
        pass

    chunks = _build_contiguous_chunks(audio, sr=16000, target_chunk_sec=90.0)
    if not chunks:
        return []

    kwargs = {
        "path_or_hf_repo": model_repo,
        "condition_on_previous_text": False,
        "temperature": (0.0, 0.2),
        "no_speech_threshold": 0.6,
        "compression_ratio_threshold": 2.4,
        "word_timestamps": False,
        "verbose": False,
    }
    # whisper-large-v3-turbo (4 camadas no decoder) fica 2.5x mais rápido e sem alucinação de prompt quando initial_prompt não é forçado
    if initial_prompt and "turbo" not in model_repo.lower():
        kwargs["initial_prompt"] = initial_prompt
    if language and language != "auto":
        kwargs["language"] = language

    segments = []
    n_chunks = len(chunks)
    for b_idx, (chunk_audio, chunk_orig_start) in enumerate(chunks):
        res = mlx_whisper.transcribe(chunk_audio, **kwargs)
        detected_lang = res.get("language", language or "auto")
        chunk_dur = len(chunk_audio) / 16000.0
        for seg in res.get("segments", []):
            txt = (seg.get("text") or "").strip()
            loc_s0 = max(0.0, min(chunk_dur, float(seg.get("start", 0.0))))
            loc_s1 = max(loc_s0 + 0.15, min(chunk_dur, float(seg.get("end", loc_s0 + 0.5))))
            s0 = chunk_orig_start + loc_s0
            s1 = chunk_orig_start + loc_s1
            rms = channel_rms(audio, s0, s1)
            if rms < 0.002 or is_hallucination(txt, seg, dur=(s1 - s0), rms=rms):
                continue
            segments.append(
                {
                    "start": round(s0 + offset_sec, 2),
                    "end": round(s1 + offset_sec, 2),
                    "rel_start": s0,
                    "rel_end": s1,
                    "speaker_id": speaker_id,
                    "speaker": speaker_name,
                    "text": txt,
                    "rms": round(rms, 5),
                    "language": detected_lang,
                }
            )
        if on_fraction:
            on_fraction((b_idx + 1) / float(n_chunks))
        # Pausa de 35ms entre blocos para manter Google Meet / navegador 100% lisos em 60fps
        if b_idx + 1 < n_chunks:
            time.sleep(0.035)

    # Libera cache temporário da GPU Metal entre canais
    try:
        import mlx.core as mx
        mx.clear_cache()
    except Exception:
        pass
    return segments


def normalize_words(text: str) -> str:
    import re
    return re.sub(r"[^\w\s]", "", text.lower()).strip()


def deduplicate_bleed(
    mic_segs: list[dict],
    sys_segs: list[dict],
    mic_audio: Optional[np.ndarray],
    sys_audio: np.ndarray,
) -> list[dict]:
    """
    Remove eco/vazamento quando o som da call (alto-falante) entra no microfone local.
    Detecta tanto frases inteiras parecidas quanto eco parcial (ex: 2-4 palavras vazadas
    do alto-falante contidas na fala longa do participante durante o mesmo intervalo).
    """
    filtered_mic = []
    for m in mic_segs:
        is_echo = False
        echo_corr = m.get("echo_corr")
        if (
            echo_corr is not None
            and echo_corr >= ECHO_CORR_MIN
            and channel_rms(sys_audio, m["rel_start"], m["rel_end"]) > 0.005
        ):
            continue
        m_norm = normalize_words(m["text"])
        m_words = set(w for w in m_norm.split() if len(w) >= 3)
        # Junta falas da call que se sobrepõem à janela de m (pega eco que atravessa 2 segmentos da call!)
        overlapping_sys = [
            s for s in sys_segs
            if (min(m["rel_end"], s["rel_end"]) - max(m["rel_start"], s["rel_start"])) > 0.2
            or abs(m["rel_start"] - s["rel_start"]) < 1.5
        ]
        if overlapping_sys:
            combined_sys_norm = " ".join(normalize_words(s["text"]) for s in overlapping_sys)
            sys_here = channel_rms(sys_audio, m["rel_start"], m["rel_end"])
            s_words = set(w for w in combined_sys_norm.split() if len(w) >= 3)
            word_overlap = (len(m_words & s_words) / len(m_words)) if m_words else 0.0
            best_sim = max(text_similarity(m_norm, normalize_words(s["text"])) for s in overlapping_sys)
            contained = len(m_norm) >= 2 and (m_norm in combined_sys_norm)
            if (best_sim >= 0.42 or contained or word_overlap >= 0.55) and sys_here > 0.005 and m["rms"] < sys_here * 1.45:
                is_echo = True
        if not is_echo:
            filtered_mic.append(m)

    merged = filtered_mic + sys_segs
    merged.sort(key=lambda x: (x["start"], x["speaker_id"]))

    # Agrupa segmentos consecutivos muito próximos do mesmo falante (< 1.4s de pausa) para leitura natural
    compact = []
    for item in merged:
        clean_item = {
            "start": item["start"],
            "end": item["end"],
            "timestamp": fmt_time(item["start"]),
            "speaker_id": item["speaker_id"],
            "speaker": item["speaker"],
            "text": item["text"],
        }
        if (
            compact
            and compact[-1]["speaker_id"] == clean_item["speaker_id"]
            and (clean_item["start"] - compact[-1]["end"]) <= 1.4
            and len(compact[-1]["text"]) < 360
        ):
            compact[-1]["end"] = clean_item["end"]
            compact[-1]["text"] = compact[-1]["text"].rstrip() + " " + clean_item["text"].lstrip()
        else:
            compact.append(clean_item)
    return compact


def compute_speaker_stats(segments: list[dict], self_speaker_id: str = "me") -> dict:
    by_id: dict[str, dict] = {}
    total_talk = 0.0
    for seg in segments:
        dur = max(0.2, float(seg["end"]) - float(seg["start"]))
        total_talk += dur
        sid = seg["speaker_id"]
        if sid not in by_id:
            by_id[sid] = {"speaker_id": sid, "speaker": seg["speaker"], "sec": 0.0, "count": 0}
        by_id[sid]["sec"] += dur
        by_id[sid]["count"] += 1

    denom = max(0.1, total_talk)
    speakers_list = []
    self_sec = 0.0
    for item in sorted(by_id.values(), key=lambda x: x["sec"], reverse=True):
        pct = round((item["sec"] / denom) * 100)
        if item["speaker_id"] == self_speaker_id or item["speaker_id"] == "me":
            self_sec = item["sec"]
        speakers_list.append({
            "speaker_id": item["speaker_id"],
            "speaker": item["speaker"],
            "sec": round(item["sec"], 1),
            "pct": pct,
            "segments": item["count"],
        })

    self_pct = round((self_sec / denom) * 100)
    return {
        "self_sec": round(self_sec, 1),
        "self_pct": self_pct,
        "participante_sec": round(max(0.0, total_talk - self_sec), 1),
        "participante_pct": max(0, 100 - self_pct),
        "total_segments": len(segments),
        "speakers": speakers_list,
    }


def write_session_exports(sdir: Path, payload: dict):
    """Salva ou regrava transcricao.json, transcricao.txt e transcricao.md sincronizados."""
    (sdir / "transcricao.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    segments = payload.get("segments", [])
    audio_duration = payload.get("audio_duration_sec", 0.0)
    elapsed = payload.get("elapsed_sec", 0.0)
    speed_x = payload.get("speed_factor", 0.0)
    model_repo = payload.get("model", DEFAULT_MODEL)

    txt_lines = [
        f"# Transcrição Local (0 Tokens) — {sdir.name}",
        f"# Modelo: {model_repo} | Duração: {fmt_time(audio_duration)} | Processado em: {elapsed}s ({speed_x}x)",
        "",
    ]
    for seg in segments:
        txt_lines.append(f"[{seg['timestamp']}] {seg['speaker']}: {seg['text']}")
    (sdir / "transcricao.txt").write_text("\n".join(txt_lines) + "\n", encoding="utf-8")

    speakers_summary = " · ".join(
        f"{sp['speaker']} `{sp['pct']}%`" for sp in payload.get("stats", {}).get("speakers", [])
    )
    md_lines = [
        f"# Reunião — {sdir.name}",
        "",
        f"- **Duração:** `{fmt_time(audio_duration)}` | **Processado localmente em:** `{elapsed}s` (`{speed_x}x`) | **Tokens gastos:** `0`",
        f"- **Participantes:** {speakers_summary or 'Você'}",
        "",
        "---",
        "",
        "## Transcrição Completa",
        "",
    ]
    for seg in segments:
        md_lines.append(f"- **`[{seg['timestamp']}]`** **{seg['speaker']}:** {seg['text']}")
    (sdir / "transcricao.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")


def transcribe_session(
    session_dir: str,
    model_repo: str = DEFAULT_MODEL,
    mode: str = "reuniao",
    language: Optional[str] = "pt",
    participant_name: str = "Participante",
    participant_id: str = "participante",
    multi_speaker: bool = True,
    selected_contact_ids: Optional[list[str]] = None,
    contacts: Optional[list[dict]] = None,
    vozes_dir: Optional[Path] = None,
    user_name: str = "Você",
    self_speaker_id: str = "me",
    start_sec: float = 0.0,
    duration_sec: Optional[float] = None,
    save_files: bool = True,
    on_progress: Optional[Callable[[int, str], None]] = None,
) -> dict:
    t0 = time.perf_counter()
    sdir = Path(session_dir)
    mic_path = sdir / "apenas_voce.m4a"
    sys_path = sdir / "apenas_participantes.m4a"
    full_path = sdir / "call_completa.m4a"

    def emit(pct: int, msg: str):
        if on_progress:
            on_progress(pct, msg)

    prompt = MODE_PROMPTS.get(mode, MODE_PROMPTS["geral"])
    eff_lang = None if language in (None, "", "auto") else language

    emit(5, "Carregando faixas de áudio separadas...")

    aec_info = {"bleed_detected": False, "corr": 0.0, "lag_ms": 0.0, "erle_db": 0.0}

    if mic_path.exists() and sys_path.exists():
        mic_audio = load_audio_mono_16k(str(mic_path), start_sec, duration_sec)
        sys_audio = load_audio_mono_16k(str(sys_path), start_sec, duration_sec)
        audio_duration = max(len(mic_audio), len(sys_audio)) / 16000.0
        mic_env = band_envelope(mic_audio)
        sys_env = band_envelope(sys_audio)

        # Auto-detecção e Cancelamento de Eco Acústico (resolve gravação SEM FONE!)
        emit(12, "Verificando eco de alto-falante (modo sem fone)...")
        try:
            from aec import cancel_acoustic_echo, save_clean_mix_m4a
            mic_clean, sys_aligned, aec_info = cancel_acoustic_echo(mic_audio, sys_audio)
            if aec_info.get("bleed_detected"):
                mic_audio = mic_clean
                sys_audio = sys_aligned
                if save_files and duration_sec is None and start_sec == 0.0:
                    emit(15, f"Eco removido (-{aec_info['erle_db']} dB)! Gerando áudio limpo...")
                    save_clean_mix_m4a(mic_clean, sys_aligned, sdir / "call_limpa.m4a")
        except Exception as e:
            print(f"[aviso] aec fallback: {e}", file=sys.stderr)

        emit(18, f"Transcrevendo seu microfone ({user_name})...")
        mic_segs = transcribe_channel(
            mic_audio,
            self_speaker_id,
            user_name,
            model_repo,
            eff_lang,
            prompt,
            offset_sec=start_sec,
            on_fraction=lambda f: emit(
                18 + int(f * 32),
                f"Transcrevendo seu microfone ({user_name}) • {int(f * 100)}%...",
            ),
        )
        for m in mic_segs:
            m["echo_corr"] = echo_correlation(mic_env, sys_env, m["rel_start"], m["rel_end"])
        # Libera a faixa do microfone imediatamente antes de processar a faixa da call
        del mic_audio
        gc.collect()

        emit(52, "Transcrevendo áudio da call...")
        sys_segs = transcribe_channel(
            sys_audio,
            participant_id,
            participant_name,
            model_repo,
            eff_lang,
            prompt,
            offset_sec=start_sec,
            on_fraction=lambda f: emit(
                52 + int(f * 26),
                f"Transcrevendo áudio da call • {int(f * 100)}%...",
            ),
        )

        if multi_speaker and sys_segs and vozes_dir and contacts:
            emit(78, "Identificando múltiplas vozes (Biometria CAM++ 27 MB)...")
            try:
                from diarizer import diarize_system_segments
                sys_segs = diarize_system_segments(
                    sys_audio=sys_audio,
                    sys_segments=sys_segs,
                    vozes_dir=Path(vozes_dir),
                    contacts=contacts,
                    selected_ids=selected_contact_ids,
                )
            except Exception as e:
                print(f"[aviso] diarizer fallback: {e}", file=sys.stderr)

        emit(88, "Sincronizando timestamps e removendo ecos...")
        segments = deduplicate_bleed(mic_segs, sys_segs, None, sys_audio)
        del sys_audio
        gc.collect()
        dual_channel = True
    elif full_path.exists():
        full_audio = load_audio_mono_16k(str(full_path), start_sec, duration_sec)
        audio_duration = len(full_audio) / 16000.0
        emit(30, "Transcrevendo áudio combinado no Apple Silicon...")
        raw_segs = transcribe_channel(
            full_audio,
            "call",
            "Áudio da Call",
            model_repo,
            eff_lang,
            prompt,
            offset_sec=start_sec,
            on_fraction=lambda f: emit(
                30 + int(f * 45),
                f"Transcrevendo áudio combinado • {int(f * 100)}%...",
            ),
        )
        if multi_speaker and raw_segs and vozes_dir and contacts:
            emit(78, "Identificando múltiplas vozes (Biometria CAM++ 27 MB)...")
            try:
                from diarizer import diarize_system_segments
                raw_segs = diarize_system_segments(
                    sys_audio=full_audio,
                    sys_segments=raw_segs,
                    vozes_dir=Path(vozes_dir),
                    contacts=contacts,
                    selected_ids=selected_contact_ids,
                )
            except Exception:
                pass
        segments = [
            {
                "start": x["start"],
                "end": x["end"],
                "timestamp": fmt_time(x["start"]),
                "speaker_id": x["speaker_id"],
                "speaker": x["speaker"],
                "text": x["text"],
            }
            for x in raw_segs
        ]
        dual_channel = False
    else:
        raise FileNotFoundError(f"Nenhum arquivo de áudio encontrado em {session_dir}")

    elapsed = round(time.perf_counter() - t0, 2)
    speed_x = round(audio_duration / max(0.1, elapsed), 1)
    peak_rss_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024), 1)

    stats = compute_speaker_stats(segments, self_speaker_id=self_speaker_id)

    payload = {
        "session": sdir.name,
        "model": model_repo,
        "mode": mode,
        "multi_speaker": multi_speaker,
        "dual_channel": dual_channel,
        "audio_duration_sec": round(audio_duration, 1),
        "elapsed_sec": elapsed,
        "speed_factor": speed_x,
        "peak_ram_mb": peak_rss_mb,
        "tokens_used": 0,
        "aec": aec_info,
        "stats": stats,
        "segments": segments,
    }

    if save_files:
        emit(95, "Salvando transcricao.json, transcricao.txt e transcricao.md...")
        write_session_exports(sdir, payload)

    emit(100, "Transcrição local concluída com 0 tokens!")
    return payload


def main():
    parser = argparse.ArgumentParser(description="Transcritor Local 0-Tokens (Apple MLX Whisper)")
    parser.add_argument("session_dir", help="Pasta da gravação contendo apenas_voce.m4a / apenas_participantes.m4a")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--mode", choices=["reuniao", "ingles", "geral"], default="reuniao")
    parser.add_argument("--lang", default="pt", help="pt, en ou auto")
    parser.add_argument("--participante", default="Participante")
    parser.add_argument("--participant-id", default="participante")
    parser.add_argument("--user-name", default="Você")
    parser.add_argument("--self-speaker-id", default="me")
    parser.add_argument("--multi-speaker", action="store_true", default=False)
    parser.add_argument("--selected-ids", default="", help="Lista JSON de IDs selecionados")
    parser.add_argument("--vozes-dir", default=None)
    parser.add_argument("--contacts-file", default=None)
    parser.add_argument("--start", type=float, default=0.0, help="Segundo inicial (para teste de trecho)")
    parser.add_argument("--duration", type=float, default=None, help="Duração em segundos (para teste de trecho)")
    parser.add_argument("--no-save", action="store_true", help="Não grava arquivos na pasta da sessão")
    parser.add_argument("--json-progress", action="store_true", help="Emite progresso em JSON para worker isolado")
    args = parser.parse_args()

    selected_ids = None
    if args.selected_ids:
        try:
            parsed = json.loads(args.selected_ids)
            if isinstance(parsed, list) and parsed:
                selected_ids = parsed
        except Exception:
            pass

    contacts = None
    if args.contacts_file and Path(args.contacts_file).exists():
        try:
            contacts = json.loads(Path(args.contacts_file).read_text(encoding="utf-8"))
        except Exception:
            contacts = None

    vozes_path = Path(args.vozes_dir) if args.vozes_dir else None

    def emit_cb(p: int, m: str):
        if args.json_progress:
            print("@@PROGRESS@@" + json.dumps({"pct": p, "msg": m}, ensure_ascii=False), flush=True)
        else:
            print(f"[{p:3d}%] {m}", flush=True)

    res = transcribe_session(
        session_dir=args.session_dir,
        model_repo=args.model,
        mode=args.mode,
        language=args.lang,
        participant_name=args.participante,
        participant_id=args.participant_id,
        multi_speaker=args.multi_speaker,
        selected_contact_ids=selected_ids,
        contacts=contacts,
        vozes_dir=vozes_path,
        user_name=args.user_name,
        self_speaker_id=args.self_speaker_id,
        start_sec=args.start,
        duration_sec=args.duration,
        save_files=not args.no_save,
        on_progress=emit_cb,
    )

    if args.json_progress:
        print("@@DONE@@" + json.dumps({"elapsed_sec": res["elapsed_sec"], "peak_ram_mb": res["peak_ram_mb"]}), flush=True)
        return

    print("\n=== MÉTRICAS DO BENCHMARK LOCAL (APPLE SILICON) ===")
    print(f"Áudio processado : {fmt_time(res['audio_duration_sec'])} ({res['audio_duration_sec']}s)")
    print(f"Tempo de execução: {res['elapsed_sec']}s ({res['speed_factor']}x mais rápido que tempo real)")
    print(f"Pico de RAM      : {res['peak_ram_mb']} MB")
    print(f"Tokens gastos    : {res['tokens_used']}")
    print(f"Segmentos limpos : {res['stats']['total_segments']} (Você: {res['stats']['self_pct']}% | Participante: {res['stats']['participante_pct']}%)")
    print("\n=== AMOSTRA DA TRANSCRIÇÃO ===")
    for seg in res["segments"][:18]:
        print(f"[{seg['timestamp']}] {seg['speaker']}: {seg['text']}")


if __name__ == "__main__":
    main()
