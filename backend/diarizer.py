#!/usr/bin/env python3
"""
Motor Local de Biometria de Voz + Diarização Multi-Participantes (27 MB ONNX • 0 Tokens)
Usa sherpa-onnx + CAM++ 3D-Speaker + Arquitetura Híbrida em 2 Estágios:

1. Estágio 1 — Detecção de Presença & Adaptação de Sessão (Vozes Conhecidas em `vozes/*.m4a`):
   - Pontua cada fala (>= 1.2s) contra o Banco de Vozes.
   - Só confirma que uma voz cadastrada está na call se ela vencer consistentemente (`sim >= 0.48`
     em pelo menos `min_presence` falas), evitando falsos positivos de colegas ausentes.
   - Adapta o protótipo de cada participante presente à acústica/microfone daquela call específica
     (blending 55% amostra original + 45% média das falas de alta confiança na call), o que separa
     até vozes com timbre muito parecido.
2. Estágio 2 — Descoberta Limpa de Desconhecidos (`Pessoa 1`, `Pessoa 2`...):
   - Apenas falas que NÃO casam com nenhum participante conhecido presente (`sim < 0.36`) passam por
     Agglomerative Hierarchical Clustering (SciPy) com poda de micro-clusters.
   - NUNCA gera 50–80 "Pessoa N" fantasmas por ruído/risada/fala curta!
"""
from collections import Counter
import os
import subprocess
from pathlib import Path
from typing import Optional

import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import pdist

os.environ["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "")

BACKEND_DIR = Path(__file__).resolve().parent
MODEL_PATH = BACKEND_DIR / "models" / "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"

_EXTRACTOR = None
_VOICEBANK_CACHE: dict[str, tuple[float, np.ndarray]] = {}


def get_extractor():
    global _EXTRACTOR
    if _EXTRACTOR is not None:
        return _EXTRACTOR
    if not MODEL_PATH.exists():
        return None
    import sherpa_onnx

    cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
        model=str(MODEL_PATH),
        num_threads=4,
        debug=False,
        provider="cpu",
    )
    _EXTRACTOR = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
    return _EXTRACTOR


def decode_16k_mono(path: Path) -> np.ndarray:
    cmd = [
        "ffmpeg", "-nostdin", "-threads", "0", "-i", str(path),
        "-f", "s16le", "-ac", "1", "-acodec", "pcm_s16le", "-ar", "16000", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=True)
    return np.frombuffer(proc.stdout, np.int16).astype(np.float32) / 32768.0


def extract_embedding(audio_16k: np.ndarray, sr: int = 16000) -> Optional[np.ndarray]:
    extractor = get_extractor()
    if extractor is None or len(audio_16k) < int(sr * 0.5):
        return None
    rms = float(np.sqrt(np.mean(audio_16k * audio_16k)))
    if rms < 0.0025:
        return None

    stream = extractor.create_stream()
    stream.accept_waveform(sr, audio_16k.astype(np.float32))
    stream.input_finished()
    if not extractor.is_ready(stream):
        return None
    vec = np.array(extractor.compute(stream), dtype=np.float32)
    norm = float(np.linalg.norm(vec))
    if norm < 1e-8:
        return None
    return vec / norm


def cosine_sim(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b))


def load_voicebank(vozes_dir: Path, contacts: list[dict], only_ids: Optional[list[str]] = None) -> list[dict]:
    """Carrega e faz cache dos vetores biométricos das amostras em vozes/*.m4a."""
    entries = []
    for c in contacts:
        if c.get("is_self"):
            continue
        if only_ids and c["id"] not in only_ids:
            continue
        sample_name = c.get("voice_sample")
        if not sample_name:
            continue
        fpath = vozes_dir / sample_name
        if not fpath.exists():
            continue
        mtime = fpath.stat().st_mtime
        cache_key = str(fpath)
        cached = _VOICEBANK_CACHE.get(cache_key)
        if cached and cached[0] == mtime:
            emb = cached[1]
        else:
            try:
                wav = decode_16k_mono(fpath)
                emb = extract_embedding(wav)
            except Exception:
                emb = None
            if emb is not None:
                _VOICEBANK_CACHE[cache_key] = (mtime, emb)
        if emb is not None:
            entries.append({"id": c["id"], "name": c["name"], "emb": emb})
    return entries


