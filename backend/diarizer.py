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
from concurrent.futures import ThreadPoolExecutor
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

AUTO_CLUSTER_CUT = 0.45
AUTO_MIN_GROUP_SEC = 8.0
AUTO_SHORT_MIN_SEC = 1.8
AUTO_SHORT_SAME_SIM = 0.40
AUTO_SHORT_MIN_WORDS = 2
AUTO_SAME_VOICE_SIM = 0.65
TURN_MIN_RMS = 0.004
TURN_PAUSE_SEC = 0.35
TURN_MAX_SEC = 8.0
AUTO_NAME_MIN_SIM = 0.65
AUTO_NAME_MARGIN = 0.08
AUTO_MERGE_SIM = 0.60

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


WORD_WINDOW_SEC = 1.5
WORD_WINDOW_HOP = 0.5
WORD_SWITCH_PEN = 0.15
WORD_SWITCH_PEN_PAUSE = 0.05


def window_embeddings(
    sys_audio: np.ndarray,
    sys_segments: list[dict],
    sr: int = 16000,
) -> tuple[np.ndarray, np.ndarray]:
    """Embeddings de janelas curtas (1.5s, passo 0.5s) sobre a fala: (centros, embs[n, D])."""
    spans = sorted(
        (float(s.get("rel_start", s["start"])), float(s.get("rel_end", s["end"]))) for s in sys_segments
    )
    regions: list[list[float]] = []
    for s0, s1 in spans:
        if regions and s0 - regions[-1][1] <= 0.5:
            regions[-1][1] = max(regions[-1][1], s1)
        else:
            regions.append([s0, s1])

    bounds: list[tuple[float, float]] = []
    for r0, r1 in regions:
        if r1 - r0 <= WORD_WINDOW_SEC:
            starts = [r0]
        else:
            starts = list(np.arange(r0, r1 - WORD_WINDOW_SEC, WORD_WINDOW_HOP)) + [r1 - WORD_WINDOW_SEC]
        bounds += [(float(w0), min(r1, float(w0) + WORD_WINDOW_SEC)) for w0 in starts]

    def embed(b: tuple[float, float]) -> Optional[np.ndarray]:
        return extract_embedding(sys_audio[max(0, int(b[0] * sr)):min(len(sys_audio), int(b[1] * sr))], sr=sr)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(embed, bounds))
    centers = [(w0 + w1) / 2.0 for (w0, w1), e in zip(bounds, results) if e is not None]
    embs = [e for e in results if e is not None]
    if not embs:
        return np.zeros(0, dtype=np.float32), np.zeros((0, 0), dtype=np.float32)
    order = np.argsort(centers)
    return np.asarray(centers, dtype=np.float32)[order], np.vstack(embs).astype(np.float32)[order]


def adapt_prototypes_to_windows(prototypes: list[dict], embs: np.ndarray, rounds: int = 3) -> list[dict]:
    """
    Puxa cada protótipo para a voz da própria call usando as janelas em que ele vence com folga
    (sim >= 0.45 e margem >= 0.10). Mantém 30% do protótipo original como âncora para não derivar.
    """
    P = np.vstack([p["emb"] for p in prototypes])
    for _ in range(rounds):
        S = embs @ P.T
        order = np.argsort(-S, axis=1)
        rows = np.arange(len(S))
        top = S[rows, order[:, 0]]
        sec = S[rows, order[:, 1]]
        newP = []
        for k in range(len(P)):
            sel = (order[:, 0] == k) & (top >= 0.45) & (top - sec >= 0.10)
            if int(sel.sum()) >= 6:
                m = embs[sel].mean(axis=0)
                m /= max(1e-8, float(np.linalg.norm(m)))
                q = 0.3 * prototypes[k]["emb"] + 0.7 * m
                newP.append(q / max(1e-8, float(np.linalg.norm(q))))
            else:
                newP.append(P[k])
        P = np.vstack(newP)
    return [{**p, "emb": P[k]} for k, p in enumerate(prototypes)]


def _estimate_word_times(text: str, r0: float, r1: float) -> list[dict]:
    tokens = text.split()
    if len(tokens) < 2:
        return []
    sizes = [len(t) + 1 for t in tokens]
    total = float(sum(sizes))
    out, t = [], r0
    for tok, size in zip(tokens, sizes):
        dur = (r1 - r0) * size / total
        out.append({"start": t, "end": t + dur, "word": " " + tok})
        t += dur
    return out


