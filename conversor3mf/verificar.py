"""Confere um 3MF convertido abrindo e regravando no slicer dele (Anycubic Slicer Next ou OrcaSlicer)."""

from __future__ import annotations

import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

from . import config
from .projeto import ler_projeto

__all__ = ["verificar"]

_NOME_DA_PLACA = re.compile(rb'(key="plater_name" value=")[^"]*(")')


def _copia_sem_nome_de_placa(arquivo: Path, destino: Path) -> Path:
    """Cópia do 3MF com o nome das placas apagado, ou o próprio arquivo se não houver nome.

    A linha de comando do Anycubic Slicer Next 2.0.0.3 trava (0xC0000005) ao abrir
    placas com nome; a interface abre normalmente, e ela mesma grava esses nomes.
    """
    with zipfile.ZipFile(arquivo) as z:
        config_modelo = z.read("Metadata/model_settings.config") \
            if "Metadata/model_settings.config" in z.namelist() else b""
        if not re.search(rb'key="plater_name" value="[^"]', config_modelo):
            return arquivo
        with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as saida:
            for nome in z.namelist():
                dados = z.read(nome)
                if nome == "Metadata/model_settings.config":
                    dados = _NOME_DA_PLACA.sub(rb"\1\2", dados)
                saida.writestr(nome, dados)
    return destino


def verificar(arquivo: str | Path, tempo_limite: int = 300) -> dict:
    """Abre o arquivo no slicer (linha de comando), exporta de novo e compara.

    Confere se o slicer aceitou a impressora e as cores dos filamentos e se a
    pintura sobreviveu intacta (pintura inválida é apagada pelo slicer ao carregar).
    """
    arquivo = Path(arquivo)
    origem = config.slicer_do_arquivo(arquivo)
    escolha = config.executavel_para(origem)
    if escolha is None:
        nome = config.NOMES_SLICER[config.ORCA if origem != config.ANYCUBIC else config.ANYCUBIC]
        variavel = "CONVERSOR3MF_ORCA" if origem != config.ANYCUBIC else "CONVERSOR3MF_SLICER"
        return {"ok": False, "conferido_no_slicer": False,
                "problemas": [f"não achei o {nome}; defina {variavel} com a pasta dele"]}
    tipo, executavel = escolha
    original = ler_projeto(arquivo)  # já falha se alguma pintura estiver corrompida
    if len(original.placas) > 1 and tipo == config.ANYCUBIC:
        # a linha de comando do Anycubic Slicer Next 2.0.0.3 trava com qualquer projeto
        # de várias placas, mesmo os salvos por ele; fica só a checagem interna
        return {
            "ok": True,
            "conferido_no_slicer": False,
            "motivo": "o slicer trava pela linha de comando em projetos com várias placas; "
                      "a pintura foi lida sem erros, mas abra no slicer para conferir",
            "impressora": original.impressora,
            "cores_dos_slots": [f.cor for f in original.filamentos],
            "triangulos_pintados_por_slot": {n: u.triangulos for n, u in original.uso.items() if u.triangulos},
            "pecas_por_slot": {n: u.pecas for n, u in original.uso.items() if u.pecas},
            "problemas": [],
        }
    with tempfile.TemporaryDirectory() as pasta:
        saida = Path(pasta) / "regravado.3mf"
        entrada = _copia_sem_nome_de_placa(arquivo, Path(pasta) / "entrada.3mf")
        processo = subprocess.run(
            [str(executavel), "--export-3mf", str(saida), str(entrada)],
            capture_output=True, text=True, timeout=tempo_limite, cwd=pasta,
        )
        if processo.returncode != 0 or not saida.exists():
            erros = [l for l in (processo.stdout + processo.stderr).splitlines() if "[error]" in l]
            return {"ok": False, "problemas": ["o slicer não conseguiu abrir o arquivo"] + erros[-5:]}
        regravado = ler_projeto(saida)

    problemas = []
    if regravado.impressora != original.impressora:
        problemas.append(f"impressora mudou: {original.impressora} -> {regravado.impressora}")
    cores_antes = [f.cor for f in original.filamentos]
    cores_depois = [f.cor for f in regravado.filamentos]
    if cores_antes != cores_depois:
        problemas.append(f"cores dos filamentos mudaram: {cores_antes} -> {cores_depois}")
    pintura_antes = {n: u.triangulos for n, u in original.uso.items() if u.triangulos}
    pintura_depois = {n: u.triangulos for n, u in regravado.uso.items() if u.triangulos}
    if pintura_antes != pintura_depois:
        problemas.append(f"pintura mudou: {pintura_antes} -> {pintura_depois}")
    pecas_antes = {n: u.pecas for n, u in original.uso.items() if u.pecas}
    pecas_depois = {n: u.pecas for n, u in regravado.uso.items() if u.pecas}
    if pecas_antes != pecas_depois:
        problemas.append(f"filamento das peças mudou: {pecas_antes} -> {pecas_depois}")
    return {
        "ok": not problemas,
        "conferido_no_slicer": True,
        "slicer": config.NOMES_SLICER[tipo],
        "impressora": regravado.impressora,
        "cores_dos_slots": cores_depois,
        "triangulos_pintados_por_slot": pintura_depois,
        "pecas_por_slot": pecas_depois,
        "problemas": problemas,
    }