def _adapt_prototypes(
    present_vb: list[dict],
    valid_indices: list[int],
    seg_embs: list[Optional[np.ndarray]],
    seg_top: dict[int, list[tuple[float, dict]]],
) -> list[dict]:
    """Adapta o vetor de cada voz presente à acústica/mic da call atual."""
    prototypes = []
    for v in present_vb:
        hi = []
        for idx in valid_indices:
            sims = seg_top.get(idx)
            if not sims:
                continue
            top_sc, top_v = sims[0]
            sec_sc = sims[1][0] if len(sims) > 1 else -1.0
            if top_v["id"] == v["id"] and top_sc >= 0.50 and (top_sc - sec_sc) >= 0.03:
                hi.append(seg_embs[idx])
        if len(hi) >= 3:
            mean_hi = np.mean(hi, axis=0)
            mean_hi /= max(1e-8, float(np.linalg.norm(mean_hi)))
            proto = 0.55 * v["emb"] + 0.45 * mean_hi
            proto /= max(1e-8, float(np.linalg.norm(proto)))
        else:
            proto = v["emb"]
        prototypes.append({"id": v["id"], "name": v["name"], "emb": proto})
    return prototypes


def _viterbi_smooth_assignments(
    sys_segments: list[dict],
    seg_embs: list[Optional[np.ndarray]],
    prototypes: list[dict],
) -> list[tuple[str, str]]:
    """
    Decodificação Viterbi + eliminação de 'sanduíches' (A -> curto B -> A):
    - Evita picotar uma mesma frase contínua entre 2 ou 3 locutores por ruído em trechos curtos (< 2s).
    - Trocar de locutor em pausa pequena (< 0.6s) exige evidência acústica clara; em pausa longa (> 1.5s) troca livremente.
    """
    n_segs = len(sys_segments)
    K = len(prototypes)
    if K == 0:
        return [("participante", "Participante")] * n_segs
    if K == 1:
        p0 = (prototypes[0]["id"], prototypes[0]["name"])
        return [p0] * n_segs

    # Matriz de escores de emissão (n_segs, K) ponderada pela duração da fala
    emit = np.zeros((n_segs, K), dtype=np.float32)
    valid_mask = np.zeros(n_segs, dtype=bool)
    for i, seg in enumerate(sys_segments):
        emb = seg_embs[i]
        if emb is None:
            continue
        dur = max(0.5, float(seg.get("rel_end", seg["end"])) - float(seg.get("rel_start", seg["start"])))
        # Trechos mais longos (>= 2.5s) têm peso máximo; curtos (< 1.8s) pesam menos para não quebrar turnos
        weight = min(1.0, max(0.25, (dur - 0.8) / 2.0))
        sims = np.array([cosine_sim(emb, p["emb"]) for p in prototypes], dtype=np.float32)
        emit[i] = sims * weight
        valid_mask[i] = True

    # Programação dinâmica (Viterbi)
    dp = np.full((n_segs, K), -1e9, dtype=np.float32)
    back = np.zeros((n_segs, K), dtype=np.int32)
    dp[0] = emit[0]

    for i in range(1, n_segs):
        prev_end = float(sys_segments[i - 1].get("rel_end", sys_segments[i - 1]["end"]))
        cur_start = float(sys_segments[i].get("rel_start", sys_segments[i]["start"]))
        gap = max(0.0, cur_start - prev_end)

        # Penalidade de troca depende do silêncio entre as falas:
        # 0.0–0.4s (mesma frase contínua): exige forte evidência (+0.11)
        # 0.4–1.4s (pausa curta): penalidade moderada (+0.06)
        # > 1.4s (troca natural de turno): penalidade mínima (+0.02)
        if gap < 0.45:
            switch_pen = 0.11
        elif gap < 1.4:
            switch_pen = 0.06
        else:
            switch_pen = 0.02

        for k in range(K):
            scores = dp[i - 1] - switch_pen
            scores[k] = dp[i - 1, k]
            best_prev = int(np.argmax(scores))
            dp[i, k] = scores[best_prev] + emit[i, k]
            back[i, k] = best_prev

    path = [0] * n_segs
    path[-1] = int(np.argmax(dp[-1]))
    for i in range(n_segs - 2, -1, -1):
        path[i] = int(back[i + 1, path[i + 1]])

    # Pós-filtro anti-sanduíche: A -> curto B (< 2.6s) -> A sem margem alta vira A
    for i in range(1, n_segs - 1):
        if path[i - 1] == path[i + 1] and path[i] != path[i - 1]:
            dur = float(sys_segments[i].get("rel_end", sys_segments[i]["end"])) - float(
                sys_segments[i].get("rel_start", sys_segments[i]["start"])
            )
            if dur < 2.6:
                emb = seg_embs[i]
                if emb is None:
                    path[i] = path[i - 1]
                else:
                    sim_a = cosine_sim(emb, prototypes[path[i - 1]]["emb"])
                    sim_b = cosine_sim(emb, prototypes[path[i]]["emb"])
                    if (sim_b - sim_a) < 0.14:
                        path[i] = path[i - 1]

    return [(prototypes[k]["id"], prototypes[k]["name"]) for k in path]