def assign_speakers_by_word(
    sys_segments: list[dict],
    centers: np.ndarray,
    sims: np.ndarray,
    prototypes: list[dict],
) -> list[dict]:
    """
    Atribui o locutor palavra a palavra (Viterbi sobre a sequência de palavras, evidência em
    similaridade x segundos) e quebra cada segmento do Whisper onde o locutor muda.
    Sem `words` no segmento, o tempo de cada palavra é estimado pelo tamanho do texto dentro do
    segmento (os segmentos crus têm ~2s e a janela de voz tem resolução de ~0.5s, então quase não
    muda o resultado e evita o custo do word_timestamps do Whisper).
    """
    K = len(prototypes)
    units: list[tuple[int, float, float, str]] = []
    for si, seg in enumerate(sys_segments):
        r0 = float(seg.get("rel_start", seg["start"]))
        r1 = float(seg.get("rel_end", seg["end"]))
        words = [w for w in (seg.get("words") or []) if (w.get("word") or "").strip()]
        if not words:
            words = _estimate_word_times(seg.get("text", ""), r0, r1)
        if not words:
            units.append((si, r0, r1, seg.get("text", "")))
            continue
        for w in words:
            w0 = min(max(float(w["start"]), r0), r1)
            w1 = min(max(float(w["end"]), w0), r1)
            units.append((si, w0, w1, w["word"]))

    n = len(units)
    emit = np.zeros((n, K), dtype=np.float32)
    for i, (_, u0, u1, _) in enumerate(units):
        if len(centers) == 0:
            break
        inside = (centers >= u0) & (centers <= u1)
        if inside.any():
            ev = sims[inside].mean(axis=0)
        else:
            mid = (u0 + u1) / 2.0
            if float(np.min(np.abs(centers - mid))) > WORD_WINDOW_SEC:
                continue
            ev = np.array([np.interp(mid, centers, sims[:, k]) for k in range(K)], dtype=np.float32)
        emit[i] = ev * max(0.15, u1 - u0)

    dp = np.zeros((n, K), dtype=np.float32)
    back = np.zeros((n, K), dtype=np.int32)
    dp[0] = emit[0]
    for i in range(1, n):
        gap = units[i][1] - units[i - 1][2]
        pen = WORD_SWITCH_PEN_PAUSE if gap >= 1.0 else WORD_SWITCH_PEN
        stay = dp[i - 1]
        best = int(np.argmax(stay))
        for k in range(K):
            if stay[k] >= stay[best] - pen:
                dp[i, k], back[i, k] = stay[k] + emit[i, k], k
            else:
                dp[i, k], back[i, k] = stay[best] - pen + emit[i, k], best
    path = [0] * n
    path[-1] = int(np.argmax(dp[-1]))
    for i in range(n - 1, 0, -1):
        path[i - 1] = int(back[i, path[i]])

    out: list[dict] = []
    i = 0
    while i < n:
        si = units[i][0]
        j = i
        while j + 1 < n and units[j + 1][0] == si and path[j + 1] == path[i]:
            j += 1
        seg = sys_segments[si]
        p = prototypes[path[i]]
        piece = {k: v for k, v in seg.items() if k != "words"}
        whole = i == 0 or units[i - 1][0] != si
        whole = whole and (j + 1 == n or units[j + 1][0] != si)
        if not whole:
            offset = float(seg["start"]) - float(seg.get("rel_start", seg["start"]))
            piece["rel_start"] = units[i][1]
            piece["rel_end"] = units[j][2]
            piece["start"] = round(units[i][1] + offset, 2)
            piece["end"] = round(units[j][2] + offset, 2)
            piece["text"] = "".join(u[3] for u in units[i:j + 1]).strip()
        piece["speaker_id"] = p["id"]
        piece["speaker"] = p["name"]
        out.append(piece)
        i = j + 1
    return out


