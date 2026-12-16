import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mics import resumo_microfones  # noqa: E402

MAC = 1
FONE = 2
TEAMS_AUDIO = 3
AGREGADO = 4
ENTRADAS = {
    MAC: ("Microfone (MacBook Pro)", "bltn"),
    FONE: ("Headset", "usb "),
    TEAMS_AUDIO: ("Microsoft Teams Audio", "virt"),
    AGREGADO: ("CADefaultDeviceAggregate", "grup"),
}
GRAVADOR = 100


def proc(pid, bundle, entradas, rodando=True):
    return {"pid": pid, "bundle": bundle, "rodando": rodando, "entradas": entradas}


class ResumoMicrofonesTest(unittest.TestCase):
    def test_parado_mostra_o_padrao_do_mac(self):
        r = resumo_microfones(ENTRADAS, MAC, [], None)
        self.assertEqual(r, {"mic": "Microfone (MacBook Pro)", "teams_outro_mic": None})

    def test_gravando_mostra_o_que_o_gravador_abriu(self):
        r = resumo_microfones(ENTRADAS, MAC, [proc(GRAVADOR, "", [FONE])], GRAVADOR)
        self.assertEqual(r["mic"], "Headset")

    def test_avisa_quando_o_teams_usa_outro_microfone(self):
        teams = proc(7, "com.microsoft.teams2.modulehost", [FONE])
        r = resumo_microfones(ENTRADAS, MAC, [teams], None)
        self.assertEqual(r["teams_outro_mic"], "Headset")

    def test_nao_avisa_quando_o_teams_usa_o_mesmo(self):
        teams = proc(7, "com.microsoft.teams2.modulehost", [MAC, TEAMS_AUDIO])
        r = resumo_microfones(ENTRADAS, MAC, [teams], None)
        self.assertIsNone(r["teams_outro_mic"])

    def test_nao_avisa_por_dispositivo_virtual_ou_agregado(self):
        teams = proc(7, "com.microsoft.teams2", [TEAMS_AUDIO, AGREGADO])
        r = resumo_microfones(ENTRADAS, MAC, [teams], None)
        self.assertIsNone(r["teams_outro_mic"])

    def test_nao_avisa_com_teams_aberto_sem_usar_microfone(self):
        teams = proc(7, "com.microsoft.teams2", [FONE], rodando=False)
        r = resumo_microfones(ENTRADAS, MAC, [teams], None)
        self.assertIsNone(r["teams_outro_mic"])

    def test_outro_programa_usando_outro_microfone_nao_avisa(self):
        outro = proc(8, "com.apple.QuickTimePlayerX", [FONE])
        r = resumo_microfones(ENTRADAS, MAC, [outro], None)
        self.assertIsNone(r["teams_outro_mic"])


if __name__ == "__main__":
    unittest.main()
