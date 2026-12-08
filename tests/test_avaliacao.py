import json
import zipfile

from conversor3mf import avaliacao

from fixtures import _projeto_de_pecas
from test_conversao import Base


def tipos(relatorio):
    return sorted(r["tipo"] for r in relatorio["regioes"])


def ponto(relatorio, assunto):
    return [p for p in relatorio["pontos"] if p["assunto"] == assunto]


class TestAvaliacao(Base):
    def avaliar(self, pecas, ajustes=None, nome="m.3mf"):
        """pecas: caixas (x0, y0, z0, x1, y1, z1) do mesmo objeto, todas no filamento 1."""
        caminho = _projeto_de_pecas(self.pasta / nome, [(1, c) for c in pecas], [list(range(len(pecas)))],
                                    ["#FFFFFF"])
        if ajustes:
            with zipfile.ZipFile(caminho) as z:
                arquivos = {n: z.read(n) for n in z.namelist()}
            config = json.loads(arquivos["Metadata/project_settings.config"])
            config.update(ajustes)
            arquivos["Metadata/project_settings.config"] = json.dumps(config).encode()
            with zipfile.ZipFile(caminho, "w") as z:
                for n, dados in arquivos.items():
                    z.writestr(n, dados)
        png, relatorio = avaliacao.avaliar(caminho, fatiar_no_slicer=False)
        self.assertTrue(png.startswith(b"\x89PNG"))
        return relatorio

    def test_cubo_imprime_bem(self):
        r = self.avaliar([(0, 0, 0, 20, 20, 20)])
        self.assertEqual(r["veredito"], "deve imprimir bem")
        self.assertEqual(r["comeca_no_ar"], [])
        self.assertAlmostEqual(r["pecas"][0]["contato_com_a_mesa_mm2"], 400, delta=1)
        self.assertEqual(r["pecas"][0]["bordas_abertas"], 0)

    def test_ponte_curta(self):
        # dois pilares e uma tampa: vão de 20 mm, apoiado dos dois lados
        r = self.avaliar([(0, 0, 0, 5, 10, 20), (25, 0, 0, 30, 10, 20), (0, 0, 20, 30, 10, 23)])
        self.assertEqual(ponto(r, "suporte")[0]["nivel"], "ok")
        self.assertIn("ponte", ponto(r, "pontes")[0]["detalhe"])
        self.assertNotIn("problema", [p["nivel"] for p in r["pontos"]])

    def test_ponte_longa(self):
        r = self.avaliar([(0, 0, 0, 5, 10, 20), (45, 0, 0, 50, 10, 20), (0, 0, 20, 50, 10, 23)])
        self.assertIn("teto_longo", tipos(r))
        self.assertEqual(ponto(r, "pontes")[0]["nivel"], "problema")

    def test_marquise_precisa_de_suporte(self):
        # pilar com uma prateleira que avança 15 mm para um lado só
        r = self.avaliar([(0, 0, 0, 10, 10, 20), (0, 0, 20, 25, 10, 22)])
        self.assertIn("suporte", tipos(r))
        self.assertIn(ponto(r, "suporte")[0]["nivel"], ("problema", "atencao"))

    def test_marquise_com_suporte_ligado(self):
        r = self.avaliar([(0, 0, 0, 10, 10, 20), (0, 0, 20, 25, 10, 22)],
                         {"enable_support": "1", "support_type": "tree(auto)"})
        self.assertEqual(ponto(r, "suporte")[0]["nivel"], "ok")

    def test_parte_solta_no_ar(self):
        r = self.avaliar([(0, 0, 0, 10, 10, 10), (30, 0, 8, 40, 10, 12)])
        self.assertEqual(len(r["comeca_no_ar"]), 1)
        self.assertAlmostEqual(r["comeca_no_ar"][0]["posicao_mm"][2], 8, delta=0.1)
        self.assertEqual(r["veredito"], "provavelmente falha ou sai com defeito sem ajustes")

    def test_relevo_na_parede_nao_esta_no_ar(self):
        # bloco de 1 mm grudado na parede de uma torre, a 10 mm de altura
        r = self.avaliar([(0, 0, 0, 20, 20, 20), (20, 5, 10, 21, 15, 12)])
        self.assertEqual(r["comeca_no_ar"], [])
        self.assertNotIn("suporte", tipos(r))

    def test_regras_de_configuracao(self):
        r = self.avaliar([(0, 0, 0, 20, 20, 20)], {"wall_loops": "1", "top_shell_layers": "2",
                                                   "sparse_infill_density": "5%"})
        self.assertEqual(ponto(r, "paredes")[0]["nivel"], "problema")
        self.assertEqual(ponto(r, "topo")[0]["nivel"], "atencao")
        self.assertEqual(ponto(r, "preenchimento")[0]["nivel"], "atencao")

    def test_secao_com_partes_sobrepostas(self):
        # duas caixas que se sobrepõem: a seção soma as duas, sem buraco no meio
        pecas, cfg, _ = avaliacao.carregar(_projeto_de_pecas(
            self.pasta / "s.3mf", [(1, (0, 0, 0, 20, 10, 10)), (1, (10, 0, 0, 30, 10, 10))], [[0, 1]], ["#FFFFFF"]))
        cortes = avaliacao.Cortes(pecas[0].v[pecas[0].t], 0.2)
        secao = cortes.secao(5.0)
        self.assertAlmostEqual(secao.sum() * cortes.passo ** 2, 300, delta=15)
