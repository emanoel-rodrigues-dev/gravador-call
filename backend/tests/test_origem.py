import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server  # noqa: E402


class OrigemTest(unittest.TestCase):
    def test_pedido_sem_origem_passa(self):
        self.assertTrue(server.origin_allowed(None))
        self.assertTrue(server.origin_allowed(""))

    def test_origem_do_proprio_app_passa(self):
        self.assertTrue(server.origin_allowed("http://127.0.0.1:4175"))
        self.assertTrue(server.origin_allowed("http://localhost:4175"))

    def test_site_de_fora_e_porta_diferente_sao_bloqueados(self):
        self.assertFalse(server.origin_allowed("https://exemplo.test"))
        self.assertFalse(server.origin_allowed("http://localhost:3000"))
        self.assertFalse(server.origin_allowed("null"))

    def test_so_hosts_locais_sao_aceitos(self):
        self.assertEqual(set(server.ALLOWED_HOSTS), {"127.0.0.1", "localhost"})


if __name__ == "__main__":
    unittest.main()
