"""A versão web (web/src/nucleo.js) precisa gerar o mesmo arquivo que o conversor em Python.

Roda o núcleo JS no Node com os mesmos projetos de teste e compara o conteúdo do 3MF
(menos Metadata/slice_info.config, que leva a assinatura de cada versão). Sem Node, pula.
"""
import json
import os
import shutil
import subprocess
import unittest
import zipfile
from pathlib import Path

from conversor3mf import ace, conversor

from fixtures import _projeto_de_pecas, criar_projeto_bambu
from test_conversao import Base

RAIZ = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")


def _conteudo(z: zipfile.ZipFile, nome: str):
    dados = z.read(nome)
    if nome.endswith(".config") and dados.lstrip()[:1] == b"{":
        return json.loads(dados)
    return dados


@unittest.skipUnless(NODE, "Node não instalado")
class TestParidadeWeb(Base):
    def setUp(self):
        super().setUp()
        self.chaves = self.pasta / "chaves.json"
        self.chaves.write_text(json.dumps(ace.chaves_de_filamento_base()), encoding="utf8")
        self.molde = self.pasta / "molde.3mf"  # o mesmo que Base usou em definir_molde

    def comparar(self, modelo: Path, slots: list[dict] | None = None):
        for s in slots or []:
            ace.alterar_slot(s["slot"], cor=s.get("cor"), tipo=s.get("tipo"))
        py, js = self.pasta / f"py_{modelo.name}", self.pasta / f"js_{modelo.name}"
        conversor.converter(modelo, py)
        r = subprocess.run([NODE, str(RAIZ / "web" / "testes" / "converter_node.mjs"), str(self.molde), str(modelo), str(js)]
                           + ([json.dumps(slots)] if slots else []),
                           capture_output=True, text=True, encoding="utf8",
                           env={**os.environ, "CHAVES_FILAMENTO": str(self.chaves)})
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        with zipfile.ZipFile(py) as zp, zipfile.ZipFile(js) as zj:
            self.assertEqual(sorted(zp.namelist()), sorted(zj.namelist()))
            for nome in zp.namelist():
                if nome == "Metadata/slice_info.config":
                    continue
                with self.subTest(arquivo=nome):
                    self.assertEqual(_conteudo(zp, nome), _conteudo(zj, nome))

    def test_projeto_pintado(self):
        self.comparar(criar_projeto_bambu(self.pasta / "pintado.3mf"))

    def test_duas_placas(self):
        pecas = [(1, (0, 0, 0, 20, 20, 10)), (2, (30, 0, 0, 50, 20, 10)), (3, (0, 0, 0, 20, 20, 10))]
        self.comparar(_projeto_de_pecas(self.pasta / "placas.3mf", pecas, [[0, 1], [2]],
                                        ["#FF0000", "#FFFFFF", "#00AE42"]))

    def test_slots_trocados(self):
        # slot 1 vira azul e o 3 (PETG no molde) vira PLA: passa pela cópia dos perfis de filamento
        self.comparar(criar_projeto_bambu(self.pasta / "trocado.3mf"),
                      [{"slot": 1, "cor": "#0000FF", "tipo": "PLA"}, {"slot": 3, "cor": "#FF0000", "tipo": "PLA"}])


if __name__ == "__main__":
    unittest.main()
