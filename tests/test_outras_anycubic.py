import json
import re
from pathlib import Path
from unittest import mock

from conversor3mf import ace
from conversor3mf.conversor import converter

from fixtures import SLOTS_KOBRA, criar_molde_anycubic
from test_conversao import Base


def perfis_falsos(pasta: Path, impressora: str, largura: float, profundidade: float) -> Path:
    """Pasta de perfis com o JSON da impressora e um STL de mesa do tamanho pedido."""
    (pasta / "machine").mkdir(parents=True)
    (pasta / "machine" / f"{impressora}.json").write_text(json.dumps({"bed_model": "mesa.stl"}), encoding="utf8")
    x, y = largura / 2, profundidade / 2
    (pasta / "mesa.stl").write_text(
        "solid mesa\nfacet normal 0 0 1\nouter loop\n"
        f"vertex {-x} {-y} 0\nvertex {x} {-y} 0\nvertex {x} {y} 0\n"
        "endloop\nendfacet\nendsolid mesa\n", encoding="utf8")
    return pasta


class TestOutrasAnycubic(Base):
    def test_nome_curto(self):
        self.assertEqual(ace.nome_curto("Anycubic Kobra X"), "KobraX")
        self.assertEqual(ace.nome_curto("Anycubic Kobra S1 Max"), "KobraS1Max")
        self.assertEqual(ace.nome_curto("Anycubic Kobra 3 V2"), "Kobra3V2")

    def test_espacamento_pela_mesa_do_slicer(self):
        # o desenho da mesa da Kobra X (264 x 276) dá exatamente o espaçamento medido nela
        perfis = perfis_falsos(self.pasta / "perfis", "Anycubic Teste", 264, 276)
        with mock.patch.object(ace, "pasta_perfis", return_value=perfis):
            self.assertEqual(ace.espacamento_placas("Anycubic Teste"), (314.4, 328.8))
            self.assertIsNone(ace.espacamento_placas("Anycubic Outra"))

    def test_converter_para_kobra_s1(self):
        ace.definir_molde(criar_molde_anycubic(self.pasta / "molde_s1.3mf", "Anycubic Kobra S1", 250))
        perfis = perfis_falsos(self.pasta / "perfis", "Anycubic Kobra S1", 264, 276)
        with mock.patch.object(ace, "pasta_perfis", return_value=perfis):
            r = converter(self.origem)
        destino = Path(r.destino)
        self.assertEqual(destino.name, "modelo_KobraS1.3mf")
        self.assertEqual(json.loads(self.ler(destino, "Metadata/project_settings.config"))["printer_model"],
                         "Anycubic Kobra S1")
        xs = [float(t.split()[9]) for t in re.findall(r'<item[^>]*transform="([^"]+)"', self.ler(destino, "3D/3dmodel.model"))]
        self.assertAlmostEqual(xs[0], 125.0, places=3)  # placa 1: centro da mesa de 250
        self.assertAlmostEqual(xs[1], 125.0 + 314.4, places=3)  # placa 2: grade calculada pela mesa

    def test_oito_slots(self):
        # dois ACEs ligados: 8 slots no molde
        ace.definir_molde(criar_molde_anycubic(self.pasta / "molde8.3mf", slots=SLOTS_KOBRA * 2))
        self.assertEqual(len(ace.carregar().slots), 8)
        r = converter(self.origem)
        self.assertIn('key="filament_maps" value="1 1 1 1 1 1 1 1"', self.ler(r.destino, "Metadata/model_settings.config"))

    def test_molde_com_um_filamento_e_recusado(self):
        with self.assertRaises(ValueError):
            ace.definir_molde(criar_molde_anycubic(self.pasta / "molde1.3mf", "Anycubic Kobra 2 Pro", 220,
                                                   slots=[("#FFFFFF", "PLA")]))
