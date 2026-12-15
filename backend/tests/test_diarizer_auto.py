import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import diarizer  # noqa: E402

SR = 16000
DIM = 8


def _eixo(i: int) -> np.ndarray:
    v = np.zeros(DIM, dtype=np.float32)
    v[i] = 1.0
    return v


def _voz(*partes: tuple[float, int]) -> np.ndarray:
    v = sum(peso * _eixo(i) for peso, i in partes)
    return (v / np.linalg.norm(v)).astype(np.float32)


def _call(vozes: list[np.ndarray], falas_por_voz: int = 6, dur: float = 3.0,
          texto: str = "vamos revisar isso hoje"):
    """Monta uma call em que cada fala tem um código no áudio que o extrator falso troca pela voz."""
    segs, partes, t = [], [], 0.0
    for codigo, _ in enumerate(vozes, 1):
        for _ in range(falas_por_voz):
            segs.append({"start": t, "end": t + dur, "rel_start": t, "rel_end": t + dur, "text": texto})
            partes.append(np.full(int(dur * SR), float(codigo), dtype=np.float32))
            t += dur
    audio = np.concatenate(partes)

    def extrair(trecho, sr=SR):
        return vozes[int(round(float(trecho[len(trecho) // 2]))) - 1].copy()

    return audio, segs, extrair


def _rotular_pela_voz_mais_parecida(sys_audio, sys_segments, seg_embs, prototypes, sr):
    for seg, emb in zip(sys_segments, seg_embs):
        melhor = max(prototypes, key=lambda p: diarizer.cosine_sim(emb, p["emb"]))
        seg["speaker_id"], seg["speaker"] = melhor["id"], melhor["name"]
    return sys_segments


def _rodar(vozes_da_call, banco, falas_por_voz: int = 6):
    audio, segs, extrair = _call(vozes_da_call, falas_por_voz)
    with mock.patch.object(diarizer, "get_extractor", return_value=object()), \
            mock.patch.object(diarizer, "extract_embedding", side_effect=extrair), \
            mock.patch.object(diarizer, "load_voicebank", return_value=banco), \
            mock.patch.object(diarizer, "_label_by_word", side_effect=_rotular_pela_voz_mais_parecida):
        out = diarizer.diarize_system_segments(audio, segs, Path("/nao/usado"), [], selected_ids=None)
    return [s["speaker"] for s in out]


class AutoDetectarTest(unittest.TestCase):
    def test_voz_parecida_mas_fraca_com_alguem_do_banco_vira_pessoa_n(self):
        carlos = {"id": "carlos", "name": "Carlos", "emb": _voz((0.6, 0), (0.8, 3))}
        nomes = _rodar([_eixo(0)], [carlos])
        self.assertEqual(set(nomes), {"Pessoa 1"})

    def test_voz_que_bate_forte_com_o_banco_recebe_o_nome(self):
        ana = {"id": "ana", "name": "Ana", "emb": _voz((0.9, 0), (0.436, 3))}
        nomes = _rodar([_eixo(0), _eixo(1)], [ana])
        self.assertEqual(nomes[:6], ["Ana"] * 6)
        self.assertEqual(nomes[6:], ["Pessoa 1"] * 6)

    def test_empate_entre_duas_vozes_do_banco_nao_escolhe_nenhuma(self):
        ana = {"id": "ana", "name": "Ana", "emb": _voz((0.75, 0), (0.66, 3))}
        bia = {"id": "bia", "name": "Bia", "emb": _voz((0.72, 0), (0.69, 4))}
        nomes = _rodar([_eixo(0)], [ana, bia])
        self.assertEqual(set(nomes), {"Pessoa 1"})

    def test_ausente_do_banco_nao_aparece_quando_ninguem_bate(self):
        carlos = {"id": "carlos", "name": "Carlos", "emb": _voz((0.55, 0), (0.55, 1), (0.63, 3))}
        nomes = _rodar([_eixo(0), _eixo(1), _eixo(2)], [carlos])
        self.assertNotIn("Carlos", nomes)
        self.assertEqual(len(set(nomes)), 3)

    def test_quem_fala_pouco_nao_e_engolido_por_quem_domina_a_call(self):
        nomes = _rodar([_eixo(0)] * 4 + [_eixo(1)], [], falas_por_voz=3)
        self.assertEqual(nomes[:12], ["Pessoa 1"] * 12)
        self.assertEqual(nomes[12:], ["Pessoa 2"] * 3)

    def test_fala_unica_de_3s_de_voz_diferente_vira_pessoa(self):
        nomes = _rodar([_eixo(0)] * 4 + [_eixo(1)], [], falas_por_voz=1)
        self.assertEqual(nomes, ["Pessoa 1"] * 4 + ["Pessoa 2"])

    def test_tres_vozes_com_falas_de_tamanhos_diferentes_saem_separadas(self):
        nomes = _rodar([_eixo(0)] * 4 + [_eixo(1), _eixo(2)], [], falas_por_voz=1)
        self.assertEqual(len(set(nomes)), 3)

    def test_fala_curta_parecida_com_quem_domina_nao_vira_pessoa_nova(self):
        parecida = _voz((0.6, 0), (0.8, 1))
        nomes = _rodar([_eixo(0)] * 4 + [parecida], [], falas_por_voz=1)
        self.assertEqual(set(nomes), {"Pessoa 1"})

    def test_reuniao_com_seis_vozes_nao_junta_ninguem(self):
        nomes = _rodar([_eixo(i) for i in range(6)], [], falas_por_voz=2)
        self.assertEqual(len(set(nomes)), 6)

    def test_resmungo_de_uma_palavra_nao_vira_pessoa(self):
        audio, segs, extrair = _call([_eixo(0)] * 4 + [_eixo(1)], 1)
        segs[-1]["text"] = "hum"
        with mock.patch.dict(globals(), {"_call": lambda *_: (audio, segs, extrair)}):
            nomes = _rodar([], [])
        self.assertEqual(set(nomes), {"Pessoa 1"})

    def test_voz_escondida_num_trecho_do_whisper_e_achada_pela_pausa(self):
        falas = [(1, 4.0), (1, 4.0), (1, 4.0), (2, 3.0)]
        audio, inicios, t = [], [], 0.0
        for codigo, dur in falas:
            inicios.append(t)
            audio += [np.full(int(dur * SR), float(codigo), dtype=np.float32), np.zeros(SR, dtype=np.float32)]
            t += dur + 1.0
        segs = [
            {"start": i, "end": i + 4.0, "rel_start": i, "rel_end": i + 4.0, "text": "vamos revisar isso hoje"}
            for i in inicios[:2]
        ]
        segs.append({"start": inicios[2], "end": inicios[3] + 3.0, "rel_start": inicios[2],
                     "rel_end": inicios[3] + 3.0, "text": "vamos revisar isso hoje pode ser amanha"})

        def extrair(trecho, sr=SR):
            fala = trecho[trecho > 0]
            media = float(fala.mean())
            return _voz((2.0 - media, 0), (media - 1.0, 1))

        vozes = []
        with mock.patch.object(diarizer, "get_extractor", return_value=object()), \
                mock.patch.object(diarizer, "extract_embedding", side_effect=extrair), \
                mock.patch.object(diarizer, "load_voicebank", return_value=[]), \
                mock.patch.object(diarizer, "_label_by_word", side_effect=lambda a, s, e, p, sr: vozes.extend(p) or s):
            diarizer.diarize_system_segments(np.concatenate(audio), segs, Path("/nao/usado"), [], selected_ids=None)
        self.assertEqual([v["name"] for v in vozes], ["Pessoa 1", "Pessoa 2"])


class JuntarMesmaVozTest(unittest.TestCase):
    def test_junta_grupos_parecidos_e_mantem_os_diferentes(self):
        grupos = [
            {"dur": 30.0, "cent": _eixo(0), "words": 50, "voice": None},
            {"dur": 10.0, "cent": _voz((0.8, 0), (0.6, 1)), "words": 20, "voice": None},
            {"dur": 5.0, "cent": _eixo(2), "words": 8, "voice": None},
        ]
        juntos = diarizer._merge_same_voice(grupos)
        self.assertEqual(sorted(g["dur"] for g in juntos), [5.0, 40.0])


if __name__ == "__main__":
    unittest.main()
