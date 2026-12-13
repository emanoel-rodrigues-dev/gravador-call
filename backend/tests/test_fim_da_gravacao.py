import signal
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server  # noqa: E402

TCC_LOG = "ERRO ao iniciar captura do sistema: O usuário recusou os TCCs para aplicativo, janela, captura de tela\n"


class MensagemDeFalhaTest(unittest.TestCase):
    def test_permissao_de_tela_negada_aponta_o_ajuste_certo(self):
        msg = server.recorder_failure_message(TCC_LOG, 0)
        self.assertIn("Gravação do Áudio do Sistema e da Tela", msg)

    def test_crash_do_microfone_aponta_o_ajuste_do_microfone(self):
        msg = server.recorder_failure_message("", -signal.SIGABRT)
        self.assertIn("Microfone", msg)

    def test_outro_erro_mostra_a_ultima_linha_do_log(self):
        msg = server.recorder_failure_message("linha 1\nfalhou feio\n", 1)
        self.assertIn("falhou feio", msg)


class FimDaGravacaoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gravacoes = Path(self.tmp.name)
        self.log = self.gravacoes / ".gravador.log"
        self.patches = [
            mock.patch.object(server, "GRAVACOES_DIR", self.gravacoes),
            mock.patch.object(server, "RECORDER_LOG", self.log),
            mock.patch.object(server, "RECORDER_PROC", None),
        ]
        for p in self.patches:
            p.start()
        server.STATE["last_error"] = None

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_pasta_vazia_vira_erro_na_tela_e_nao_transcreve(self):
        (self.gravacoes / "call_x").mkdir()
        self.log.write_text(TCC_LOG, encoding="utf-8")
        with mock.patch.object(server, "start_transcription_thread") as transcrever:
            server.finish_recording("call_x", True, {})
        transcrever.assert_not_called()
        self.assertIn("Gravação do Áudio do Sistema e da Tela", server.STATE["last_error"])

    def test_com_audio_transcreve_depois_que_o_gravador_termina(self):
        sdir = self.gravacoes / "call_y"
        sdir.mkdir()
        (sdir / "apenas_voce.m4a").write_bytes(b"x")
        with mock.patch.object(server, "start_transcription_thread") as transcrever:
            server.finish_recording("call_y", True, {"mode": "reuniao"})
        transcrever.assert_called_once_with("call_y", mode="reuniao")
        self.assertIsNone(server.STATE["last_error"])

    def test_projeto_escolhido_fica_gravado_na_sessao(self):
        reunioes = self.gravacoes / "reunioes"
        (reunioes / "Alfa").mkdir(parents=True)
        sdir = self.gravacoes / "call_p"
        sdir.mkdir()
        (sdir / "apenas_voce.m4a").write_bytes(b"x")
        with mock.patch.object(server, "REUNIOES_DIR", reunioes), \
                mock.patch.object(server, "start_transcription_thread"):
            server.finish_recording("call_p", False, {}, "Alfa")
            self.assertEqual(server.session_project(sdir), "Alfa")

    def test_projeto_que_nao_existe_mais_e_ignorado(self):
        reunioes = self.gravacoes / "reunioes"
        reunioes.mkdir()
        sdir = self.gravacoes / "call_q"
        sdir.mkdir()
        (sdir / server.SESSION_PROJECT_FILE).write_text("Apagado", encoding="utf-8")
        with mock.patch.object(server, "REUNIOES_DIR", reunioes):
            self.assertIsNone(server.session_project(sdir))

    def test_espera_o_processo_do_gravador_sair_antes_de_olhar_os_arquivos(self):
        sdir = self.gravacoes / "call_z"
        sdir.mkdir()
        proc = mock.Mock()
        proc.poll.side_effect = [None, None, 0]
        proc.returncode = 0

        def grava_ao_sair(_):
            if proc.poll.call_count >= 2:
                (sdir / "call_completa.m4a").write_bytes(b"x")

        with mock.patch.object(server, "RECORDER_PROC", proc), \
                mock.patch.object(server.time, "sleep", side_effect=grava_ao_sair), \
                mock.patch.object(server, "start_transcription_thread") as transcrever:
            server.finish_recording("call_z", True, {})
        transcrever.assert_called_once()


if __name__ == "__main__":
    unittest.main()
