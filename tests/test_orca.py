import json
import re
import zipfile
from pathlib import Path

from conversor3mf import ace, avaliacao, config, purga
from conversor3mf.conversor import converter

from fixtures import ASSINATURA_BAMBU, ASSINATURA_ORCA, SLOTS_KOBRA, criar_molde_anycubic
from test_conversao import Base


class TestOrca(Base):
    def molde_orca(self, nome="molde_orca.3mf"):
        return criar_molde_anycubic(self.pasta / nome, "Creality K2 Plus", 350, assinatura=ASSINATURA_ORCA)

    def test_qual_slicer_salvou(self):
        self.assertEqual(config.slicer_do_texto('<header_item key="X-ACNext-Client-Type" value="slicer"/>'), "anycubic")
        self.assertEqual(config.slicer_do_texto('<header_item key="OrcaSlicer-Version" value="2.5.3"/>'), "orca")
        self.assertEqual(config.slicer_do_texto('<header_item key="X-BBL-Client-Type" value="slicer"/>'), "bambu")

    def test_converter_com_molde_do_orca(self):
        a = ace.definir_molde(self.molde_orca())
        self.assertEqual(a.slicer, "orca")
        self.assertEqual(a.resumo()["slicer"], "OrcaSlicer")
        r = converter(self.origem)
        destino = Path(r.destino)
        self.assertEqual(destino.name, "modelo_CrealityK2Plus.3mf")
        cfg = json.loads(self.ler(destino, "Metadata/project_settings.config"))
        self.assertEqual(cfg["printer_model"], "Creality K2 Plus")
        self.assertFalse([k for k in cfg if k.startswith("_")])  # marcas internas do molde não vão para o arquivo
        info = self.ler(destino, "Metadata/slice_info.config")
        self.assertIn('key="OrcaSlicer-Version" value="2.5.3"', info)
        self.assertIn("X-Conversor3mf", info)
        self.assertNotIn("X-ACNext", info)
        self.assertEqual(config.slicer_do_arquivo(destino), "orca")
        # o Orca lê a pintura conforme a versão do aplicativo: fica a do arquivo original
        principal = self.ler(destino, "3D/3dmodel.model")
        original = zipfile.ZipFile(self.origem).read("3D/3dmodel.model").decode()
        app = lambda t: re.search(r'name="Application">([^<]*)<', t).group(1)  # noqa: E731
        self.assertEqual(app(principal), app(original))
        xs = [float(t.split()[9]) for t in re.findall(r'<item[^>]*transform="([^"]+)"', principal)]
        self.assertAlmostEqual(xs[0], 175.0, places=3)  # centro da mesa de 350
        self.assertAlmostEqual(xs[1] - xs[0], 1.2 * 350, places=3)  # grade do Orca: 1,2 × a mesa

    def test_molde_do_bambu_studio_e_recusado(self):
        caminho = criar_molde_anycubic(self.pasta / "bambu.3mf", "Bambu Lab A1", 256, assinatura=ASSINATURA_BAMBU)
        with self.assertRaises(ValueError) as erro:
            ace.definir_molde(caminho)
        self.assertIn("AMS", str(erro.exception))

    def test_ler_do_orca(self):
        ace.definir_molde(self.molde_orca())
        conf = self.pasta / "OrcaSlicer.conf"
        presets = {"machine": "Creality K2 Plus 0.4 nozzle",
                   "filaments": [f"Anycubic {t} @Creality K2 Plus 0.4 nozzle" for _, t in SLOTS_KOBRA],
                   "filament_colors": "#FFFFFF,#000000,#FFD700,#009639"}
        conf.write_text(json.dumps({"app": {}, "presets": presets}) + "\n# MD5 checksum 0\n", encoding="utf8")
        r = ace.ler_do_slicer(conf)
        self.assertEqual([s["cor"] for s in r["slots"]], ["#FFFFFF", "#000000", "#FFD700", "#009639"])
        presets["machine"] = "Outra impressora"
        conf.write_text(json.dumps({"presets": presets}), encoding="utf8")
        with self.assertRaises(ValueError):
            ace.ler_do_slicer(conf)

    def test_purga_aprende_com_projeto_do_orca(self):
        caminho = criar_molde_anycubic(self.pasta / "salvo.3mf", "Creality K2 Plus", 350, assinatura=ASSINATURA_ORCA)
        with zipfile.ZipFile(caminho) as z:
            arquivos = {n: z.read(n) for n in z.namelist()}
        cfg = json.loads(arquivos["Metadata/project_settings.config"])
        cfg["flush_volumes_matrix"] = [str(0 if i % 5 == 0 else 100 + i) for i in range(16)]
        arquivos["Metadata/project_settings.config"] = json.dumps(cfg).encode()
        with zipfile.ZipFile(caminho, "w") as z:
            for n, d in arquivos.items():
                z.writestr(n, d)
        self.assertEqual(purga.aprender([caminho]), 12)

    def test_limitar_valores_recusados(self):
        caminho = criar_molde_anycubic(self.pasta / "faixa.3mf")
        with zipfile.ZipFile(caminho) as z:
            arquivos = {n: z.read(n) for n in z.namelist()}
        cfg = json.loads(arquivos["Metadata/project_settings.config"])
        cfg["raft_first_layer_expansion"] = "-1"
        arquivos["Metadata/project_settings.config"] = json.dumps(cfg).encode()
        with zipfile.ZipFile(caminho, "w") as z:
            for n, d in arquivos.items():
                z.writestr(n, d)
        saida = avaliacao._limitar_valores(caminho, [("raft_first_layer_expansion", "-1", "0", "3.4e+38")],
                                           self.pasta / "ajustado.3mf")
        cfg = json.loads(zipfile.ZipFile(saida).read("Metadata/project_settings.config"))
        self.assertEqual(cfg["raft_first_layer_expansion"], "0")

    def test_gcode_de_impressora_bambu(self):
        g = self.pasta / "bambu.gcode"
        g.write_text("; HEADER_BLOCK_START\n; model printing time: 1h 36m 32s; total estimated time: 1h 42m 49s\n"
                     "; total layer number: 160\n; HEADER_BLOCK_END\n;TYPE:Outer wall\nG1 X1 E1\nT1\n"
                     "; filament used [g] = 40.00, 3.23\n", encoding="utf8")
        d = avaliacao.ler_gcode(g)
        self.assertEqual(d["tempo"], "1h 42m 49s")
        self.assertAlmostEqual(d["gramas"], 43.23)
        self.assertEqual(d["camadas"], 160)
