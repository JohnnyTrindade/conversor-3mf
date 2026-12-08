"""Onde ficam os dados do usuário e os slicers (Anycubic Slicer Next e OrcaSlicer).

Variáveis de ambiente (opcionais):
- CONVERSOR3MF_DADOS: pasta do molde e dos slots do ACE (sem ela, no Windows, também procura a
  cópia desviada para apps empacotados; veja _pasta_windows)
- CONVERSOR3MF_SLICER: pasta de instalação do Anycubic Slicer Next (ou o executável)
- CONVERSOR3MF_SLICER_CONF: arquivo AnycubicSlicerNext.conf (configuração do usuário no slicer)
- CONVERSOR3MF_ORCA: pasta do OrcaSlicer (ou o executável), útil na versão portátil
- CONVERSOR3MF_ORCA_CONF: arquivo OrcaSlicer.conf
"""

from __future__ import annotations

import os
import re
import sys
import zipfile
from pathlib import Path

__all__ = ["pasta_dados", "pasta_slicer", "executavel_slicer", "pasta_perfis", "conf_slicer",
           "slicer_do_arquivo", "slicer_do_texto", "executavel_para", "NOMES_SLICER"]

ANYCUBIC, ORCA, BAMBU = "anycubic", "orca", "bambu"
NOMES_SLICER = {ANYCUBIC: "Anycubic Slicer Next", ORCA: "OrcaSlicer", BAMBU: "Bambu Studio"}
_SLICERS = {
    ANYCUBIC: {"ambiente": "CONVERSOR3MF_SLICER", "registro": "anycubicslicernext", "pasta": "AnycubicSlicerNext",
               "exes": ("AnycubicSlicerNext.exe", "Contents/MacOS/AnycubicSlicerNext"),
               "app_mac": "/Applications/AnycubicSlicerNext.app", "conf": ("AnycubicSlicerNext", "AnycubicSlicerNext.conf"),
               "conf_ambiente": "CONVERSOR3MF_SLICER_CONF"},
    ORCA: {"ambiente": "CONVERSOR3MF_ORCA", "registro": "orcaslicer", "pasta": "OrcaSlicer",
           "exes": ("orca-slicer.exe", "OrcaSlicer.exe", "Contents/MacOS/OrcaSlicer", "orca-slicer"),
           "app_mac": "/Applications/OrcaSlicer.app", "conf": ("OrcaSlicer", "OrcaSlicer.conf"),
           "conf_ambiente": "CONVERSOR3MF_ORCA_CONF"},
}

NOME_APP = "conversor3mf"


def pasta_dados() -> Path:
    if os.environ.get("CONVERSOR3MF_DADOS"):
        return Path(os.environ["CONVERSOR3MF_DADOS"])
    if sys.platform == "win32":
        return _pasta_windows()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / NOME_APP
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / NOME_APP


def _pasta_windows() -> Path:
    """%APPDATA%\\conversor3mf, ou a cópia que o Windows criou para um app empacotado.

    Programas iniciados por apps da Microsoft Store/MSIX (ex.: Claude Desktop rodando o servidor
    MCP) gravam em %APPDATA% sem saber que o Windows desvia para
    %LOCALAPPDATA%\\Packages\\<app>\\LocalCache\\Roaming. Quem roda fora do app (um terminal comum)
    não enxerga esses dados. Por isso, entre as pastas que existem, vale a de meu_ace.json mais novo.
    """
    real = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / NOME_APP
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    candidatas = [real, *sorted((local / "Packages").glob(f"*/LocalCache/Roaming/{NOME_APP}"))]

    def data(p: Path) -> float:
        try:
            return (p / "meu_ace.json").stat().st_mtime
        except OSError:
            return -1.0

    melhor = max(candidatas, key=data)  # empate (ou nada existe): a primeira, a pasta normal
    return melhor if data(melhor) >= 0 else real


def _do_registro(procura: str = "anycubicslicernext") -> list[Path]:
    if sys.platform != "win32":
        return []
    import winreg

    achados = []
    chaves = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for raiz, caminho in chaves:
        try:
            pai = winreg.OpenKey(raiz, caminho)
        except OSError:
            continue
        with pai:
            for i in range(winreg.QueryInfoKey(pai)[0]):
                try:
                    with winreg.OpenKey(pai, winreg.EnumKey(pai, i)) as filho:
                        nome = str(winreg.QueryValueEx(filho, "DisplayName")[0])
                        if procura not in nome.replace(" ", "").lower():
                            continue
                        for valor in ("DisplayIcon", "UninstallString", "InstallLocation"):
                            try:
                                texto = str(winreg.QueryValueEx(filho, valor)[0]).strip('" ').split(",")[0]
                            except OSError:
                                continue
                            if texto:
                                p = Path(texto)
                                achados.append(p.parent if p.suffix.lower() == ".exe" else p)
                except OSError:
                    continue
    return achados


