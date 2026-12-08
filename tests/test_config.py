import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from conversor3mf import config


@unittest.skipUnless(sys.platform == "win32", "desvio de pastas só existe no Windows")
class TestPastaDesviada(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.ambiente = {k: os.environ.get(k) for k in ("APPDATA", "LOCALAPPDATA", "CONVERSOR3MF_DADOS")}
        os.environ.pop("CONVERSOR3MF_DADOS", None)
        os.environ["APPDATA"] = str(self.base / "Roaming")
        os.environ["LOCALAPPDATA"] = str(self.base / "Local")
        self.real = self.base / "Roaming" / "conversor3mf"
        self.desviada = self.base / "Local" / "Packages" / "App_123" / "LocalCache" / "Roaming" / "conversor3mf"

    def tearDown(self):
        for k, v in self.ambiente.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def criar(self, pasta, quando):
        pasta.mkdir(parents=True)
        (pasta / "meu_ace.json").write_text("{}")
        os.utime(pasta / "meu_ace.json", (quando, quando))

    def test_sem_dados_usa_a_normal(self):
        self.assertEqual(config.pasta_dados(), self.real)

    def test_so_a_desviada_existe(self):
        self.criar(self.desviada, time.time())
        self.assertEqual(config.pasta_dados(), self.desviada)

    def test_vale_a_mais_nova(self):
        self.criar(self.real, time.time() - 100)
        self.criar(self.desviada, time.time())
        self.assertEqual(config.pasta_dados(), self.desviada)
        os.utime(self.real / "meu_ace.json")
        os.utime(self.desviada / "meu_ace.json", (1, 1))
        self.assertEqual(config.pasta_dados(), self.real)