def diarize_system_segments(
    sys_audio: np.ndarray,
    sys_segments: list[dict],
    vozes_dir: Path,
    contacts: list[dict],
    selected_ids: Optional[list[str]] = None,
    sr: int = 16000,
    max_unknown_speakers: int = 4,
) -> list[dict]:
    """
    Diarização Híbrida em 2 Estágios + Viterbi Temporal:
    - Roster fechado (`selected_ids` informado): trava nos participantes selecionados com adaptação de sessão + Viterbi.
    - Auto-detectar (`selected_ids` vazio): confirma presenças reais em `vozes/` (usando falas >= 2.0s),
      só cria `Pessoa N` se houver bloco longo e consistente (>= 15s) realmente desconhecido, e aplica
      suavização Viterbi para não picotar frases contínuas!
    """
    if not sys_segments or get_extractor() is None:
        return sys_segments

    locked_roster = bool(selected_ids and len(selected_ids) >= 1)
    voicebank = load_voicebank(vozes_dir, contacts, only_ids=selected_ids if locked_roster else None)

    # Caso 1: Usuário selecionou explicitamente 1 pessoa (Call 1-a-1)
    if locked_roster and len(selected_ids) == 1:
        c = next((x for x in contacts if x["id"] == selected_ids[0]), None)
        cid = c["id"] if c else selected_ids[0]
        cname = c["name"] if c else "Participante"
        for seg in sys_segments:
            seg["speaker_id"] = cid
            seg["speaker"] = cname
        return sys_segments

    # Extrai embeddings: >= 1.5s para Viterbi, mas >= 2.0s para votar presença/desconhecidos
    seg_embs: list[Optional[np.ndarray]] = []
    valid_indices: list[int] = []
    long_indices: list[int] = []
    for idx, seg in enumerate(sys_segments):
        s0 = float(seg.get("rel_start", seg["start"]))
        s1 = float(seg.get("rel_end", seg["end"]))
        dur = s1 - s0
        i0 = max(0, int(s0 * sr))
        i1 = min(len(sys_audio), int(s1 * sr))
        emb = extract_embedding(sys_audio[i0:i1], sr=sr) if dur >= 1.5 else None
        seg_embs.append(emb)
        if emb is not None:
            valid_indices.append(idx)
            if dur >= 2.0:
                long_indices.append(idx)

    if not valid_indices:
        return sys_segments

    vote_indices = long_indices if len(long_indices) >= 3 else valid_indices
    n_vote = len(vote_indices)

    # Pontua segmentos válidos contra o banco de vozes disponível
    seg_top: dict[int, list[tuple[float, dict]]] = {}
    if voicebank:
        for idx in valid_indices:
            e = seg_embs[idx]
            sims = sorted(
                [(cosine_sim(e, v["emb"]), v) for v in voicebank],
                key=lambda x: x[0],
                reverse=True,
            )
            seg_top[idx] = sims

    # Caso 2: Roster fechado (usuário marcou exatamente quem está na call)
    if locked_roster and len(voicebank) >= 2:
        prototypes = _adapt_prototypes(voicebank, vote_indices, seg_embs, seg_top)
        labels = _viterbi_smooth_assignments(sys_segments, seg_embs, prototypes)
        for seg, (sid, sname) in zip(sys_segments, labels):
            seg["speaker_id"] = sid
            seg["speaker"] = sname
        return sys_segments

    # Caso 3: Modo Auto-Detectar (Estágio 1: Presença em falas >= 2.0s + Estágio 2: Desconhecidos consistentes)
    min_presence = 1 if n_vote < 5 else max(2, int(n_vote * 0.04))
    wins: Counter = Counter()
    win_scores: dict[str, list[float]] = {}

    for idx in vote_indices:
        sims = seg_top.get(idx)
        if not sims:
            continue
        top_sc, top_v = sims[0]
        if top_sc >= 0.48:
            vid = top_v["id"]
            wins[vid] += 1
            win_scores.setdefault(vid, []).append(top_sc)

    present_ids = {
        vid
        for vid, cnt in wins.items()
        if cnt >= min_presence and float(np.mean(win_scores[vid])) >= 0.50
    }
    present_vb = [v for v in voicebank if v["id"] in present_ids]
    prototypes = _adapt_prototypes(present_vb, vote_indices, seg_embs, seg_top)

    # Identifica sobras LONGAS (>= 2.2s) realmente longe de todos os presentes (evita "Pessoa 1" fantasma de 1.5s!)
    residual_long: list[int] = []
    for idx in vote_indices:
        e = seg_embs[idx]
        if prototypes:
            best_sc = max(cosine_sim(e, p["emb"]) for p in prototypes)
            if best_sc >= 0.35:
                continue
        residual_long.append(idx)

    min_unknown = 1 if (not prototypes and n_vote < 4) else max(4, int(n_vote * 0.06))
    residual_sec = sum(
        float(sys_segments[i].get("rel_end", sys_segments[i]["end"]))
        - float(sys_segments[i].get("rel_start", sys_segments[i]["start"]))
        for i in residual_long
    )

    unknown_protos: list[dict] = []
    if len(residual_long) >= min_unknown and (not prototypes or residual_sec >= 15.0):
        Xr = np.vstack([seg_embs[i] for i in residual_long])
        if len(Xr) == 1:
            rlbls = np.array([1])
        else:
            dists = np.nan_to_num(pdist(Xr, metric="cosine"), nan=1.0)
            Z = linkage(dists, method="average")
            rlbls = fcluster(Z, t=0.52, criterion="distance")
            if len(set(rlbls)) > max_unknown_speakers:
                rlbls = fcluster(Z, t=max_unknown_speakers, criterion="maxclust")

        rc = Counter(rlbls)
        majors = [k for k, v in rc.items() if v >= min_unknown]
        if not majors and not prototypes:
            majors = [max(rc.keys(), key=lambda k: rc[k])]

        unk_num = 1
        for k in sorted(majors, key=lambda x: rc[x], reverse=True):
            members = [residual_long[p] for p, l in enumerate(rlbls) if l == k]
            cent = np.mean([seg_embs[m] for m in members], axis=0)
            cent /= max(1e-8, float(np.linalg.norm(cent)))

            if prototypes:
                best_k_sim = max(cosine_sim(cent, p["emb"]) for p in prototypes)
                if best_k_sim >= 0.40:
                    continue

            pid, pname = f"pessoa_{unk_num}", f"Pessoa {unk_num}"
            unk_num += 1
            unknown_protos.append({"id": pid, "name": pname, "emb": cent})

    all_protos = prototypes + unknown_protos
    labels = _viterbi_smooth_assignments(sys_segments, seg_embs, all_protos)
    for seg, (sid, sname) in zip(sys_segments, labels):
        seg["speaker_id"] = sid
        seg["speaker"] = sname

    return sys_segments