def _desligados() -> bool:
    """CONVERSOR3MF_SLICER=nenhum finge que nenhum slicer está instalado (usado nos testes)."""
    valor = os.environ.get("CONVERSOR3MF_SLICER")
    return valor is not None and valor.strip().lower() in ("", "nenhum", "none")


def pasta_slicer(tipo: str = ANYCUBIC) -> Path | None:
    """Pasta de instalação do slicer (Anycubic Slicer Next ou OrcaSlicer), ou None se não encontrar."""
    info = _SLICERS[tipo]
    if _desligados() and not (tipo == ORCA and os.environ.get(info["ambiente"])):
        return None
    candidatos: list[Path] = []
    escolhido = os.environ.get(info["ambiente"])
    if escolhido and escolhido.strip().lower() not in ("nenhum", "none"):
        p = Path(escolhido)
        candidatos.append(p.parent if p.is_file() else p)
    elif escolhido is not None:
        return None
    candidatos += _do_registro(info["registro"])
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
            if base:
                candidatos += [Path(base) / info["pasta"], Path(base) / "Programs" / info["pasta"]]
    elif sys.platform == "darwin":
        candidatos.append(Path(info["app_mac"]))
    for c in candidatos:
        if executavel_slicer(c, tipo) is not None:
            return c
    return None


def executavel_slicer(pasta: Path | None = None, tipo: str = ANYCUBIC) -> Path | None:
    pasta = pasta if pasta is not None else pasta_slicer(tipo)
    if pasta is None:
        return None
    for nome in _SLICERS[tipo]["exes"]:
        if (pasta / nome).is_file():
            return pasta / nome
    return None


def _mais_nova(nome_pasta: str, arquivo: str) -> Path:
    """O arquivo em %APPDATA%/<pasta>, ou na cópia desviada de app empacotado se ela for mais nova."""
    real = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / nome_pasta / arquivo
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    candidatas = [real, *sorted((local / "Packages").glob(f"*/LocalCache/Roaming/{nome_pasta}/{arquivo}"))]

    def data(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return -1.0

    melhor = max(candidatas, key=data)
    return melhor if data(melhor) >= 0 else real


def conf_slicer(tipo: str = ANYCUBIC) -> Path:
    """Configuração do usuário no slicer: guarda, entre outras coisas, os filamentos da barra lateral."""
    info = _SLICERS[tipo]
    if os.environ.get(info["conf_ambiente"]):
        return Path(os.environ[info["conf_ambiente"]])
    pasta, arquivo = info["conf"]
    if sys.platform == "win32":
        return _mais_nova(pasta, arquivo)
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / pasta / arquivo


def slicer_do_texto(slice_info: str) -> str:
    """Qual slicer gravou o projeto, pela assinatura em Metadata/slice_info.config.

    O OrcaSlicer grava "BambuStudio" como aplicativo, mas deixa OrcaSlicer-Version aqui.
    """
    if "X-ACNext" in slice_info:
        return ANYCUBIC
    if "OrcaSlicer-Version" in slice_info or re.search(r"OrcaSlicer", slice_info):
        return ORCA
    return BAMBU


def slicer_do_arquivo(caminho: str | Path) -> str:
    try:
        with zipfile.ZipFile(caminho) as z:
            texto = (z.read("Metadata/slice_info.config").decode("utf8", "replace")
                     if "Metadata/slice_info.config" in z.namelist() else "")
    except (OSError, zipfile.BadZipFile):
        texto = ""
    return slicer_do_texto(texto)


def executavel_para(tipo: str) -> tuple[str, Path] | None:
    """Executável para abrir um arquivo do slicer `tipo`; projetos da Bambu abrem no OrcaSlicer."""
    ordem = {ANYCUBIC: (ANYCUBIC,), ORCA: (ORCA,), BAMBU: (ORCA,)}.get(tipo, (ANYCUBIC, ORCA))
    for t in ordem:
        exe = executavel_slicer(tipo=t)
        if exe is not None:
            return t, exe
    return None


def pasta_perfis() -> Path | None:
    """Pasta com os perfis de sistema da Anycubic (processo, filamento, impressora)."""
    pasta = pasta_slicer()
    if pasta is None:
        return None
    for p in (pasta / "resources" / "profiles" / "Anycubic",
              pasta / "Contents" / "Resources" / "profiles" / "Anycubic"):
        if p.is_dir():
            return p
    return None