def _label_by_word(
    sys_audio: np.ndarray,
    sys_segments: list[dict],
    seg_embs: list[Optional[np.ndarray]],
    prototypes: list[dict],
    sr: int,
) -> list[dict]:
    centers, embs = window_embeddings(sys_audio, sys_segments, sr=sr)
    if len(centers) == 0:
        labels = _viterbi_smooth_assignments(sys_segments, seg_embs, prototypes)
        for seg, (sid, sname) in zip(sys_segments, labels):
            seg["speaker_id"] = sid
            seg["speaker"] = sname
        return sys_segments
    adapted = adapt_prototypes_to_windows(prototypes, embs)
    sims = embs @ np.vstack([p["emb"] for p in adapted]).T
    return assign_speakers_by_word(sys_segments, centers, sims, adapted)


def _merge_same_voice(groups: list[dict]) -> list[dict]:
    groups = list(groups)
    while len(groups) > 1:
        sim, i, j = max(
            (cosine_sim(a["cent"], b["cent"]), i, j)
            for i, a in enumerate(groups)
            for j, b in enumerate(groups)
            if i < j
        )
        if sim < AUTO_SAME_VOICE_SIM:
            break
        a, b = groups[i], groups.pop(j)
        cent = a["cent"] * a["dur"] + b["cent"] * b["dur"]
        cent /= max(1e-8, float(np.linalg.norm(cent)))
        groups[i] = {"dur": a["dur"] + b["dur"], "cent": cent, "words": a["words"] + b["words"], "voice": None}
    return groups


def speech_turns(audio: np.ndarray, sr: int = 16000) -> list[tuple[float, float]]:
    """Trechos de fala separados por pausa; fala longa sem pausa é fatiada."""
    hop = int(sr * 0.05)
    n = len(audio) // hop
    if n == 0:
        return []
    rms = np.sqrt(np.mean(audio[: n * hop].reshape(n, hop) ** 2, axis=1))
    active = rms >= max(TURN_MIN_RMS, float(np.percentile(rms, 95)) * 0.06)
    turns: list[list[float]] = []
    for i in np.flatnonzero(active):
        t0, t1 = i * hop / sr, (i + 1) * hop / sr
        if turns and t0 - turns[-1][1] <= TURN_PAUSE_SEC:
            turns[-1][1] = t1
        else:
            turns.append([t0, t1])
    out: list[tuple[float, float]] = []
    for t0, t1 in turns:
        parts = max(1, int(np.ceil((t1 - t0) / TURN_MAX_SEC)))
        step = (t1 - t0) / parts
        out += [(t0 + p * step, t0 + (p + 1) * step) for p in range(parts)]
    return out


def _words_between(sys_segments: list[dict], t0: float, t1: float) -> int:
    total = 0.0
    for seg in sys_segments:
        s0 = float(seg.get("rel_start", seg["start"]))
        s1 = float(seg.get("rel_end", seg["end"]))
        overlap = min(s1, t1) - max(s0, t0)
        if overlap > 0:
            total += len(str(seg.get("text", "")).split()) * overlap / max(0.1, s1 - s0)
    return int(round(total))


