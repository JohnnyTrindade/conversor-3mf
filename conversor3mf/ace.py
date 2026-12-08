"""Molde de configuração da impressora e slots do ACE.

O molde é tirado de um projeto salvo pelo próprio Anycubic Slicer Next depois de
sincronizar o ACE: ele já traz impressora, perfis de filamento e a ordem real
dos carretéis. O arquivo `dados/meu_ace.json` guarda os slots e pode ser
editado à mão (por exemplo, para trocar a cor de um slot sem salvar outro molde),
ou atualizado com `ler_do_slicer`, que copia a barra lateral do slicer.
"""

from __future__ import annotations

import json
import re
import struct
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from . import cores, purga
from . import config as _config
from .chaves_filamento import CHAVES_DE_FILAMENTO
from .config import ANYCUBIC, BAMBU, NOMES_SLICER, ORCA, conf_slicer, pasta_dados, pasta_perfis, slicer_do_texto

__all__ = ["Slot", "Ace", "definir_molde", "carregar", "alterar_slot", "aplicar_slots", "ler_do_slicer"]

ARQUIVO_ACE = "meu_ace.json"
ARQUIVO_MOLDE = "molde_project_settings.json"

# Espaçamento entre placas medido em projetos salvos pelo Anycubic Slicer Next
ESPACAMENTO_PLACAS = {"Anycubic Kobra X": (314.4, 328.8)}


def nome_curto(impressora: str) -> str:
    """'Anycubic Kobra S1 Max' -> 'KobraS1Max', usado no nome do arquivo convertido."""
    nome = re.sub(r"^Anycubic\s+", "", impressora or "")
    return re.sub(r"[^0-9A-Za-z]", "", nome) or "Anycubic"


