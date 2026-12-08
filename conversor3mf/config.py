"""Onde ficam os dados do usuário e o Anycubic Slicer Next.

Variáveis de ambiente (opcionais):
- CONVERSOR3MF_DADOS: pasta do molde e dos slots do ACE (sem ela, no Windows, também procura a
  cópia desviada para apps empacotados; veja _pasta_windows)
- CONVERSOR3MF_SLICER: pasta de instalação do Anycubic Slicer Next (ou o executável)
- CONVERSOR3MF_SLICER_CONF: arquivo AnycubicSlicerNext.conf (configuração do usuário no slicer)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

__all__ = ["pasta_dados", "pasta_slicer", "executavel_slicer", "pasta_perfis", "conf_slicer"]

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


def _do_registro() -> list[Path]:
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
                        if "anycubicslicernext" not in nome.replace(" ", "").lower():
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


def pasta_slicer() -> Path | None:
    """Pasta de instalação do Anycubic Slicer Next, ou None se não encontrar."""
    candidatos: list[Path] = []
    escolhido = os.environ.get("CONVERSOR3MF_SLICER")
    if escolhido is not None and escolhido.strip().lower() in ("", "nenhum", "none"):
        return None  # usado nos testes: finge que o slicer não está instalado
    if escolhido:
        p = Path(escolhido)
        candidatos.append(p.parent if p.is_file() else p)
    candidatos += _do_registro()
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
            if base:
                candidatos += [Path(base) / "AnycubicSlicerNext", Path(base) / "Programs" / "AnycubicSlicerNext"]
    elif sys.platform == "darwin":
        candidatos.append(Path("/Applications/AnycubicSlicerNext.app"))
    for c in candidatos:
        if executavel_slicer(c) is not None:
            return c
    return None


def executavel_slicer(pasta: Path | None = None) -> Path | None:
    pasta = pasta if pasta is not None else pasta_slicer()
    if pasta is None:
        return None
    for p in (pasta / "AnycubicSlicerNext.exe", pasta / "Contents" / "MacOS" / "AnycubicSlicerNext"):
        if p.is_file():
            return p
    return None


def conf_slicer() -> Path:
    """AnycubicSlicerNext.conf: guarda, entre outras coisas, os filamentos da barra lateral."""
    if os.environ.get("CONVERSOR3MF_SLICER_CONF"):
        return Path(os.environ["CONVERSOR3MF_SLICER_CONF"])
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "AnycubicSlicerNext" / "AnycubicSlicerNext.conf"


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
