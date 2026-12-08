"""Avaliação de um projeto antes de imprimir: geometria, configurações e fatiamento.

Três fontes, cada uma com o que sabe fazer melhor:
- geometria (a malha do 3MF, já na posição da mesa): balanços que pedem suporte, tetos e
  pontes, pontos que começam no ar, contato com a mesa, risco de tombar, malha aberta;
- configurações do projeto: paredes, topo, fundo, preenchimento, suporte, brim;
- fatiamento pelo Anycubic Slicer Next ou pelo OrcaSlicer (linha de comando): tempo, peso, e quanto de cada
  tipo de extrusão (ponte, parede em balanço, suporte, preenchimento de vãos) vai em cada altura.

O resultado aponta riscos com o motivo; não garante que a impressão sai perfeita.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import tempfile
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import config
from .ilhas import VISTAS, _png, _transformacao, ler_objetos
from .projeto import ler_projeto
from .verificar import _copia_sem_nome_de_placa

__all__ = ["avaliar", "analisar_geometria", "ler_gcode"]

LIMIAR_PADRAO = 30.0  # graus a partir da horizontal (support_threshold_angle do slicer)
ANGULO_ARRISCADO = 45.0  # entre o limiar e este ângulo o balanço costuma sair, mas com rebarba
PONTE_LONGA = 25.0  # mm de vão entre apoios: acima disso a ponte cede
PONTE_MAXIMA = 80.0
DISTANCIA_MAXIMA = 20.0  # mm: até onde a distância ao material de baixo é medida  # mm: vão maior que isso nem conta como ponte
AREA_MINIMA = 4.0  # mm²: regiões menores que isso viram ruído (texto, detalhes)
ALCANCE_MINIMO = 1.5  # mm: balanço que avança menos que isso para fora sai sem suporte (relevos)
MARGEM_LIMIAR = 5.0  # graus: até isso abaixo do limiar, balanço curto vira só "arriscado"
ALCANCE_CURTO = 3.0  # mm
PERTO_DA_MESA = 0.5  # mm: abaixo disso o que sai no ar só cai na mesa e emenda
VIZINHANCA = 2.0  # mm: material até essa distância, ao lado e logo abaixo, segura um ponto "no ar"

# cores do mapa
CINZA = (150, 150, 158)
VERDE = (60, 170, 90)  # encostado na mesa
VERMELHO = (220, 50, 40)  # precisa de suporte
LARANJA = (240, 150, 30)  # balanço arriscado
AZUL = (70, 140, 230)  # teto plano curto (ponte)
ROXO = (160, 70, 200)  # teto plano longo


# ---------------------------------------------------------------- utilidades


def _componentes(n: int, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Rótulo da componente conexa de cada nó (grafo de arestas a-b), só com numpy."""
    rotulo = np.arange(n)
    if len(a) == 0:
        return rotulo
    while True:
        menor = np.minimum(rotulo[a], rotulo[b])
        novo = rotulo.copy()
        np.minimum.at(novo, a, menor)
        np.minimum.at(novo, b, menor)
        novo = novo[novo]  # encurta caminhos
        if np.array_equal(novo, rotulo):
            return rotulo
        rotulo = novo


def _numero(valor, padrao: float = 0.0) -> float:
    """'15%', ['0.2'], '0.2' -> float."""
    if isinstance(valor, list):
        valor = valor[0] if valor else None
    if valor is None or valor == "":
        return padrao
    try:
        return float(str(valor).strip().rstrip("%"))
    except ValueError:
        return padrao


def _texto(valor, padrao: str = "") -> str:
    if isinstance(valor, list):
        valor = valor[0] if valor else None
    return padrao if valor is None else str(valor)


# ---------------------------------------------------------------- leitura do projeto


@dataclass
class Peca:
    """Um objeto da mesa, com a malha já na posição de impressão."""
    id: str
    nome: str
    v: np.ndarray  # vértices soldados (n, 3)
    t: np.ndarray  # triângulos (m, 3) em índices de v
    ajustes: dict = field(default_factory=dict)  # configurações só deste objeto


def _itens(principal: str) -> dict[str, np.ndarray]:
    """id do objeto -> transformação da mesa (a primeira instância)."""
    itens = {}
    for attrs in re.findall(r"<item\b([^>]*)/?>", principal):
        obj = re.search(r'objectid="(\d+)"', attrs)
        transf = re.search(r'transform="([^"]+)"', attrs)
        if obj and obj.group(1) not in itens:
            itens[obj.group(1)] = _transformacao(transf.group(1) if transf else None)
    return itens


IGNORAR_AJUSTE = {"name", "extruder", "source_object_id", "source_volume_id", "source_offset_x",
                  "source_offset_y", "source_offset_z", "source_file", "matrix", "mesh_stat"}


def _ajustes(ms: str) -> dict[str, dict]:
    """Configurações próprias de cada objeto no model_settings (ex.: wall_loops só nele)."""
    resultado = {}
    for bloco in re.findall(r"<object\b.*?</object>", ms, re.S):
        obj = re.search(r'<object id="(\d+)"', bloco).group(1)
        cabeca = bloco.split("<part", 1)[0]
        resultado[obj] = {k: v for k, v in re.findall(r'<metadata key="([^"]+)" value="([^"]*)"', cabeca)
                          if k not in IGNORAR_AJUSTE}
    return resultado


def carregar(caminho: str | Path) -> tuple[list[Peca], dict, int]:
    """Peças posicionadas, configurações do projeto e número de placas."""
    with zipfile.ZipFile(caminho) as z:
        nomes = z.namelist()
        principal = z.read("3D/3dmodel.model").decode("utf8")
        ms = z.read("Metadata/model_settings.config").decode("utf8") if "Metadata/model_settings.config" in nomes else ""
        cfg = json.loads(z.read("Metadata/project_settings.config")) if "Metadata/project_settings.config" in nomes else {}
        objetos = ler_objetos(z, principal, ms)
    itens, ajustes = _itens(principal), _ajustes(ms)
    pecas = []
    for o in objetos:
        matriz = itens.get(o.id, np.eye(4))
        vs, ts, base = [], [], 0
        for m in o.malhas:
            if not len(m.t):
                continue
            vs.append((np.c_[m.v, np.ones(len(m.v))] @ matriz)[:, :3])
            ts.append(m.t + base)
            base += len(m.v)
        if not vs:
            continue
        v, t = np.concatenate(vs), np.concatenate(ts)
        # solda vértices repetidos (STL) para achar vizinhos e bordas
        unicos, inverso = np.unique(np.round(v * 1e4).astype(np.int64), axis=0, return_inverse=True)
        v = unicos / 1e4
        t = inverso.reshape(-1)[t]
        t = t[(t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])]
        pecas.append(Peca(o.id, o.nome, v, t, ajustes.get(o.id, {})))
    placas = len(re.findall(r"<plate>", ms)) or 1
    return pecas, cfg, placas