def _tamanho_stl(caminho: Path) -> tuple[float, float] | None:
    dados = caminho.read_bytes()
    if dados[:5] == b"solid" and b"facet" in dados[:400]:
        pontos = [tuple(map(float, v)) for v in re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", dados)]
    else:
        n = struct.unpack("<I", dados[80:84])[0]
        pontos = [struct.unpack("<3f", dados[84 + i * 50 + 12 + 12 * k: 84 + i * 50 + 24 + 12 * k])
                  for i in range(n) for k in range(3)]
    if not pontos:
        return None
    xs, ys = [p[0] for p in pontos], [p[1] for p in pontos]
    return max(xs) - min(xs), max(ys) - min(ys)


def espacamento_placas(impressora: str) -> tuple[float, float] | None:
    """Distância de uma placa à seguinte no Anycubic Slicer Next.

    Medida na Kobra X; nas outras Anycubic é calculada pelo desenho da mesa que o slicer usa:
    1,2 × (tamanho do desenho − 2 mm), a mesma conta que dá os 314,4 × 328,8 da Kobra X.
    """
    if impressora in ESPACAMENTO_PLACAS:
        return ESPACAMENTO_PLACAS[impressora]
    perfis = pasta_perfis()
    caminho = perfis / "machine" / f"{impressora}.json" if perfis and impressora else None
    if caminho is None or not caminho.exists():
        return None
    try:
        modelo = json.loads(caminho.read_text(encoding="utf8")).get("bed_model")
        tamanho = _tamanho_stl(perfis / modelo) if modelo and (perfis / modelo).exists() else None
    except (OSError, ValueError, struct.error):
        return None
    if not tamanho:
        return None
    return round(1.2 * (tamanho[0] - 2), 1), round(1.2 * (tamanho[1] - 2), 1)


@dataclass
class Slot:
    slot: int
    cor: str
    tipo: str
    nome: str
    perfil: str


@dataclass
class Ace:
    slots: list[Slot]
    molde: dict
    origem: str

    @property
    def impressora(self) -> str:
        return self.molde.get("printer_model", "?")

    @property
    def slicer(self) -> str:
        """Slicer que salvou o molde; moldes antigos (sem a marca) são do Anycubic Slicer Next."""
        return self.molde.get("_slicer", ANYCUBIC)

    def resumo(self) -> dict:
        return {
            "impressora": self.impressora,
            "slicer": NOMES_SLICER.get(self.slicer, self.slicer),
            "molde_tirado_de": self.origem,
            "slots": [asdict(s) for s in self.slots],
        }


_FORA_DO_FILAMENTO = {"name", "inherits", "from", "type", "setting_id", "instantiation", "version",
                      "compatible_printers", "compatible_printers_condition", "is_custom_defined",
                      "filament_id"}


def chaves_de_filamento_base() -> list[str]:
    """As chaves de filamento que não dependem do slicer instalado (também usadas pela versão web)."""
    chaves = {"filament_colour", "filament_colour_info", "filament_settings_id", "default_filament_colour"}
    return sorted((chaves | CHAVES_DE_FILAMENTO) - _FORA_DO_FILAMENTO)


def _chaves_de_filamento() -> set[str]:
    """Todas as chaves que aparecem em perfis de filamento do slicer."""
    chaves = set(chaves_de_filamento_base())
    perfis = pasta_perfis()
    for arquivo in (perfis / "filament").glob("*.json") if perfis else []:
        try:
            chaves |= set(json.loads(arquivo.read_text(encoding="utf8")))
        except (OSError, ValueError):
            continue
    return chaves - _FORA_DO_FILAMENTO


def perfil_de_processo(nome: str) -> dict | None:
    perfis = pasta_perfis()
    caminho = perfis / "process" / f"{nome}.json" if perfis else None
    if caminho is None or not caminho.exists():
        return None
    perfil = json.loads(caminho.read_text(encoding="utf8"))
    if perfil.get("inherits"):
        base = perfil_de_processo(perfil["inherits"]) or {}
        perfil = {**base, **perfil}
    return perfil


CHAVES_META = {"type", "from", "setting_id", "is_custom_defined", "instantiation", "version",
               "inherits", "name", "compatible_printers", "compatible_printers_condition"}


def definir_molde(projeto_3mf: str | Path) -> Ace:
    """Lê um projeto salvo pelo Anycubic Slicer Next ou pelo OrcaSlicer e grava molde + slots em dados/."""
    projeto_3mf = Path(projeto_3mf)
    with zipfile.ZipFile(projeto_3mf) as arquivo:
        config = json.loads(arquivo.read("Metadata/project_settings.config"))
        principal = arquivo.read("3D/3dmodel.model").decode("utf8")
        assinatura = (arquivo.read("Metadata/slice_info.config").decode("utf8", "replace")
                      if "Metadata/slice_info.config" in arquivo.namelist() else "")
        embutidos = [n for n in arquivo.namelist()
                     if re.match(r"Metadata/(machine|filament|process)_settings_\d+\.config$", n)]
    anycubic = str(config.get("printer_model", "")).startswith("Anycubic")
    slicer = slicer_do_texto(assinatura) if assinatura else ANYCUBIC
    if slicer == BAMBU and anycubic:
        slicer = ANYCUBIC
    if slicer == BAMBU:
        raise ValueError(
            "esse projeto foi salvo pelo Bambu Studio. Para impressoras Bambu o próprio Bambu Studio liga as "
            "cores aos slots do AMS ao imprimir. Salve o molde no Anycubic Slicer Next ou no OrcaSlicer.")
    if slicer == ANYCUBIC and not str(config.get("printer_model", "")).startswith("Anycubic"):
        raise ValueError(f"o projeto é de {config.get('printer_model')}, preciso de um salvo para a impressora Anycubic")
    config["_slicer"] = slicer
    config["_slice_info"] = re.findall(r'<header_item key="([^"]+)" value="([^"]*)"', assinatura)
    diferencas = config.get("different_settings_to_system") or []
    if diferencas and diferencas[-1]:
        raise ValueError(
            "o perfil de impressora desse projeto foi modificado "
            f"({diferencas[-1][:120]}). Salve um projeto usando o perfil de sistema da impressora."
        )
    if any("machine_settings" in n for n in embutidos):
        # projetos com perfil de impressora embutido podem carregar G-code de outra máquina
        raise ValueError("o projeto traz um perfil de impressora personalizado embutido; use outro projeto")

    # processo volta ao perfil de fábrica; as escolhas do modelo entram na conversão
    perfil = perfil_de_processo(config.get("print_settings_id", "")) if slicer == ANYCUBIC else None
    if perfil:
        for chave, valor in perfil.items():
            if chave not in CHAVES_META and chave in config:
                config[chave] = valor
        if diferencas:
            diferencas[0] = ""
    app = re.search(r'<metadata name="Application">([^<]*)<', principal)
    config["_aplicativo"] = app.group(1) if app else f"BambuStudio-{config.get('version', '2.0.0.3')}"

    n = len(config.get("filament_colour") or [])
    if n < 2:
        raise ValueError("o projeto tem um filamento só. Sincronize o ACE no slicer (um filamento por slot) "
                         "e salve o projeto de novo")
    slots = [
        Slot(
            slot=i + 1,
            cor=cores.normalizar(config["filament_colour"][i]),
            tipo=config["filament_type"][i],
            nome=cores.nome_da_cor(config["filament_colour"][i]),
            perfil=config["filament_settings_id"][i],
        )
        for i in range(n)
    ]
    pasta_dados().mkdir(parents=True, exist_ok=True)
    (pasta_dados() / ARQUIVO_MOLDE).write_text(json.dumps(config, indent=1, ensure_ascii=False), encoding="utf8")
    ace = Ace(slots=slots, molde=config, origem=str(projeto_3mf))
    salvar_slots(ace)
    purga.aprender([projeto_3mf])  # guarda a purga que o slicer calculou para essas cores
    return ace


def salvar_slots(ace: Ace) -> None:
    dados = {
        "_leia_me": "Slots do ACE na ordem da impressora. Pode editar cor e nome; "
        "para mudar o tipo use um tipo que já exista em algum slot do molde.",
        "molde_tirado_de": ace.origem,
        "slots": [asdict(s) for s in ace.slots],
    }
    pasta_dados().mkdir(parents=True, exist_ok=True)
    (pasta_dados() / ARQUIVO_ACE).write_text(json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf8")


def carregar() -> Ace:
    caminho_molde = pasta_dados() / ARQUIVO_MOLDE
    caminho_ace = pasta_dados() / ARQUIVO_ACE
    if not caminho_molde.exists() or not caminho_ace.exists():
        raise FileNotFoundError(
            "ainda não há molde do ACE. Salve um projeto no Anycubic Slicer Next (com o ACE sincronizado) "
            "ou no OrcaSlicer (um filamento por slot, na ordem da impressora) e rode: "
            "python -m conversor3mf ace definir <projeto.3mf>"
        )
    molde = json.loads(caminho_molde.read_text(encoding="utf8"))
    dados = json.loads(caminho_ace.read_text(encoding="utf8"))
    slots = [Slot(**{**s, "cor": cores.normalizar(s["cor"])}) for s in dados["slots"]]
    tipos_no_molde = set(molde.get("filament_type") or [])
    for s in slots:
        if s.tipo not in tipos_no_molde:
            raise ValueError(
                f"slot {s.slot} está como {s.tipo}, mas o molde só tem {sorted(tipos_no_molde)}. "
                "Salve um projeto no slicer com esse filamento e defina o molde de novo."
            )
    return Ace(slots=slots, molde=molde, origem=dados.get("molde_tirado_de", "?"))


def alterar_slot(numero: int, cor: str | None = None, tipo: str | None = None, nome: str | None = None) -> Ace:
    """Atualiza um slot depois de trocar o carretel; o tipo precisa existir no molde."""
    ace = carregar()
    slot = next((s for s in ace.slots if s.slot == numero), None)
    if slot is None:
        raise ValueError(f"slot {numero} não existe")
    if tipo:
        tipos = sorted(set(ace.molde.get("filament_type") or []))
        if tipo not in tipos:
            raise ValueError(
                f"o molde só tem {tipos}. Para usar {tipo}, salve um projeto no slicer com esse "
                "filamento em algum slot e defina o molde de novo."
            )
        slot.tipo = tipo
        slot.perfil = _perfil_do_molde(ace.molde, tipo) or slot.perfil
    if cor:
        slot.cor = cores.normalizar(cor)
        slot.nome = cores.nome_da_cor(slot.cor)
    if nome:
        slot.nome = nome
    salvar_slots(ace)
    return ace


def _perfil_do_molde(molde: dict, tipo: str) -> str | None:
    """Perfil de filamento que o molde usa para esse tipo (o primeiro slot com ele)."""
    tipos = list(molde.get("filament_type") or [])
    perfis = list(molde.get("filament_settings_id") or [])
    return perfis[tipos.index(tipo)] if tipo in tipos and tipos.index(tipo) < len(perfis) else None


_TIPO_NO_NOME = re.compile(r"\b(PETG|PLA|ABS|ASA|TPU|PA|PC|PET|HIPS|PVA)\b", re.IGNORECASE)


def _tipo_do_perfil(perfil: str, molde: dict) -> str | None:
    """Tipo de material de um perfil de filamento: pelo molde, pelo perfil de sistema ou pelo nome."""
    tipos = list(molde.get("filament_type") or [])
    for i, nome in enumerate(molde.get("filament_settings_id") or []):
        if nome == perfil and i < len(tipos):
            return tipos[i]
    perfis = pasta_perfis()
    nome = perfil
    while perfis is not None and nome:
        caminho = perfis / "filament" / f"{nome}.json"
        if not caminho.exists():
            break
        dados = json.loads(caminho.read_text(encoding="utf8"))
        tipo = dados.get("filament_type")
        if tipo:
            return tipo[0] if isinstance(tipo, list) else tipo
        nome = dados.get("inherits")
    achado = _TIPO_NO_NOME.search(perfil)
    return achado.group(1).upper() if achado else None


def _ler_conf(caminho: Path) -> dict:
    """O .conf é JSON seguido de uma linha '# MD5 checksum ...'."""
    texto = caminho.read_text(encoding="utf8")
    return json.loads(texto[: texto.rfind("}") + 1])


def ler_do_slicer(conf: str | Path | None = None, gravar: bool = True) -> dict:
    """Copia os filamentos que o slicer (Anycubic Slicer Next ou OrcaSlicer) mostra na barra lateral para os slots.

    Depois de sincronizar o ACE, o slicer deixa na barra lateral um filamento por slot, na ordem
    da impressora, e guarda essa lista no AnycubicSlicerNext.conf ao fechar. Só cor e tipo mudam;
    o molde (impressora e perfis) continua o mesmo.
    """
    ace = carregar()
    nome_slicer = NOMES_SLICER.get(ace.slicer, ace.slicer)
    caminho = Path(conf) if conf else conf_slicer(ace.slicer)
    if not caminho.exists():
        raise FileNotFoundError(f"não achei a configuração do {nome_slicer} em {caminho}")
    dados = _ler_conf(caminho)
    impressora = ace.molde.get("printer_settings_id", "")
    if ace.slicer == ORCA:
        # o OrcaSlicer guarda só a impressora atual: presets.machine, presets.filaments e
        # presets.filament_colors (texto separado por vírgulas)
        presets = dados.get("presets") or {}
        if presets.get("machine") != impressora:
            raise ValueError(f"o OrcaSlicer está com a impressora {presets.get('machine')!r} e o molde é de "
                             f"{impressora!r}. Escolha essa impressora no OrcaSlicer e feche o programa.")
        perfis = list(presets.get("filaments") or [])
        cores_conf = [c for c in str(presets.get("filament_colors", "")).split(",") if c]
    else:
        entrada = next((e for e in dados.get("anycubic_presets") or [] if e.get("machine") == impressora), None)
        if entrada is None:
            raise ValueError(f"o slicer ainda não guardou filamentos para {impressora!r}. Abra o slicer, "
                             "escolha essa impressora, sincronize o ACE e feche o programa.")
        perfis = [entrada.get("filament", "")] + [entrada[k] for k in sorted(entrada) if re.fullmatch(r"filament_\d+", k)]
        cores_conf = [c for c in str(entrada.get("filament_colors", "")).split(",") if c]
    if len(perfis) != len(ace.slots) or len(cores_conf) != len(ace.slots):
        raise ValueError(
            f"o slicer está com {len(perfis)} filamentos na barra lateral e o ACE tem {len(ace.slots)} slots. "
            "Sincronize o ACE no slicer (um filamento por slot) e feche o programa antes de ler de novo."
        )

    tipos_molde = sorted(set(ace.molde.get("filament_type") or []))
    mudancas, faltando = [], []
    for slot, perfil, cor in zip(ace.slots, perfis, cores_conf):
        tipo = _tipo_do_perfil(perfil, ace.molde)
        if tipo not in tipos_molde:
            faltando.append(f"slot {slot.slot}: {tipo or perfil}")
            continue
        cor = cores.normalizar(cor)
        antes = f"{slot.nome} {slot.tipo} ({slot.cor})"
        if cor != slot.cor:
            slot.cor, slot.nome = cor, cores.nome_da_cor(cor)
        slot.tipo = tipo
        slot.perfil = perfil if perfil in (ace.molde.get("filament_settings_id") or []) else (
            _perfil_do_molde(ace.molde, tipo) or slot.perfil)
        depois = f"{slot.nome} {slot.tipo} ({slot.cor})"
        if depois != antes:
            mudancas.append(f"slot {slot.slot}: {antes} -> {depois}")
    if faltando:
        raise ValueError(
            f"o molde só tem {tipos_molde}, e o slicer mostra {', '.join(faltando)}. Salve um projeto no "
            "slicer com o ACE sincronizado e use 'definir' com ele para trazer esse material."
        )
    if gravar:
        salvar_slots(ace)
    return {
        **ace.resumo(),
        "lido_de": str(caminho),
        "slicer_salvou_em": datetime.fromtimestamp(caminho.stat().st_mtime).strftime("%d/%m/%Y %H:%M"),
        "mudancas": mudancas or ["nenhuma: os slots já estavam iguais ao slicer"],
        "aviso": "O slicer não grava essa lista na hora da sincronização (costuma gravar ao fechar). Se você "
                 "sincronizou o ACE depois desse horário, feche o slicer e leia de novo.",
    }


def aplicar_slots(config: dict, ace: Ace) -> None:
    """Ajusta as listas por filamento do config para refletir os slots (cor e tipo)."""
    chaves = _chaves_de_filamento()
    n = len(ace.slots)
    tipos_molde = list(config.get("filament_type") or [])
    original = {k: list(v) for k, v in config.items() if k in chaves and isinstance(v, list) and len(v) == n}
    for i, slot in enumerate(ace.slots):
        if i < len(tipos_molde) and tipos_molde[i] != slot.tipo:
            fonte = tipos_molde.index(slot.tipo)
            for chave, valores in original.items():
                config[chave][i] = valores[fonte]
        config["filament_colour"][i] = slot.cor
        if "filament_colour_info" in config and i < len(config["filament_colour_info"]):
            config["filament_colour_info"][i] = slot.cor
