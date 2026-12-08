import json

from conversor3mf import ace

from test_conversao import Base


def conf_do_slicer(caminho, filamentos, cores, maquina="Anycubic Kobra X 0.4 nozzle"):
    """Imita o AnycubicSlicerNext.conf: JSON seguido da linha de checksum."""
    entrada = {"machine": maquina, "filament": filamentos[0], "filament_colors": ",".join(cores),
               "process": "0.20mm Standard @Anycubic Kobra X 0.4 nozzle"}
    entrada.update({f"filament_{i:02d}": f for i, f in enumerate(filamentos[1:], 1)})
    dados = {"anycubic_presets": [
        {"machine": "Anycubic Kobra X 0.25 nozzle", "filament": "Anycubic PLA @Anycubic Kobra X 0.25 nozzle",
         "filament_colors": "#69A4FF"},
        entrada,
    ]}
    caminho.write_text(json.dumps(dados, indent=4) + "\n# MD5 checksum 0123456789ABCDEF\n", encoding="utf8")
    return caminho


PLA = "Anycubic PLA @Anycubic Kobra X 0.4 nozzle"
PETG = "Anycubic PETG @Anycubic Kobra X 0.4 nozzle"


class TestAceDoSlicer(Base):
    def test_copia_cores_e_tipos(self):
        conf = conf_do_slicer(self.pasta / "s.conf", [PLA, PLA, PETG, PETG],
                              ["#EFF0F1", "#000000", "#E10600", "#3E55ABFF"])
        resultado = ace.ler_do_slicer(conf)
        slots = ace.carregar().slots
        self.assertEqual([s.cor for s in slots], ["#EFF0F1", "#000000", "#E10600", "#3E55AB"])
        self.assertEqual([s.tipo for s in slots], ["PLA", "PLA", "PETG", "PETG"])
        self.assertEqual(len(resultado["mudancas"]), 2)  # slots 2 e 4 mudaram de cor
        self.assertIn("slot 4", resultado["mudancas"][1])

    def test_troca_de_tipo_leva_o_perfil(self):
        conf = conf_do_slicer(self.pasta / "s.conf", [PETG, PLA, PETG, PLA],
                              ["#EFF0F1", "#212721", "#E10600", "#009639"])
        ace.ler_do_slicer(conf)
        slots = ace.carregar().slots
        self.assertEqual((slots[0].tipo, slots[0].perfil), ("PETG", PETG))
        self.assertEqual((slots[3].tipo, slots[3].perfil), ("PLA", PLA))

    def test_material_fora_do_molde_nao_grava_nada(self):
        antes = [s.cor for s in ace.carregar().slots]
        conf = conf_do_slicer(self.pasta / "s.conf", [PLA, PLA, PETG, "Anycubic TPU for ACE @Anycubic Kobra X 0.4 nozzle"],
                              ["#FFFFFF", "#000000", "#E10600", "#3E55AB"])
        with self.assertRaisesRegex(ValueError, "slot 4: TPU"):
            ace.ler_do_slicer(conf)
        self.assertEqual([s.cor for s in ace.carregar().slots], antes)

    def test_quantidade_diferente_de_slots(self):
        conf = conf_do_slicer(self.pasta / "s.conf", [PLA, PETG], ["#FFFFFF", "#E10600"])
        with self.assertRaisesRegex(ValueError, "2 filamentos"):
            ace.ler_do_slicer(conf)

    def test_impressora_sem_entrada(self):
        conf = conf_do_slicer(self.pasta / "s.conf", [PLA], ["#FFFFFF"], maquina="Anycubic Kobra 3 0.4 nozzle")
        with self.assertRaisesRegex(ValueError, "ainda não guardou"):
            ace.ler_do_slicer(conf)

    def test_alterar_slot_atualiza_perfil(self):
        ace.alterar_slot(2, tipo="PETG")
        self.assertEqual(ace.carregar().slots[1].perfil, PETG)