def clear_voicebank_cache():
    _VOICEBANK_CACHE.clear()


def export_voice_sample_from_session(
    session_dir: Path,
    segments: list[dict],
    target_speaker_id: str,
    dst_m4a: Path,
    max_total_sec: float = 14.0,
) -> bool:
    """Extrai os trechos mais limpos de fala solo de um participante e salva como amostra .m4a em vozes/."""
    src_audio = session_dir / "apenas_participantes.m4a"
    if not src_audio.exists():
        src_audio = session_dir / "call_completa.m4a"
    if not src_audio.exists():
        return False

    # Segmentos do microfone local para evitar trechos com sobreposição de fala
    mic_spans = [
        (float(s["start"]), float(s["end"]))
        for s in segments
        if s.get("speaker_id") != target_speaker_id and s.get("speaker_id") == "me"
    ]

    def has_mic_overlap(s0: float, s1: float) -> bool:
        for m0, m1 in mic_spans:
            if min(s1, m1) - max(s0, m0) > 0.35:
                return True
        return False

    def seg_score(s: dict) -> float:
        dur = float(s["end"]) - float(s["start"])
        words = len((s.get("text") or "").split())
        wps = words / max(0.5, dur)
        # Prefere fala contínua natural (2.5s–15s, ritmo 1.6–4.5 palavras/s, sem música/silêncio)
        if dur < 1.5 or words < 4:
            return -10.0
        score = min(dur, 12.0)
        if 1.6 <= wps <= 4.8:
            score += 8.0
        elif wps < 1.1:
            score -= 15.0  # música ou pausa longa
        if has_mic_overlap(float(s["start"]), float(s["end"])):
            score -= 4.0
        return score

    matching = [s for s in segments if s.get("speaker_id") == target_speaker_id and (float(s["end"]) - float(s["start"])) >= 1.4]
    matching.sort(key=seg_score, reverse=True)
    if not matching:
        return False

    chosen = []
    acc = 0.0
    for seg in matching:
        s0 = float(seg["start"])
        s1 = float(seg["end"])
        dur = min(s1 - s0, max_total_sec - acc, 9.0)
        if dur < 0.9:
            continue
        chosen.append((s0, s0 + dur))
        acc += dur
        if acc >= max_total_sec:
            break

    if not chosen:
        return False

    filter_parts = []
    concat_inputs = []
    for i, (s0, s1) in enumerate(chosen):
        filter_parts.append(f"[0:a]atrim=start={s0:.2f}:end={s1:.2f},asetpts=PTS-STARTPTS[a{i}]")
        concat_inputs.append(f"[a{i}]")
    filter_complex = ";".join(filter_parts) + f";{''.join(concat_inputs)}concat=n={len(chosen)}:v=0:a=1[out]"

    dst_m4a.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-nostdin", "-i", str(src_audio),
        "-filter_complex", filter_complex,
        "-map", "[out]", "-c:a", "aac", "-b:a", "64k", "-ac", "1", str(dst_m4a),
    ]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode == 0 and dst_m4a.exists():
        clear_voicebank_cache()
        return True
    return False
