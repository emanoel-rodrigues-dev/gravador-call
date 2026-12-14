import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import transcriber  # noqa: E402

SR = 16000


def _fala(seed: int, segundos: float = 20.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(SR * segundos)
    marcas = rng.random(int(segundos / 0.15) + 2) ** 2
    envelope = np.interp(np.arange(n), np.linspace(0, n, len(marcas)), marcas)
    return (rng.standard_normal(n) * envelope * 0.2).astype(np.float32)


def _seg(texto: str, ini: float, fim: float, rms: float, speaker: str, echo_corr=None) -> dict:
    return {
        "text": texto,
        "rel_start": ini,
        "rel_end": fim,
        "start": ini,
        "end": fim,
        "rms": rms,
        "speaker_id": speaker,
        "speaker": speaker,
        "echo_corr": echo_corr,
    }


class CorrelacaoDeEcoTest(unittest.TestCase):
    def test_copia_atrasada_e_mais_baixa_da_call_tem_correlacao_alta(self):
        call = _fala(1)
        atraso = int(0.12 * SR)
        mic = np.zeros_like(call)
        mic[atraso:] = call[:-atraso] * 0.6
        c = transcriber.echo_correlation(
            transcriber.band_envelope(mic), transcriber.band_envelope(call), 2.0, 12.0
        )
        self.assertGreaterEqual(c, transcriber.ECHO_CORR_MIN)

    def test_fala_independente_tem_correlacao_baixa(self):
        c = transcriber.echo_correlation(
            transcriber.band_envelope(_fala(2)), transcriber.band_envelope(_fala(3)), 2.0, 12.0
        )
        self.assertLess(c, transcriber.ECHO_CORR_MIN)

    def test_trecho_curto_demais_nao_e_medido(self):
        env = transcriber.band_envelope(_fala(4))
        self.assertIsNone(transcriber.echo_correlation(env, env, 3.0, 3.3))


class DescarteDeEcoTest(unittest.TestCase):
    def setUp(self):
        self.call_audio = _fala(5, 10.0)
        self.call_seg = _seg("outra pessoa falando de outra coisa", 0.0, 10.0, 0.05, "p1")

    def _roda(self, mic_seg):
        return transcriber.deduplicate_bleed([mic_seg], [self.call_seg], None, self.call_audio)

    def test_descarta_trecho_do_microfone_que_acompanha_a_call_mesmo_mais_alto_que_ela(self):
        saida = self._roda(_seg("texto sem nada a ver", 1.0, 5.0, 0.5, "me", echo_corr=0.9))
        self.assertEqual([s["speaker_id"] for s in saida], ["p1"])

    def test_mantem_trecho_que_nao_acompanha_a_call(self):
        saida = self._roda(_seg("texto sem nada a ver", 1.0, 5.0, 0.5, "me", echo_corr=0.2))
        self.assertIn("me", [s["speaker_id"] for s in saida])

    def test_mantem_trecho_quando_a_call_esta_em_silencio(self):
        mudo = np.zeros(10 * SR, dtype=np.float32)
        saida = transcriber.deduplicate_bleed(
            [_seg("texto sem nada a ver", 1.0, 5.0, 0.5, "me", echo_corr=0.95)], [], None, mudo
        )
        self.assertEqual([s["speaker_id"] for s in saida], ["me"])

    def test_mantem_trecho_sem_medida_de_correlacao(self):
        saida = self._roda(_seg("texto sem nada a ver", 1.0, 5.0, 0.5, "me", echo_corr=None))
        self.assertIn("me", [s["speaker_id"] for s in saida])


if __name__ == "__main__":
    unittest.main()