def diarize_system_segments(
    sys_audio: np.ndarray,
    sys_segments: list[dict],
    vozes_dir: Path,
    contacts: list[dict],
    selected_ids: Optional[list[str]] = None,
    sr: int = 16000,
    max_unknown_speakers: int = 8,
) -> list[dict]:
    """
    Diarização Híbrida em 2 Estágios + Viterbi Temporal:
    - Roster fechado (`selected_ids` informado): trava nos participantes selecionados com adaptação de sessão + Viterbi.
    - Auto-detectar (`selected_ids` vazio): agrupa as falas >= 2.0s por voz e junta os grupos da mesma voz.
      Vira pessoa quem soma >= 8s, ou quem fala pouco mas não se parece com ninguém. Cada pessoa ganha nome
      de `vozes/` só se bater forte e sem empate; senão vira `Pessoa N`.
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
        return _label_by_word(sys_audio, sys_segments, seg_embs, prototypes, sr)

    # Caso 3: Auto-detectar. Primeiro separa as vozes da call em grupos, depois só dá nome conhecido ao grupo
    # que bate forte e sem empate com uma voz de vozes/; o resto vira Pessoa N (nome errado é pior que Pessoa N).
    cluster_idx = long_indices if len(long_indices) >= 2 else valid_indices

    def _dur(i: int) -> float:
        seg = sys_segments[i]
        return float(seg.get("rel_end", seg["end"])) - float(seg.get("rel_start", seg["start"]))

    if len(cluster_idx) == 1:
        lbls = np.array([1])
    else:
        X = np.vstack([seg_embs[i] for i in cluster_idx])
        lbls = fcluster(
            linkage(np.nan_to_num(pdist(X, metric="cosine"), nan=1.0), method="average"),
            t=AUTO_CLUSTER_CUT,
            criterion="distance",
        )

    groups = []
    for k in set(lbls.tolist()):
        members = [cluster_idx[j] for j in range(len(cluster_idx)) if lbls[j] == k]
        cent = np.mean([seg_embs[m] for m in members], axis=0)
        cent /= max(1e-8, float(np.linalg.norm(cent)))
        words = sum(len(str(sys_segments[m].get("text", "")).split()) for m in members)
        groups.append({"dur": sum(_dur(m) for m in members), "cent": cent, "words": words, "voice": None})
    # A mesma voz costuma sair partida em vários grupos numa call longa: junta os que se parecem demais
    groups = _merge_same_voice(groups)
    groups.sort(key=lambda g: g["dur"], reverse=True)

    big = [g for g in groups if g["dur"] >= AUTO_MIN_GROUP_SEC] or groups[:1]
    for g in groups[len(big):]:
        if g["dur"] >= AUTO_SHORT_MIN_SEC and g["words"] >= AUTO_SHORT_MIN_WORDS and all(cosine_sim(g["cent"], o["cent"]) < AUTO_SHORT_SAME_SIM for o in big):
            big.append(g)
    # Os trechos do Whisper cortam falas curtas ao meio e juntam duas pessoas no mesmo trecho; as pausas do
    # áudio não. Quem só apareceu numa fala curta entra por aqui, se não se parecer com nenhuma voz já criada.
    for t0, t1 in sorted(speech_turns(sys_audio, sr), key=lambda t: t[0] - t[1]):
        if t1 - t0 < AUTO_SHORT_MIN_SEC or _words_between(sys_segments, t0, t1) < AUTO_SHORT_MIN_WORDS:
            continue
        emb = extract_embedding(sys_audio[int(t0 * sr):int(t1 * sr)], sr=sr)
        if emb is not None and all(cosine_sim(emb, o["cent"]) < AUTO_SHORT_SAME_SIM for o in big):
            big.append({"dur": t1 - t0, "cent": emb, "words": 0, "voice": None})
    for g in big:
        scores = sorted((cosine_sim(g["cent"], v["emb"]) for v in voicebank), reverse=True)
        if not scores:
            continue
        best_v = max(voicebank, key=lambda v: cosine_sim(g["cent"], v["emb"]))
        second = scores[1] if len(scores) > 1 else -1.0
        if scores[0] >= AUTO_NAME_MIN_SIM and scores[0] - second >= AUTO_NAME_MARGIN:
            g["voice"] = best_v

    named = [g for g in big if g["voice"] is not None]
    known: dict[str, dict] = {}
    for g in named:
        known.setdefault(g["voice"]["id"], {"voice": g["voice"], "parts": []})["parts"].append(g)

    unknown = []
    for g in big:
        if g["voice"] is not None:
            continue
        near = max(named, key=lambda n: cosine_sim(g["cent"], n["cent"]), default=None)
        if near is not None and cosine_sim(g["cent"], near["cent"]) >= AUTO_MERGE_SIM:
            known[near["voice"]["id"]]["parts"].append(g)
        else:
            unknown.append(g)

    all_protos: list[dict] = []
    for item in known.values():
        total = sum(g["dur"] for g in item["parts"])
        cent = sum(g["cent"] * g["dur"] for g in item["parts"]) / total
        cent /= max(1e-8, float(np.linalg.norm(cent)))
        emb = 0.3 * item["voice"]["emb"] + 0.7 * cent
        emb /= max(1e-8, float(np.linalg.norm(emb)))
        all_protos.append({"id": item["voice"]["id"], "name": item["voice"]["name"], "emb": emb})
    for n, g in enumerate(unknown[:max_unknown_speakers], 1):
        all_protos.append({"id": f"pessoa_{n}", "name": f"Pessoa {n}", "emb": g["cent"]})

    if len(all_protos) >= 2:
        return _label_by_word(sys_audio, sys_segments, seg_embs, all_protos, sr)
    for seg in sys_segments:
        seg["speaker_id"] = all_protos[0]["id"]
        seg["speaker"] = all_protos[0]["name"]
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
