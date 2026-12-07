import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from diarizer import adapt_prototypes_to_windows, assign_speakers_by_word  # noqa: E402

PROTOS = [{"id": "a", "name": "Ana"}, {"id": "b", "name": "Bia"}]


def _words(t0: float, t1: float, step: float = 0.4) -> list[dict]:
    out = []
    t = t0
    i = 0
    while t + step <= t1 + 1e-6:
        out.append({"start": round(t, 2), "end": round(t + step - 0.05, 2), "word": f" w{i}"})
        t += step
        i += 1
    return out


def _segment(words: list[dict], offset: float = 100.0) -> dict:
    s0, s1 = words[0]["start"], words[-1]["end"]
    return {
        "start": round(s0 + offset, 2),
        "end": round(s1 + offset, 2),
        "rel_start": s0,
        "rel_end": s1,
        "speaker_id": "participante",
        "speaker": "Participante",
        "text": "".join(w["word"] for w in words).strip(),
        "rms": 0.05,
        "language": "pt",
        "words": words,
    }


def _windows(t0: float, t1: float, who, hop: float = 0.5):
    centers = np.arange(t0, t1 + 1e-6, hop)
    sims = np.array([[0.7, 0.4] if who(c) == "a" else [0.4, 0.7] for c in centers], dtype=np.float32)
    return centers, sims


class AtribuicaoPorPalavraTest(unittest.TestCase):
    def test_interrupcao_curta_no_meio_do_monologo_vira_fala_separada(self):
        seg = _segment(_words(0.0, 20.0))
        centers, sims = _windows(0.0, 20.0, lambda c: "b" if 8.0 <= c < 11.0 else "a")

        out = assign_speakers_by_word([seg], centers, sims, PROTOS)

        self.assertEqual([s["speaker_id"] for s in out], ["a", "b", "a"])
        self.assertAlmostEqual(out[1]["rel_start"], 8.0, delta=0.5)
        self.assertAlmostEqual(out[1]["rel_end"], 11.0, delta=0.5)
        self.assertAlmostEqual(out[1]["start"], out[1]["rel_start"] + 100.0, places=2)
        self.assertEqual(out[1]["speaker"], "Bia")
        self.assertEqual(" ".join(s["text"] for s in out), seg["text"])
        self.assertTrue(all("words" not in s for s in out))

    def test_ruido_de_uma_janela_nao_picota_o_monologo(self):
        seg = _segment(_words(0.0, 20.0))
        centers, sims = _windows(0.0, 20.0, lambda c: "b" if abs(c - 10.0) < 0.1 else "a")

        out = assign_speakers_by_word([seg], centers, sims, PROTOS)

        self.assertEqual([s["speaker_id"] for s in out], ["a"])

    def test_troca_entre_segmentos_separados_por_pausa(self):
        seg1 = _segment(_words(0.0, 4.0))
        seg2 = _segment(_words(5.5, 9.5))
        centers, sims = _windows(0.0, 9.5, lambda c: "a" if c < 4.75 else "b")

        out = assign_speakers_by_word([seg1, seg2], centers, sims, PROTOS)

        self.assertEqual([s["speaker_id"] for s in out], ["a", "b"])

    def test_segmento_sem_tempo_por_palavra_e_quebrado_com_tempo_estimado_pelo_texto(self):
        seg = _segment(_words(0.0, 4.0))
        seg.pop("words")
        centers, sims = _windows(0.0, 4.0, lambda c: "a" if c < 2.0 else "b")

        out = assign_speakers_by_word([seg], centers, sims, PROTOS)

        self.assertEqual([s["speaker_id"] for s in out], ["a", "b"])
        self.assertAlmostEqual(out[1]["rel_start"], 2.0, delta=0.5)
        self.assertEqual(" ".join(s["text"] for s in out), seg["text"])

    def test_segmento_de_uma_palavra_sem_tempo_fica_inteiro(self):
        seg = _segment(_words(0.0, 0.4))
        seg.pop("words")
        centers, sims = _windows(0.0, 0.5, lambda c: "b")

        out = assign_speakers_by_word([seg], centers, sims, PROTOS)

        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["speaker_id"], "b")
        self.assertEqual(out[0]["start"], seg["start"])


class AdaptacaoDeProtipoTest(unittest.TestCase):
    def test_amostra_fraca_e_puxada_para_a_voz_da_call(self):
        rng = np.random.default_rng(0)

        def unit(v):
            return v / np.linalg.norm(v)

        voz_a, voz_b = unit(rng.normal(size=16)), unit(rng.normal(size=16))
        amostra_b = unit(voz_b + 0.9 * unit(rng.normal(size=16)))
        protos = [{"id": "a", "name": "Ana", "emb": voz_a}, {"id": "b", "name": "Bia", "emb": amostra_b}]
        janelas = np.vstack([unit(voz_a + 0.2 * rng.normal(size=16)) for _ in range(20)]
                            + [unit(voz_b + 0.2 * rng.normal(size=16)) for _ in range(10)])

        adaptados = adapt_prototypes_to_windows(protos, janelas)

        self.assertGreater(float(adaptados[1]["emb"] @ voz_b), float(amostra_b @ voz_b))
        self.assertGreater(float(adaptados[0]["emb"] @ voz_a), 0.9)


if __name__ == "__main__":
    unittest.main()
