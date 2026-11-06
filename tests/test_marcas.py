import numpy as np

from conversor3mf import ilhas, marcas

from fixtures import _projeto_de_pecas
from test_conversao import Base

CORES = ["#FFFFFF", "#212721"]


class TestMarcas(Base):
    def projeto(self):
        # um cubo de 20 mm branco; a frente (vista "frente") é a face y = -10
        return _projeto_de_pecas(self.pasta / "cubo.3mf", [(1, (-10, -10, 0, 10, 10, 20))], [[0]], CORES)

    def area_pintada(self, arquivo, slot):
        objetos, _ = ilhas.carregar_objetos(arquivo)
        total = 0.0
        for m in objetos[0].malhas:
            for i, texto in enumerate(m.pinturas):
                if texto:
                    for p, s in marcas.folhas(m.v[m.t[i]], texto, m.base):
                        if s == slot:
                            total += np.linalg.norm(np.cross(p[1] - p[0], p[2] - p[0])) / 2
        return total

    def test_circulo_na_frente(self):
        saida = marcas.pintar_marcas(self.projeto(), [{"tipo": "circulo", "centro": [0, 10], "diametro_mm": 8}],
                                     slot=2, vista="frente")
        area = self.area_pintada(saida["arquivo_com_marcas"], 2)
        self.assertAlmostEqual(area, np.pi * 16, delta=np.pi * 16 * 0.05)

    def test_so_a_superficie_da_frente(self):
        # o carimbo atravessa o cubo, mas a face de trás não pode ser pintada
        saida = marcas.pintar_marcas(self.projeto(), [{"tipo": "retangulo", "centro": [0, 10], "tamanho_mm": [4, 4]}],
                                     slot=2, vista="frente")
        objetos, _ = ilhas.carregar_objetos(saida["arquivo_com_marcas"])
        m = objetos[0].malhas[0]
        for i, texto in enumerate(m.pinturas):
            if texto:
                self.assertTrue(np.allclose(m.v[m.t[i]][:, 1], -10), "pintou fora da face da frente")
        self.assertAlmostEqual(self.area_pintada(saida["arquivo_com_marcas"], 2), 16, delta=0.8)

    def test_imagem(self):
        # quadrado preto de 10x10 px numa imagem branca 20x10: só a parte escura é pintada
        from PIL import Image
        img = Image.new("L", (20, 10), 255)
        img.paste(0, (0, 0, 10, 10))
        caminho = self.pasta / "logo.png"
        img.save(caminho)
        saida = marcas.pintar_marcas(self.projeto(), [{"tipo": "imagem", "arquivo": str(caminho), "centro": [0, 10],
                                                      "largura_mm": 4}], slot=2)
        self.assertAlmostEqual(self.area_pintada(saida["arquivo_com_marcas"], 2), 16, delta=0.8)

    def test_texto(self):
        saida = marcas.pintar_marcas(self.projeto(), [{"tipo": "texto", "texto": "セキ", "centro": [0, 10],
                                                      "altura_mm": 6}], slot=2)
        self.assertGreater(self.area_pintada(saida["arquivo_com_marcas"], 2), 5)
        png = marcas.previa_marcas(saida["arquivo_com_marcas"], "frente")
        self.assertTrue(png.startswith(b"\x89PNG"))