# ---------------------------------------------------------------- geometria


@dataclass
class Regiao:
    tipo: str  # suporte, arriscado, teto, teto_longo, pequeno
    peca: str
    area_mm2: float
    centro: list[float]
    tamanho: list[float]
    vao_mm: float | None = None
    alcance_mm: float | None = None  # quanto o balanço avança para fora
    membros: np.ndarray | None = None


class Cortes:
    """Seções horizontais da peça em grade (como as camadas do slicer), para medir balanços."""

    def __init__(self, tris: np.ndarray, camada: float, passo: float = 0.25):
        self.tris, self.camada, self.passo = tris, camada, passo
        lo, hi = tris.reshape(-1, 3).min(0), tris.reshape(-1, 3).max(0)
        margem = DISTANCIA_MAXIMA
        self.x0, self.y0 = lo[0] - margem, lo[1] - margem
        self.nx = int((hi[0] - lo[0] + 2 * margem) / passo) + 1
        self.ny = int((hi[1] - lo[1] + 2 * margem) / passo) + 1
        self.zmin = lo[2]
        self.zlo, self.zhi = tris[:, :, 2].min(1), tris[:, :, 2].max(1)
        self.normal_x = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])[:, 0]
        self._distancias: dict[int, np.ndarray] = {}

    def secao(self, z: float) -> np.ndarray:
        """Grade booleana (ny, nx): onde há material na altura z.

        Usa a regra do sentido (winding), não par-ímpar: partes que se sobrepõem, comuns em
        esculturas, somam material em vez de abrir buracos.
        """
        z = z + 1e-5  # evita vértice exatamente no plano
        selecao = (self.zlo < z) & (self.zhi > z)
        t = self.tris[selecao]
        grade = np.zeros((self.ny, self.nx), dtype=bool)
        if not len(t):
            return grade
        nx_tri = self.normal_x[selecao]
        pontos, cruza = [], []
        for i, j in ((0, 1), (1, 2), (2, 0)):
            a, b = t[:, i], t[:, j]
            c = (a[:, 2] - z) * (b[:, 2] - z) < 0
            fr = np.where(c, (z - a[:, 2]) / np.where(c, b[:, 2] - a[:, 2], 1), 0)
            pontos.append(a[:, :2] + fr[:, None] * (b[:, :2] - a[:, :2]))
            cruza.append(c)
        pontos, cruza = np.stack(pontos, 1), np.stack(cruza, 1)
        ordem = np.argsort(~cruza, axis=1, kind="stable")[:, :2]
        p = np.take_along_axis(pontos, ordem[:, :, None], 1)  # (m, 2 pontas, xy)
        (xa, ya), (xb, yb) = p[:, 0].T, p[:, 1].T
        # linhas da grade que cada segmento cruza (centro da linha em y0 + (j + 0.5) * passo)
        ymin, ymax = np.minimum(ya, yb), np.maximum(ya, yb)
        j0 = np.ceil((ymin - self.y0) / self.passo - 0.5).astype(np.int64)
        j1 = np.ceil((ymax - self.y0) / self.passo - 0.5).astype(np.int64)
        n = np.maximum(j1 - j0, 0)
        if not n.sum():
            return grade
        seg = np.repeat(np.arange(len(n)), n)
        linha = np.repeat(j0, n) + (np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n))
        yc = self.y0 + (linha + 0.5) * self.passo
        fr = (yc - ya[seg]) / (yb[seg] - ya[seg])
        xc = xa[seg] + fr * (xb[seg] - xa[seg])
        # andando em +x: face virada para -x é entrada no sólido (+1), virada para +x é saída (-1)
        peso = np.where(nx_tri[seg] < 0, 1, -1).astype(np.int32)
        coluna = np.clip(np.ceil((xc - self.x0) / self.passo - 0.5).astype(np.int64), 0, self.nx)
        dentro = (linha >= 0) & (linha < self.ny)
        diff = np.zeros((self.ny, self.nx + 1), dtype=np.int32)
        np.add.at(diff, (linha[dentro], coluna[dentro]), peso[dentro])
        return np.cumsum(diff, axis=1)[:, :-1] > 0

    def perto_de_material(self, p: np.ndarray, distancia: float) -> bool:
        """O ponto está dentro do material da camada logo abaixo, ou a até `distancia` mm dele?"""
        indice = max(int((p[2] - self.zmin) / self.camada) - 1, 0)
        dist = self._distancia(indice)
        i = int(np.clip((p[0] - self.x0) / self.passo, 0, self.nx - 1))
        j = int(np.clip((p[1] - self.y0) / self.passo, 0, self.ny - 1))
        return bool(dist[j, i] <= distancia)

    def _distancia(self, indice: int) -> np.ndarray:
        """Distância (mm) de cada célula até o material da camada `indice`."""
        if indice not in self._distancias:
            atual = self.secao(self.zmin + (indice + 0.5) * self.camada)
            dist = np.full(atual.shape, np.inf)
            dist[atual] = 0
            for k in range(1, int(DISTANCIA_MAXIMA / self.passo) + 1):
                novo = atual.copy()
                novo[1:] |= atual[:-1]
                novo[:-1] |= atual[1:]
                novo[:, 1:] |= atual[:, :-1]
                novo[:, :-1] |= atual[:, 1:]
                if k % 2 == 0:  # alterna vizinhança de 4 e de 8 para chegar perto do círculo
                    novo[1:, 1:] |= atual[:-1, :-1]
                    novo[:-1, :-1] |= atual[1:, 1:]
                    novo[1:, :-1] |= atual[:-1, 1:]
                    novo[:-1, 1:] |= atual[1:, :-1]
                dist[novo & ~atual] = k * self.passo
                if novo.all():
                    break
                atual = novo
            self._distancias[indice] = dist
        return self._distancias[indice]

    def _celulas(self, pontos: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
        indice = max(int((pontos[:, 2].min() - self.zmin) / self.camada) - 1, 0)
        i = np.clip(((pontos[:, 0] - self.x0) / self.passo).astype(np.int64), 0, self.nx - 1)
        j = np.clip(((pontos[:, 1] - self.y0) / self.passo).astype(np.int64), 0, self.ny - 1)
        return i, j, indice

    def alcance(self, pontos: np.ndarray) -> float:
        """Quanto os pontos de um balanço avançam além do material da camada logo abaixo dele."""
        i, j, indice = self._celulas(pontos)
        d = self._distancia(indice)[j, i]
        return float(np.where(np.isinf(d), DISTANCIA_MAXIMA, d).max())

    def _apoios(self, indice: int) -> tuple[np.ndarray, np.ndarray]:
        """Para cada célula: vão livre (mm) até material dos dois lados, em x e em y (inf se faltar um lado)."""
        chave = ("apoio", indice)
        if chave not in self._distancias:
            cheio = self.secao(self.zmin + (indice + 0.5) * self.camada)
            vaos = []
            for eixo in (1, 0):
                m = cheio if eixo == 1 else cheio.T
                pos = np.arange(m.shape[1])[None, :].repeat(m.shape[0], 0)
                esq = np.maximum.accumulate(np.where(m, pos, -1), axis=1)
                dir_ = np.minimum.accumulate(np.where(m, pos, m.shape[1])[:, ::-1], axis=1)[:, ::-1]
                vao = np.where((esq >= 0) & (dir_ < m.shape[1]), (dir_ - esq) * self.passo, np.inf)
                vao[m] = 0
                vaos.append(vao if eixo == 1 else vao.T)
            self._distancias[chave] = (vaos[0], vaos[1])
        return self._distancias[chave]

    def vao_de_ponte(self, pontos: np.ndarray) -> tuple[float, float]:
        """(fração dos pontos apoiada dos dois lados, maior vão entre apoios em mm).

        Ponte tem material embaixo dos dois lados opostos (como o alto de uma porta);
        um teto que só se apoia de um lado é uma marquise e precisa de suporte.
        """
        i, j, indice = self._celulas(pontos)
        vx, vy = self._apoios(indice)
        vao = np.minimum(vx[j, i], vy[j, i])
        apoiado = np.isfinite(vao) & (vao <= PONTE_MAXIMA)
        maior = float(vao[apoiado].max()) if apoiado.any() else 0.0
        return float(apoiado.mean()), maior


def _amostras(tris: np.ndarray, area: np.ndarray) -> np.ndarray:
    """Vértices mais pontos espalhados dentro dos triângulos grandes (~1 por mm²)."""
    pontos = [tris.reshape(-1, 3), tris.mean(1)]
    grandes = np.nonzero(area > 2.0)[0]
    if len(grandes):
        n = np.minimum((area[grandes] / 1.0).astype(np.int64), 400)
        dono = np.repeat(grandes, n)
        rng = np.random.default_rng(0)
        a, b = rng.random(len(dono)), rng.random(len(dono))
        troca = a + b > 1
        a[troca], b[troca] = 1 - a[troca], 1 - b[troca]
        t = tris[dono]
        pontos.append(t[:, 0] + a[:, None] * (t[:, 1] - t[:, 0]) + b[:, None] * (t[:, 2] - t[:, 0]))
    return np.concatenate(pontos)


def _regioes(peca: Peca, tris: np.ndarray, selecao: np.ndarray, area: np.ndarray, cortes: "Cortes | None",
             tipo: str, minimo: float, inclinacao: np.ndarray | None = None, limiar: float = LIMIAR_PADRAO
             ) -> list[Regiao]:
    """Agrupa triângulos selecionados que se tocam e devolve as regiões com área >= minimo."""
    indices = np.nonzero(selecao)[0]
    if not len(indices):
        return []
    sub = peca.t[indices]
    rot = _componentes(len(peca.v), np.r_[sub[:, 0], sub[:, 1]], np.r_[sub[:, 1], sub[:, 2]])
    grupo = rot[sub[:, 0]]
    regioes = []
    for g in np.unique(grupo):
        membros = indices[grupo == g]
        a = float(area[membros].sum())
        if a < minimo:
            continue
        pontos = tris[membros].reshape(-1, 3)
        lo, hi = pontos.min(0), pontos.max(0)
        amostra = _amostras(tris[membros], area[membros])
        alcance = cortes.alcance(amostra) if cortes is not None else None
        vao = None
        tipo_final = tipo
        if tipo == "teto" and cortes is not None:
            apoiado, vao = cortes.vao_de_ponte(amostra)
            if apoiado < 0.85 and alcance is not None and alcance >= ALCANCE_MINIMO:
                tipo_final = "suporte"  # marquise: só tem apoio de um lado
                vao = None
            elif alcance is not None:
                # numa ponte de verdade o ponto mais longe do apoio fica no meio do vão; uma borda
                # curta encostada na parede não vira ponte longa só porque a parede oposta está longe
                vao = min(vao, 2 * alcance)
        if alcance is not None and alcance < ALCANCE_MINIMO and tipo != "teto":
            tipo_final = "pequeno"
        elif tipo == "suporte" and inclinacao is not None and alcance is not None:
            # pouco abaixo do limiar e curto (ex.: flancos de rosca a 28°) sai com rebarba, sem cair
            media = float((inclinacao[membros] * area[membros]).sum() / max(area[membros].sum(), 1e-9))
            if media >= limiar - MARGEM_LIMIAR and alcance <= ALCANCE_CURTO:
                tipo_final = "arriscado"
        regioes.append(Regiao(tipo_final, peca.id, round(a, 1), [round(float(c), 1) for c in (lo + hi) / 2],
                              [round(float(c), 1) for c in hi - lo], None if vao is None else round(vao, 1),
                              None if alcance is None else round(alcance, 1), membros))
    return sorted(regioes, key=lambda r: -r.area_mm2)


def _no_ar(peca: Peca, altura_camada: float, cortes: Cortes) -> list[dict]:
    """Pontos onde a impressão começa no ar: mínimos locais da malha acima da mesa.

    Um vértice (ou um patamar plano de vértices na mesma altura) sem nenhum vizinho mais
    baixo é por onde o slicer começa a imprimir aquela parte. Se não houver nada logo
    abaixo dele, o filamento sai no ar.
    """
    v, t = peca.v, peca.t
    z = v[:, 2]
    zmin = z.min()
    a = np.r_[t[:, 0], t[:, 1], t[:, 2]]
    b = np.r_[t[:, 1], t[:, 2], t[:, 0]]
    plano = np.abs(z[a] - z[b]) < 1e-3
    patamar = _componentes(len(v), a[plano], b[plano])
    tem_mais_baixo = np.zeros(len(v), dtype=bool)
    desce = z[b] < z[a] - 1e-3
    tem_mais_baixo[patamar[a[desce]]] = True
    desce = z[a] < z[b] - 1e-3
    tem_mais_baixo[patamar[b[desce]]] = True
    usados = np.unique(t)
    candidatos = usados[~tem_mais_baixo[patamar[usados]] & (z[usados] > zmin + max(altura_camada, PERTO_DA_MESA))]
    if not len(candidatos):
        return []
    # junta o patamar inteiro num ponto só
    grupos: dict[int, list[int]] = defaultdict(list)
    for i in candidatos.tolist():
        grupos[int(patamar[i])].append(i)
    pontos = []
    for membros in grupos.values():
        p = v[membros].mean(0)
        # um relevo numa parede, ou uma bolinha enterrada no corpo, começa num ponto mais baixo
        # que os vizinhos, mas a camada de baixo já tem material ali do lado: o slicer emenda
        if cortes.perto_de_material(p, VIZINHANCA):
            continue
        pontos.append({"peca": peca.id, "posicao_mm": [round(float(c), 1) for c in p]})
    return sorted(pontos, key=lambda d: d["posicao_mm"][2])


def analisar_geometria(pecas: list[Peca], cfg: dict) -> dict:
    """Números da malha e uma classe por triângulo (para o mapa)."""
    camada = _numero(cfg.get("layer_height"), 0.2)
    limiar = _numero(cfg.get("support_threshold_angle"), 0) or LIMIAR_PADRAO
    area_mesa = cfg.get("printable_area") or []
    altura_max = _numero(cfg.get("printable_height"), 0)
    resultado = {"pecas": [], "regioes": [], "no_ar": [], "classes": {}}
    for peca in pecas:
        tris = peca.v[peca.t]
        normal = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        comp = np.linalg.norm(normal, axis=1)
        area = comp / 2
        nz = normal[:, 2] / (comp + 1e-12)
        zmin, zmax = float(peca.v[:, 2].min()), float(peca.v[:, 2].max())
        z_baixo = tris[:, :, 2].min(1)
        # tudo que fica dentro da primeira camada e aponta para baixo encosta na mesa
        na_mesa = (nz < -0.5) & (tris[:, :, 2].max(1) <= zmin + camada)
        inclinacao = np.degrees(np.arccos(np.clip(-nz, -1, 1)))  # 0 = teto plano, 90 = parede
        para_baixo = (nz < -1e-3) & ~na_mesa & (z_baixo > zmin + max(camada, PERTO_DA_MESA))
        teto = para_baixo & (inclinacao < 5)
        suporte = para_baixo & (inclinacao >= 5) & (inclinacao < limiar)
        arriscado = para_baixo & (inclinacao >= limiar) & (inclinacao < ANGULO_ARRISCADO)

        cortes = Cortes(tris, camada)
        regioes = (_regioes(peca, tris, suporte, area, cortes, "suporte", AREA_MINIMA, inclinacao, limiar)
                   + _regioes(peca, tris, arriscado, area, cortes, "arriscado", AREA_MINIMA * 3)
                   + _regioes(peca, tris, teto, area, cortes, "teto", AREA_MINIMA))
        for r in regioes:
            if r.tipo == "teto" and r.vao_mm is not None and r.vao_mm > PONTE_LONGA:
                r.tipo = "teto_longo"
        classe = np.zeros(len(peca.t), dtype=np.int8)  # 0 cinza: inclui relevos e regiões minúsculas
        classe[na_mesa] = 1
        cor_do_tipo = {"suporte": 2, "arriscado": 3, "teto": 4, "teto_longo": 5}
        for r in regioes:
            if r.tipo in cor_do_tipo:
                classe[r.membros] = cor_do_tipo[r.tipo]
        resultado["classes"][peca.id] = classe
        area_suporte = sum(r.area_mm2 for r in regioes if r.tipo == "suporte")
        area_arriscada = sum(r.area_mm2 for r in regioes if r.tipo == "arriscado")

        contato = tris[na_mesa][:, :, :2].reshape(-1, 2)
        base = (contato.max(0) - contato.min(0)) if len(contato) else np.zeros(2)
        lo, hi = peca.v.min(0), peca.v.max(0)
        # bordas abertas: aresta que não é dividida por exatamente dois triângulos
        arestas = np.sort(np.r_[peca.t[:, [0, 1]], peca.t[:, [1, 2]], peca.t[:, [2, 0]]], axis=1)
        _, contagem = np.unique(arestas, axis=0, return_counts=True)
        fora_da_mesa = []
        if area_mesa:
            pts = np.array([[float(c) for c in p.split("x")] for p in area_mesa])
            mlo, mhi = pts.min(0), pts.max(0)
            if (lo[:2] < mlo - 0.5).any() or (hi[:2] > mhi + 0.5).any():
                fora_da_mesa.append("passa da borda da mesa")
        if altura_max and zmax - zmin > altura_max:
            fora_da_mesa.append(f"mais alto que {altura_max:.0f} mm")
        resultado["pecas"].append({
            "peca": peca.id,
            "nome": peca.nome,
            "triangulos": int(len(peca.t)),
            "tamanho_mm": [round(float(c), 1) for c in hi - lo],
            "contato_com_a_mesa_mm2": round(float(area[na_mesa].sum()), 1),
            "base_mm": [round(float(c), 1) for c in base],
            "area_suporte_mm2": round(area_suporte, 1),
            "area_arriscada_mm2": round(area_arriscada, 1),
            "balancos_pequenos": sum(1 for r in regioes if r.tipo == "pequeno"),
            "bordas_abertas": int((contagem != 2).sum()),
            "fora_da_mesa": fora_da_mesa,
        })
        resultado["regioes"] += [{k: v for k, v in r.__dict__.items() if k != "membros" and v is not None}
                                 for r in regioes]
        resultado["no_ar"] += _no_ar(peca, camada, cortes)
    resultado["limiar_graus"] = limiar
    return resultado


# ---------------------------------------------------------------- fatiamento


TIPOS_SUPORTE = ("Support", "Support interface", "Support transition")


def ler_gcode(caminho: Path) -> dict:
    """Resumo do G-code: tempo, peso, e quanto de cada tipo de extrusão, em que alturas."""
    extrusao: dict[str, float] = defaultdict(float)
    alturas: dict[str, list[float]] = defaultdict(list)
    camadas_por_tipo: dict[str, set] = defaultdict(set)
    tipo, z, camada, trocas = None, 0.0, 0, 0
    resumo: dict[str, str] = {}
    e_re = re.compile(r" E(-?[\d.]+)")
    with open(caminho, encoding="utf8", errors="ignore") as f:
        for linha in f:
            if linha.startswith(";"):
                if linha.startswith(";TYPE:"):
                    tipo = linha[6:].strip()
                elif linha.startswith(";Z:"):
                    z = float(linha[3:])
                elif linha.startswith(";LAYER_CHANGE"):
                    camada += 1
                elif linha.startswith("; model printing time:"):
                    # cabeçalho das impressoras Bambu: "; model printing time: 1h 36m; total estimated time: 1h 42m"
                    achado = re.search(r"total estimated time: ([^;\n]+)", linha)
                    if achado:
                        resumo.setdefault("estimated printing time (normal mode)", achado.group(1).strip())
                elif linha.startswith("; total layer number:"):
                    resumo.setdefault("total layers count", linha.split(":", 1)[1].strip())
                elif linha.startswith("; ") and " = " in linha:
                    chave, _, valor = linha[2:].partition(" = ")
                    if chave.startswith(("estimated printing time", "total filament used", "filament used",
                                         "total layers count")):
                        resumo[chave] = valor.strip()
                continue
            if linha[0] == "T" and linha[1:2].isdigit():
                trocas += 1
            elif linha.startswith("G1") and tipo and " E" in linha:
                m = e_re.search(linha)
                if m:
                    e = float(m.group(1))
                    if e > 0:
                        extrusao[tipo] += e
                        if camada not in camadas_por_tipo[tipo]:
                            camadas_por_tipo[tipo].add(camada)
                            alturas[tipo].append(z)
    total = sum(extrusao.values()) or 1.0
    gramas = _numero(resumo.get("total filament used [g]"), 0) or round(
        sum(_numero(g, 0) for g in str(resumo.get("filament used [g]", "")).split(",")), 2)
    tipos = {
        t: {"porcentagem": round(100 * e / total, 1),
            "gramas": round(gramas * e / total, 1),
            "camadas": len(camadas_por_tipo[t]),
            "alturas_mm": [round(min(alturas[t]), 1), round(max(alturas[t]), 1)]}
        for t, e in sorted(extrusao.items(), key=lambda kv: -kv[1])
    }
    return {
        "tempo": resumo.get("estimated printing time (normal mode)"),
        "gramas": gramas,
        "gramas_por_filamento": resumo.get("filament used [g]"),
        "camadas": int(_numero(resumo.get("total layers count"), camada)),
        "trocas_de_ferramenta": max(trocas - 1, 0),  # a primeira só escolhe o filamento
        "tipos": tipos,
    }


RUIDO_SLICER = ("calc_exclude_triangles", "is not there, create it")


def fatiar(arquivo: Path, placas: int, cfg: dict, tempo_limite: int = 600) -> dict:
    """Fatia pela linha de comando: projetos do Anycubic Slicer Next nele; do Orca e da Bambu no OrcaSlicer."""
    origem = config.slicer_do_arquivo(arquivo)
    impressora = _texto(cfg.get("printer_model"), "")
    if origem == config.BAMBU and impressora.startswith("Anycubic"):
        origem = config.ANYCUBIC
    escolha = config.executavel_para(origem)
    if escolha is None:
        if origem == config.ANYCUBIC:
            return {"fatiado": False, "motivo": "não achei o Anycubic Slicer Next"}
        return {"fatiado": False,
                "motivo": f"o arquivo é de {impressora or 'outra impressora'}; instale o OrcaSlicer para ter tempo, "
                          "peso e o que o slicer gera (ou converta para a sua impressora e avalie o convertido)"}
    tipo, executavel = escolha
    placa = "0"
    observacao = None
    if placas > 1:
        if tipo == config.ANYCUBIC:
            return {"fatiado": False,
                    "motivo": "a linha de comando do Anycubic Slicer Next trava em projetos com várias placas; "
                              "a avaliação usa só a geometria e as configurações"}
        placa, observacao = "1", f"o projeto tem {placas} placas; tempo e peso são só da placa 1"
    with tempfile.TemporaryDirectory() as pasta:
        entrada = _copia_sem_nome_de_placa(arquivo, Path(pasta) / "entrada.3mf")
        saida = Path(pasta) / "saida"
        ajustados: list[str] = []
        for _ in range(6):
            try:
                processo = subprocess.run([str(executavel), "--slice", placa, "--outputdir", str(saida), str(entrada)],
                                          capture_output=True, text=True, errors="replace", timeout=tempo_limite,
                                          cwd=pasta)
            except subprocess.TimeoutExpired:
                return {"fatiado": False, "motivo": f"o slicer passou de {tempo_limite} s fatiando"}
            # o OrcaSlicer recusa valores fora da faixa que o Bambu Studio aceita (ex.: -1 = automático);
            # ajusta numa cópia e tenta de novo
            fora = re.findall(r"^(\w+): (.*?) not in range \[([-\d.e+]+), ([-\d.e+]+)\]",
                              processo.stdout + processo.stderr, re.M)
            if tipo != config.ORCA or not fora or any(saida.glob("*.gcode")):
                break
            entrada = _limitar_valores(entrada, fora, Path(pasta) / f"ajustado_{len(ajustados)}.3mf")
            ajustados += [c for c, *_ in fora]
        mensagens = [l.split("]")[-1].strip() for l in (processo.stdout + processo.stderr).splitlines()
                     if ("[error]" in l or "[warning]" in l.lower()) and not any(r in l for r in RUIDO_SLICER)]
        gcodes = sorted(saida.glob("*.gcode"))
        if not gcodes:
            if any("temperature" in m.lower() or "temperatura" in m.lower() for m in mensagens):
                return {"fatiado": False, "mistura_recusada": True,
                        "motivo": "o slicer recusa fatiar materiais com temperaturas incompatíveis pela linha "
                                  "de comando; a avaliação usa só a geometria e as configurações"}
            return {"fatiado": False, "motivo": "o slicer não gerou o G-code", "mensagens_do_slicer": mensagens[-8:]}
        resultado = {"fatiado": True, "slicer": config.NOMES_SLICER[tipo], **ler_gcode(gcodes[0]),
                     "mensagens_do_slicer": mensagens[-8:]}
        if observacao:
            resultado["observacao"] = observacao
        if ajustados:
            resultado["ajustes_para_fatiar"] = (f"o OrcaSlicer não aceita {', '.join(sorted(set(ajustados)))} como "
                                                "estava no arquivo; para fatiar, usei o valor mais próximo aceito")
        return resultado


def _limitar_valores(arquivo: Path, fora: list[tuple[str, str, str, str]], destino: Path) -> Path:
    """Cópia do 3MF com os valores recusados pelo slicer trazidos para dentro da faixa aceita."""
    with zipfile.ZipFile(arquivo) as z:
        cfg = json.loads(z.read("Metadata/project_settings.config"))

        def limitar(valor, minimo: float, maximo: float):
            try:
                return f"{min(max(float(valor), minimo), maximo):g}"
            except (TypeError, ValueError):
                return valor

        for chave, _, minimo, maximo in fora:
            if chave in cfg:
                v = cfg[chave]
                cfg[chave] = [limitar(x, float(minimo), float(maximo)) for x in v] if isinstance(v, list) \
                    else limitar(v, float(minimo), float(maximo))
        with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as saida:
            for nome in z.namelist():
                dados = json.dumps(cfg).encode() if nome == "Metadata/project_settings.config" else z.read(nome)
                saida.writestr(nome, dados)
    return destino


# ---------------------------------------------------------------- regras


@dataclass
class Ponto:
    nivel: str  # problema, atencao, ok, info (não pesa no veredito)
    assunto: str
    detalhe: str
    sugestao: str = ""


def _regras_configuracao(cfg: dict, pecas: list[Peca], usados: list[int]) -> list[Ponto]:
    pontos = []
    tipos = cfg.get("filament_type") or []
    materiais = sorted({tipos[n - 1] for n in usados if 0 < n <= len(tipos)})
    if "PLA" in materiais and any(m in materiais for m in ("PETG", "ABS", "ASA", "PC")):
        slots = ", ".join(f"{n} ({tipos[n - 1]})" for n in usados if 0 < n <= len(tipos))
        pontos.append(Ponto("atencao", "materiais", f"o projeto mistura {' e '.join(materiais)} (filamentos {slots}): "
                            "eles grudam mal um no outro e pedem temperaturas diferentes",
                            "use um material só, a não ser que seja de propósito (ex.: PETG na interface do "
                            "suporte de uma peça de PLA)"))
    camada = _numero(cfg.get("layer_height"), 0.2)
    paredes = int(_numero(cfg.get("wall_loops"), 2))
    topo = int(_numero(cfg.get("top_shell_layers"), 4))
    fundo = int(_numero(cfg.get("bottom_shell_layers"), 3))
    espessura_topo = max(topo * camada, _numero(cfg.get("top_shell_thickness"), 0))
    preenchimento = _numero(cfg.get("sparse_infill_density"), 15)
    bico = _numero(cfg.get("nozzle_diameter"), 0.4)

    if paredes <= 1:
        pontos.append(Ponto("problema", "paredes", f"só {paredes} parede: a peça fica frágil e pode ter furos",
                            "use 2 paredes ou mais"))
    elif paredes == 2:
        pontos.append(Ponto("ok", "paredes", f"2 paredes ({2 * bico:.1f} mm): bom para peças decorativas",
                            "para peças que vão levar esforço, 3 ou 4 paredes"))
    else:
        pontos.append(Ponto("ok", "paredes", f"{paredes} paredes"))
    if espessura_topo < 0.6:
        pontos.append(Ponto("atencao", "topo", f"topo com {espessura_topo:.2f} mm ({topo} camadas): "
                            "pode ficar com furinhos sobre o preenchimento", "use pelo menos 0,8 mm de topo"))
    else:
        pontos.append(Ponto("ok", "topo", f"{topo} camadas ({espessura_topo:.1f} mm)"))
    if fundo * camada < 0.4:
        pontos.append(Ponto("atencao", "fundo", f"fundo com {fundo * camada:.2f} mm", "use 3 camadas ou mais"))
    if preenchimento < 0.5:
        pontos.append(Ponto("atencao", "preenchimento", "0% de preenchimento: os tetos internos ficam sem apoio",
                            "use 10% ou mais, a não ser que seja um vaso"))
    elif preenchimento < 8:
        pontos.append(Ponto("atencao", "preenchimento", f"{preenchimento:.0f}%: pouco apoio para o topo",
                            "10–15% para decoração, 20–40% para peças de uso"))
    else:
        pontos.append(Ponto("ok", "preenchimento", f"{preenchimento:.0f}% ({_texto(cfg.get('sparse_infill_pattern'), '?')})"))
    for p in pecas:
        if p.ajustes:
            lista = ", ".join(f"{k}={v}" for k, v in list(p.ajustes.items())[:8])
            pontos.append(Ponto("ok", "ajustes por objeto", f"'{p.nome}' tem configurações próprias: {lista}"))
    return pontos


def _ligado(valor) -> bool:
    return _texto(valor, "0").strip().lower() in ("1", "true")


def _regras_geometria(geo: dict, cfg: dict, pecas: list[Peca]) -> list[Ponto]:
    pontos = []
    brim = _texto(cfg.get("brim_type"), "")
    ajustes = {p.id: p.ajustes for p in pecas}

    def config_da_peca(peca: str, chave: str):
        """O ajuste próprio do objeto vale mais que o do projeto."""
        return ajustes.get(peca, {}).get(chave, cfg.get(chave))

    for p in geo["pecas"]:
        for problema in p["fora_da_mesa"]:
            pontos.append(Ponto("problema", "tamanho", f"'{p['nome']}' {problema}", "reduza ou gire a peça"))
        if p["bordas_abertas"]:
            pontos.append(Ponto("atencao", "malha", f"'{p['nome']}' tem {p['bordas_abertas']} bordas abertas "
                                "(furos na malha)", "o slicer costuma consertar; confira a prévia das camadas"))
        contato, altura = p["contato_com_a_mesa_mm2"], p["tamanho_mm"][2]
        menor_base = min(p["base_mm"]) if p["contato_com_a_mesa_mm2"] else 0
        if contato < 1:
            pontos.append(Ponto("problema", "base", f"'{p['nome']}' não tem face plana encostada na mesa",
                                "gire a peça para apoiar uma face plana, ou use suporte e brim"))
        elif contato < 60 or (menor_base and altura / menor_base > 4):
            texto = f"'{p['nome']}' encosta {contato:.0f} mm² na mesa"
            if menor_base:
                texto += f" e tem {altura:.0f} mm de altura sobre {menor_base:.0f} mm de base"
            pontos.append(Ponto("atencao", "base", texto + ": pode soltar ou tombar",
                                "brim ajuda" + ("" if brim in ("no_brim", "") else f" (brim está em '{brim}')")))
        else:
            pontos.append(Ponto("ok", "base", f"'{p['nome']}' encosta {contato:.0f} mm² na mesa"))

    algum_suporte = False
    for p in geo["pecas"]:
        nome, pid = p["nome"], p["peca"]
        ligado = _ligado(config_da_peca(pid, "enable_support"))
        algum_suporte |= ligado
        precisa = [r for r in geo["regioes"] if r["tipo"] == "suporte" and r["peca"] == pid]
        no_ar = [x for x in geo["no_ar"] if x["peca"] == pid]
        area_suporte = sum(r["area_mm2"] for r in precisa)
        prefixo = f"'{nome}': " if len(geo["pecas"]) > 1 else ""
        if precisa or no_ar:
            detalhe = []
            if precisa:
                detalhe.append(f"{len(precisa)} região(ões) com balanço abaixo de {geo['limiar_graus']:.0f}° "
                               f"({area_suporte:.0f} mm², em vermelho no mapa)")
            if no_ar:
                detalhe.append(f"{len(no_ar)} ponto(s) que começam no ar (círculos amarelos)")
            texto = prefixo + "; ".join(detalhe)
            if ligado:
                so_na_mesa = _ligado(config_da_peca(pid, "support_on_build_plate_only"))
                tipo = _texto(config_da_peca(pid, "support_type"), "")
                onde = ", só a partir da mesa" if so_na_mesa else ""
                pontos.append(Ponto("ok", "suporte", f"{texto}; o suporte está ligado ({tipo}{onde})",
                                    "confira se o suporte alcança esses pontos" if so_na_mesa else ""))
            else:
                nivel = "problema" if (no_ar or area_suporte > 50) else "atencao"
                pontos.append(Ponto(nivel, "suporte", f"{texto}, e o suporte está desligado",
                                    "ligue o suporte (árvore costuma bastar) ou gire a peça"))
        elif ligado:
            pontos.append(Ponto("ok", "suporte", prefixo + "o suporte está ligado, e não achei balanço grande",
                                "talvez dê para desligar e economizar; confira na prévia do slicer"))
        else:
            pontos.append(Ponto("ok", "suporte", prefixo + "nenhum balanço precisa de suporte"))
    suporte_ligado = algum_suporte
    arriscado = [r for r in geo["regioes"] if r["tipo"] == "arriscado"]
    longos = [r for r in geo["regioes"] if r["tipo"] == "teto_longo"]
    tetos = [r for r in geo["regioes"] if r["tipo"] == "teto"]
    if arriscado:
        area = sum(r["area_mm2"] for r in arriscado)
        pontos.append(Ponto("atencao", "balanços", f"{len(arriscado)} região(ões) inclinada(s) perto do limite, "
                            f"entre {geo['limiar_graus'] - MARGEM_LIMIAR:.0f}° e {ANGULO_ARRISCADO:.0f}° "
                            f"({area:.0f} mm², laranja): costumam sair, com rebarba por baixo",
                            "ventilação no máximo nessas alturas ajuda"))
    if longos:
        maior = max(r["vao_mm"] for r in longos)
        pontos.append(Ponto("atencao" if suporte_ligado else "problema", "pontes",
                            f"{len(longos)} teto(s) plano(s) com vão de até {maior:.0f} mm (roxo): ponte longa cede",
                            "suporte embaixo, ou gire a peça"))
    elif tetos:
        pontos.append(Ponto("ok", "pontes", f"{len(tetos)} teto(s) plano(s) curtos (azul): o slicer faz ponte"))
    return pontos


def _regras_fatiamento(fat: dict, cfg: dict) -> list[Ponto]:
    if not fat.get("fatiado"):
        conhecido = fat.get("mistura_recusada") or "mensagens_do_slicer" not in fat
        return [Ponto("info" if conhecido else "atencao", "fatiamento", fat.get("motivo", "não fatiado"))]
    pontos = [Ponto("ok", "fatiamento", f"{fat['tempo']}, {fat['gramas']:.1f} g, {fat['camadas']} camadas"
                    + (f", {fat['trocas_de_ferramenta']} trocas de cor" if fat["trocas_de_ferramenta"] else ""))]
    tipos = fat["tipos"]
    vaos = tipos.get("Gap infill")
    if vaos and vaos["porcentagem"] >= 3:
        pontos.append(Ponto("atencao", "partes finas",
                            f"{vaos['porcentagem']:.1f}% do filamento é preenchimento de vãos, entre "
                            f"{vaos['alturas_mm'][0]} e {vaos['alturas_mm'][1]} mm: há partes estreitas demais "
                            "para paredes inteiras", "costuma sair bem; se forem detalhes finos, confira na prévia"))
    torre = tipos.get("Prime tower")
    if torre and torre["porcentagem"] >= 1:
        pontos.append(Ponto("ok", "torre de limpeza", f"{torre['gramas']:.1f} g ({torre['porcentagem']:.0f}% do "
                            "filamento) vão para a torre de limpeza das trocas de cor"))
    suporte = sum(tipos[t]["gramas"] for t in TIPOS_SUPORTE if t in tipos)
    if suporte:
        pontos.append(Ponto("ok", "suporte gerado", f"{suporte:.1f} g de suporte "
                            f"({100 * suporte / max(fat['gramas'], 0.01):.0f}% do total)"))
    balanco = tipos.get("Overhang wall")
    if balanco and balanco["porcentagem"] >= 1:
        pontos.append(Ponto("atencao", "paredes em balanço", f"{balanco['porcentagem']:.1f}% das paredes saem em "
                            f"balanço, entre {balanco['alturas_mm'][0]} e {balanco['alturas_mm'][1]} mm"))
    for m in fat.get("mensagens_do_slicer") or []:
        pontos.append(Ponto("atencao", "aviso do slicer", m))
    return pontos


# ---------------------------------------------------------------- mapa


PALETA = np.array([CINZA, VERDE, VERMELHO, LARANJA, AZUL, ROXO], float)


def _painel(pecas: list[Peca], classes: dict, vista: str, largura: int, altura: int,
            no_ar: list[dict], fonte) -> Image.Image:
    eixo_x, eixo_y, eixo_z = VISTAS[vista]
    tris = np.concatenate([p.v[p.t] for p in pecas])
    classe = np.concatenate([classes[p.id] for p in pecas])
    normal = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    normal /= np.linalg.norm(normal, axis=1)[:, None] + 1e-12
    luz = normal @ eixo_z
    visivel = luz > 1e-3
    tris, classe, luz = tris[visivel], classe[visivel], luz[visivel]
    cor = (PALETA[classe] * (0.55 + 0.45 * luz)[:, None]).astype(int)
    ordem = np.argsort(tris.mean(1) @ eixo_z)
    plano = tris[ordem] @ np.c_[eixo_x, eixo_y]
    cor = cor[ordem]
    todos = np.concatenate([p.v for p in pecas]) @ np.c_[eixo_x, eixo_y]
    x0, y0 = todos.min(0)
    x1, y1 = todos.max(0)
    margem = 0.06 * max(x1 - x0, y1 - y0, 1)
    x0, y0, x1, y1 = x0 - margem, y0 - margem, x1 + margem, y1 + margem
    escala = min(largura / (x1 - x0), (altura - 30) / (y1 - y0))
    dx = (largura - (x1 - x0) * escala) / 2

    def tela(p):
        return dx + (p[..., 0] - x0) * escala, 30 + (y1 - p[..., 1]) * escala

    imagem = Image.new("RGB", (largura, altura), (40, 40, 48))
    d = ImageDraw.Draw(imagem)
    tx, ty = tela(plano)
    for xs, ys, c in zip(tx.tolist(), ty.tolist(), cor.tolist()):
        d.polygon(list(zip(xs, ys)), fill=tuple(c))
    for i, ponto in enumerate(no_ar, start=1):
        px, py = tela(np.array(ponto["posicao_mm"]) @ np.c_[eixo_x, eixo_y])
        r = 9
        d.ellipse((px - r, py - r, px + r, py + r), outline=(255, 230, 0), width=3)
        d.text((px + r + 2, py), str(i), fill=(255, 230, 0), font=fonte, anchor="lm", stroke_width=2,
               stroke_fill=(0, 0, 0))
    d.text((10, 8), {"frente": "frente", "direita": "lado direito", "baixo": "por baixo", "tras": "trás",
                     "esquerda": "lado esquerdo", "cima": "de cima"}[vista], fill=(230, 230, 230), font=fonte)
    return imagem


def desenhar(pecas: list[Peca], geo: dict, vistas=("frente", "direita", "baixo"), largura: int = 1500) -> bytes:
    try:
        fonte = ImageFont.truetype("arial.ttf", 16)
    except OSError:
        fonte = ImageFont.load_default()
    todos = np.concatenate([p.v for p in pecas])
    larguras_relativas = []  # largura de cada vista para a mesma altura
    for v in vistas:
        plano = todos @ np.c_[VISTAS[v][0], VISTAS[v][1]]
        w, h = plano.max(0) - plano.min(0)
        larguras_relativas.append(float(np.clip(w / max(h, 1e-6), 0.5, 6)))
    altura = int(np.clip(largura / sum(larguras_relativas), 200, 700)) + 40
    larguras = [max(int((altura - 40) * r), 160) for r in larguras_relativas]
    paineis = [_painel(pecas, geo["classes"], v, w, altura, geo["no_ar"], fonte) for v, w in zip(vistas, larguras)]
    legenda_h = 34
    final = Image.new("RGB", (max(sum(larguras), 900), altura + legenda_h), (30, 30, 36))
    x = 0
    for p, w in zip(paineis, larguras):
        final.paste(p, (x, 0))
        x += w
    d = ImageDraw.Draw(final)
    x = 10
    itens = [(VERDE, "na mesa"), (VERMELHO, "precisa de suporte"), (LARANJA, "balanço arriscado"),
             (AZUL, "teto curto (ponte)"), (ROXO, "teto longo"), ((255, 230, 0), "começa no ar")]
    for cor, texto in itens:
        d.rectangle((x, altura + 10, x + 16, altura + 26), fill=cor)
        d.text((x + 22, altura + 18), texto, fill=(230, 230, 230), font=fonte, anchor="lm")
        x += 40 + int(d.textlength(texto, font=fonte))
    return _png(final)


# ---------------------------------------------------------------- entrada


def avaliar(arquivo: str | Path, fatiar_no_slicer: bool = True) -> tuple[bytes, dict]:
    """Avalia o projeto e devolve (png do mapa de riscos, relatório)."""
    arquivo = Path(arquivo)
    pecas, cfg, placas = carregar(arquivo)
    if not pecas:
        raise ValueError("o arquivo não tem nenhum objeto com malha")
    geo = analisar_geometria(pecas, cfg)
    try:
        usados = ler_projeto(arquivo).usados
    except Exception:  # noqa: BLE001 - projeto estranho não impede a avaliação da forma
        usados = []
    fat = fatiar(arquivo, placas, cfg) if fatiar_no_slicer else {"fatiado": False, "motivo": "fatiamento pulado"}
    pontos = _regras_geometria(geo, cfg, pecas) + _regras_configuracao(cfg, pecas, usados) + _regras_fatiamento(fat, cfg)
    niveis = [p.nivel for p in pontos]
    if "problema" in niveis:
        veredito = "provavelmente falha ou sai com defeito sem ajustes"
    elif "atencao" in niveis:
        veredito = "deve imprimir, com pontos de atenção"
    else:
        veredito = "deve imprimir bem"
    png = desenhar(pecas, geo)
    ordem = {"problema": 0, "atencao": 1, "ok": 2, "info": 3}
    relatorio = {
        "arquivo": str(arquivo),
        "veredito": veredito,
        "pontos": [p.__dict__ for p in sorted(pontos, key=lambda p: ordem[p.nivel])],
        "pecas": geo["pecas"],
        "comeca_no_ar": [{"numero": i, **p} for i, p in enumerate(geo["no_ar"], start=1)],
        "regioes": [r for r in geo["regioes"] if r["tipo"] != "teto"][:20],
        "fatiamento": {k: v for k, v in fat.items() if k != "mensagens_do_slicer"},
        "configuracoes": {k: cfg.get(k) for k in (
            "layer_height", "wall_loops", "top_shell_layers", "bottom_shell_layers", "sparse_infill_density",
            "sparse_infill_pattern", "enable_support", "support_type", "support_threshold_angle",
            "support_on_build_plate_only", "brim_type", "filament_type", "nozzle_temperature", "curr_bed_type")
            if k in cfg},
        "limites": "A avaliação aponta riscos pela forma da peça e pelo que o slicer calcula; não vê "
                   "umidade do filamento, nivelamento da mesa nem calibração.",
    }
    return png, relatorio
