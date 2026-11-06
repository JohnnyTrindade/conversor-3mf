"""Pintura de marcas (texto, círculos, retângulos) projetadas sobre o modelo.

Cada marca é desenhada num plano de vista (as mesmas de mapa_de_ilhas: cima, frente...)
e projetada na superfície mais próxima do observador, como um carimbo. Os triângulos
atingidos são subdivididos como faz o pincel do slicer, até o contorno ficar fino.

Subdivisão (TriangleSelector do PrusaSlicer/OrcaSlicer/Bambu Studio), com 3 lados
divididos e lado especial 0: filhos (v0, m01, m20), (m01, v1, m12), (m12, v2, m20) e
(m01, m12, m20); na string, os filhos vão do último para o primeiro.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import cores, pintura
from .idiomas import vista_interna
from .ilhas import VISTAS, _escolher, _png, carregar_objetos, gravar_pinturas, nome_livre

__all__ = ["pintar_marcas", "previa_marcas"]

PX_MM = 20  # resolução do carimbo: 0,05 mm por pixel
ARESTA_MIN = 0.08  # mm: abaixo disso o triângulo vira folha
PROFUNDIDADE_MAX = 9
MARGEM_PX = 2 * PX_MM  # 2 mm de borda vazia em volta de cada carimbo
TOLERANCIA = 0.35  # mm: o quanto atrás da superfície mais próxima ainda conta como visível
FONTES = ["YuGothB.ttc", "meiryob.ttc", "msgothic.ttc", "arialbd.ttf", "DejaVuSans-Bold.ttf"]


@dataclass
class Carimbo:
    vista: str
    slot: int
    x0: float  # canto esquerdo (mm, eixo horizontal da vista)
    y1: float  # topo (mm, eixo vertical da vista)
    mascara: np.ndarray  # bool (linhas = de cima para baixo)
    profundidade: np.ndarray | None = None  # maior = mais perto; -inf = nada

    @property
    def eixos(self):
        return VISTAS[self.vista]

    def pixels(self, p: np.ndarray) -> np.ndarray:
        ex, ey, _ = self.eixos
        return np.c_[(p @ ex - self.x0) * PX_MM, (self.y1 - p @ ey) * PX_MM]

    def caixa(self) -> tuple[float, float, float, float]:
        h, w = self.mascara.shape
        return self.x0, self.y1 - h / PX_MM, self.x0 + w / PX_MM, self.y1


def _fonte(nome: str | None, tamanho: int) -> ImageFont.FreeTypeFont:
    for candidato in ([nome] if nome else []) + FONTES:
        try:
            return ImageFont.truetype(candidato, tamanho)
        except OSError:
            continue
    raise ValueError("nenhuma fonte encontrada; informe 'fonte' com o caminho de um .ttf")


def _desenho(marca: dict) -> np.ndarray:
    """Máscara bool da marca, em PX_MM pixels por mm, sem margem."""
    tipo = marca.get("tipo", "texto")
    if tipo == "texto":
        texto = str(marca["texto"])
        altura = float(marca.get("altura_mm", 5))
        fonte = _fonte(marca.get("fonte"), 400)
        caixa = fonte.getbbox(texto)
        img = Image.new("L", (caixa[2] - caixa[0] + 20, caixa[3] - caixa[1] + 20), 0)
        ImageDraw.Draw(img).text((10 - caixa[0], 10 - caixa[1]), texto, font=fonte, fill=255)
        img = img.crop(img.getbbox())
        alvo_h = max(int(round(altura * PX_MM)), 2)
        alvo_w = max(int(round(img.width * alvo_h / img.height * float(marca.get("largura", 1.0)))), 2)
        img = img.resize((alvo_w, alvo_h), Image.LANCZOS)
    elif tipo in ("imagem", "image", "logo"):
        # partes escuras da imagem viram tinta (ou as claras, com "inverter")
        img = Image.open(marca["arquivo"]).convert("L")
        escuro = np.array(img) < int(marca.get("limiar", 128))
        if marca.get("inverter"):
            escuro = ~escuro
        img = Image.fromarray((escuro * 255).astype(np.uint8))
        caixa = img.getbbox()
        if caixa is None:
            raise ValueError(f"a imagem {marca['arquivo']} não tem partes para pintar")
        img = img.crop(caixa)
        if "largura_mm" in marca:
            alvo_w = max(int(round(float(marca["largura_mm"]) * PX_MM)), 2)
            alvo_h = max(int(round(img.height * alvo_w / img.width)), 2)
        else:
            alvo_h = max(int(round(float(marca.get("altura_mm", 5)) * PX_MM)), 2)
            alvo_w = max(int(round(img.width * alvo_h / img.height)), 2)
        img = img.resize((alvo_w, alvo_h), Image.LANCZOS)
    elif tipo in ("circulo", "círculo", "circle"):
        d = max(int(round(float(marca.get("diametro_mm", 2)) * PX_MM)), 2)
        img = Image.new("L", (d, d), 0)
        ImageDraw.Draw(img).ellipse((0, 0, d - 1, d - 1), fill=255)
    elif tipo in ("retangulo", "retângulo", "rectangle", "quadrado"):
        w, h = marca.get("tamanho_mm", [2, 2])
        img = Image.new("L", (max(int(round(w * PX_MM)), 2), max(int(round(h * PX_MM)), 2)), 255)
    else:
        raise ValueError(f"tipo de marca desconhecido: {tipo} (use texto, circulo ou retangulo)")
    rotacao = float(marca.get("rotacao", 0))
    if rotacao:
        img = img.rotate(rotacao, resample=Image.BICUBIC, expand=True)
    return np.array(img) >= 128


def _carimbo(marca: dict, vista_padrao: str, slot_padrao: int | None) -> Carimbo:
    vista = vista_interna(marca.get("vista", vista_padrao))
    if vista is None:
        raise ValueError(f"vista inválida em {marca}")
    slot = marca.get("slot", slot_padrao)
    if slot is None:
        raise ValueError(f"informe o slot da marca {marca}")
    if "centro" not in marca:
        raise ValueError(f"a marca {marca} precisa de 'centro' [horizontal, vertical] em mm")
    mascara = np.pad(_desenho(marca), MARGEM_PX)  # borda vazia em volta do desenho
    h, w = mascara.shape
    cx, cy = (float(c) for c in marca["centro"])
    return Carimbo(vista, int(slot), cx - w / PX_MM / 2, cy + h / PX_MM / 2, mascara)


def _rasterizar_profundidade(carimbo: Carimbo, tris: np.ndarray) -> None:
    """Profundidade da superfície mais próxima em cada pixel do carimbo."""
    h, w = carimbo.mascara.shape
    prof = np.full((h, w), -np.inf)
    _, _, ez = carimbo.eixos
    px = carimbo.pixels(tris.reshape(-1, 3)).reshape(-1, 3, 2)
    z = tris @ ez
    for (a, b, c), (za, zb, zc) in zip(px, z):
        xmin, xmax = int(np.floor(min(a[0], b[0], c[0]))), int(np.ceil(max(a[0], b[0], c[0])))
        ymin, ymax = int(np.floor(min(a[1], b[1], c[1]))), int(np.ceil(max(a[1], b[1], c[1])))
        xmin, ymin, xmax, ymax = max(xmin, 0), max(ymin, 0), min(xmax, w - 1), min(ymax, h - 1)
        if xmin > xmax or ymin > ymax:
            continue
        gx, gy = np.meshgrid(np.arange(xmin, xmax + 1) + 0.5, np.arange(ymin, ymax + 1) + 0.5)
        l0, l1, l2, dentro = _baricentricas(a, b, c, gx, gy)
        if not dentro.any():
            continue
        zz = np.where(dentro, l0 * za + l1 * zb + l2 * zc, -np.inf)
        bloco = prof[ymin:ymax + 1, xmin:xmax + 1]
        np.maximum(bloco, zz, out=bloco)
    carimbo.profundidade = prof


def _baricentricas(a, b, c, gx, gy):
    det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
    if abs(det) < 1e-12:
        vazio = np.zeros_like(gx, dtype=bool)
        return gx * 0, gx * 0, gx * 0, vazio
    l0 = ((b[1] - c[1]) * (gx - c[0]) + (c[0] - b[0]) * (gy - c[1])) / det
    l1 = ((c[1] - a[1]) * (gx - c[0]) + (a[0] - c[0]) * (gy - c[1])) / det
    l2 = 1 - l0 - l1
    eps = -1e-9
    return l0, l1, l2, (l0 >= eps) & (l1 >= eps) & (l2 >= eps)


def _cobertura(carimbo: Carimbo, p: np.ndarray) -> float:
    """Fração da parte visível do triângulo p (3x3, mm) que cai dentro do desenho."""
    h, w = carimbo.mascara.shape
    px = carimbo.pixels(p)
    _, _, ez = carimbo.eixos
    z = p @ ez
    a, b, c = px
    xmin, xmax = int(np.floor(px[:, 0].min())), int(np.ceil(px[:, 0].max()))
    ymin, ymax = int(np.floor(px[:, 1].min())), int(np.ceil(px[:, 1].max()))
    if xmax < 0 or ymax < 0 or xmin > w - 1 or ymin > h - 1:
        return 0.0
    xmin, ymin, xmax, ymax = max(xmin, 0), max(ymin, 0), min(xmax, w - 1), min(ymax, h - 1)
    gx, gy = np.meshgrid(np.arange(xmin, xmax + 1) + 0.5, np.arange(ymin, ymax + 1) + 0.5)
    l0, l1, l2, dentro = _baricentricas(a, b, c, gx, gy)
    if not dentro.any():
        # triângulo menor que um pixel: usa o pixel do centro
        cx, cy = px.mean(0)
        ix, iy = int(cx), int(cy)
        if not (0 <= ix < w and 0 <= iy < h):
            return 0.0
        visivel = z.mean() >= carimbo.profundidade[iy, ix] - TOLERANCIA
        return float(visivel and carimbo.mascara[iy, ix])
    zz = l0 * z[0] + l1 * z[1] + l2 * z[2]
    prof = carimbo.profundidade[ymin:ymax + 1, xmin:xmax + 1]
    masc = carimbo.mascara[ymin:ymax + 1, xmin:xmax + 1]
    visivel = dentro & (zz >= prof - TOLERANCIA)
    # a parte do triângulo fora do carimbo também conta (como não pintada)
    area = abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2
    total = max(int(dentro.sum()), int(area))
    return float((visivel & masc).sum()) / total


def _arvore(p: np.ndarray, carimbos: list[Carimbo], nivel: int = 0) -> list:
    """Nós de pintura do triângulo p para os carimbos dados (estado 0 = cor da peça)."""
    cob = [(c.slot, _cobertura(c, p)) for c in carimbos]
    if all(v == 0 for _, v in cob):
        return [("folha", 0)]
    cheios = [s for s, v in cob if v >= 1]
    parciais = [v for _, v in cob if 0 < v < 1]
    if cheios and not parciais:
        return [("folha", cheios[-1])]
    aresta = max(np.linalg.norm(p[0] - p[1]), np.linalg.norm(p[1] - p[2]), np.linalg.norm(p[2] - p[0]))
    if aresta <= ARESTA_MIN or nivel >= PROFUNDIDADE_MAX:
        slot, v = max(cob, key=lambda sv: sv[1])
        return [("folha", slot if v >= 0.5 else 0)]
    v0, v1, v2 = p
    m01, m12, m20 = (v0 + v1) / 2, (v1 + v2) / 2, (v2 + v0) / 2
    filhos = [np.array(f) for f in ((v0, m01, m20), (m01, v1, m12), (m12, v2, m20), (m01, m12, m20))]
    sub = [_arvore(f, carimbos, nivel + 1) for f in filhos]
    if all(len(s) == 1 for s in sub) and len({s[0] for s in sub}) == 1:
        return sub[0]
    nos: list = [("divisao", 0b0011)]  # 3 lados divididos, lado especial 0
    for s in reversed(sub):
        nos += s
    return nos


def folhas(p: np.ndarray, texto: str, base: int) -> list[tuple[np.ndarray, int]]:
    """Triângulos-folha (geometria, filamento) de uma pintura. Só sabe desenhar divisões
    em 3 lados; outras divisões viram um triângulo só, com o filamento predominante."""
    nos = pintura.decodificar(texto)
    pos = 0
    saida: list[tuple[np.ndarray, int]] = []

    def visitar(tri: np.ndarray) -> bool:
        nonlocal pos
        tipo, valor = nos[pos]
        pos += 1
        if tipo == "folha":
            saida.append((tri, valor or base))
            return True
        lados, especial = valor & 0b11, valor >> 2
        if lados != 3:
            return False
        r = [tri[(especial + k) % 3] for k in range(3)]
        m01, m12, m20 = (r[0] + r[1]) / 2, (r[1] + r[2]) / 2, (r[2] + r[0]) / 2
        filhos = [(r[0], m01, m20), (m01, r[1], m12), (m12, r[2], m20), (m01, m12, m20)]
        for f in reversed(filhos):
            if not visitar(np.array(f)):
                return False
        return True

    if not visitar(p):
        estados = pintura.estados(texto)
        dominante = max(estados.items(), key=lambda kv: kv[1])[0]
        return [(p, dominante or base)]
    return saida


def pintar_marcas(caminho: str | Path, marcas: list[dict], slot: int | None = None,
                  vista: str = "frente", objeto: str | None = None,
                  saida: str | Path | None = None) -> dict:
    """Grava <nome>_marcas.3mf com as marcas pintadas. Nunca sobrescreve."""
    caminho = Path(caminho)
    objetos, cores_slots = carregar_objetos(caminho)
    alvo = _escolher(objetos, objeto)
    carimbos = [_carimbo(m, vista, slot) for m in marcas]
    for c in carimbos:
        if not 1 <= c.slot <= len(cores_slots):
            raise ValueError(f"slot {c.slot} não existe (o projeto tem {len(cores_slots)})")
    saida = Path(saida) if saida else nome_livre(caminho, "marcas")
    if saida.exists():
        raise ValueError(f"{saida} já existe; escolha outro nome")

    trocas: dict[tuple[str, str], dict[int, str]] = {}
    resumo = Counter()
    pulados = 0
    # triângulos de todas as malhas, para a profundidade
    todos = np.concatenate([m.v[m.t] for m in alvo.malhas])
    por_carimbo: list[list[tuple[int, int]]] = []
    for c in carimbos:
        x0, y0, x1, y1 = c.caixa()
        ex, ey, ez = c.eixos
        normal = np.cross(todos[:, 1] - todos[:, 0], todos[:, 2] - todos[:, 0])
        normal /= np.linalg.norm(normal, axis=1)[:, None] + 1e-12
        hx, hy = todos @ ex, todos @ ey
        perto = (hx.max(1) >= x0) & (hx.min(1) <= x1) & (hy.max(1) >= y0) & (hy.min(1) <= y1)
        _rasterizar_profundidade(c, todos[perto & (normal @ ez > 0)])
        lista = []
        inicio = 0
        for im, m in enumerate(alvo.malhas):
            fim = inicio + len(m.t)
            frente = (normal[inicio:fim] @ ez > 0.1) & perto[inicio:fim]
            lista += [(im, int(i)) for i in np.nonzero(frente)[0]]
            inicio = fim
        por_carimbo.append(lista)

    alvos: dict[tuple[int, int], list[Carimbo]] = {}
    for c, lista in zip(carimbos, por_carimbo):
        for chave in lista:
            alvos.setdefault(chave, []).append(c)
    for (im, i), lista in alvos.items():
        m = alvo.malhas[im]
        if m.pinturas[i]:
            if any(_cobertura(c, m.v[m.t[i]]) > 0 for c in lista):
                pulados += 1  # já pintado: não mexe
            continue
        nos = _arvore(m.v[m.t[i]].astype(float), lista)
        if nos == [("folha", 0)]:
            continue
        trocas.setdefault((m.arquivo, m.id), {})[i] = pintura.codificar(nos)
        for tipo, valor in nos:
            if tipo == "folha" and valor:
                resumo[valor] += 1
    if not trocas:
        raise ValueError("nenhuma marca caiu na superfície; confira centro e vista com mapa_de_ilhas")
    gravar_pinturas(caminho, saida, trocas)
    return {
        "arquivo_com_marcas": str(saida),
        "objeto": alvo.id,
        "triangulos_pintados": sum(len(t) for t in trocas.values()),
        "pedacos_por_slot": {f"slot {s} ({cores.nome_da_cor(cores_slots[s - 1])})": n for s, n in sorted(resumo.items())},
        "triangulos_ja_pintados_mantidos": pulados,
    }


def previa_marcas(caminho: str | Path, vista: str = "frente", objeto: str | None = None,
                  regiao: list[float] | None = None, largura: int = 1600) -> bytes:
    """Desenha o objeto com a pintura subdividida de verdade (não só a cor predominante)."""
    interna = vista_interna(vista)
    if interna is None:
        raise ValueError(f"vista deve ser uma de {list(VISTAS)}")
    ex, ey, ez = VISTAS[interna]
    objetos, cores_slots = carregar_objetos(caminho)
    alvo = _escolher(objetos, objeto)
    paleta = [cores.rgb(c) for c in cores_slots]
    tris, slots = [], []
    for m in alvo.malhas:
        p = m.v[m.t]
        normal = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        visivel = normal @ ez > 0
        for i in np.nonzero(visivel)[0]:
            if m.subdividido[i]:
                for f, s in folhas(p[i], m.pinturas[i], m.base):
                    tris.append(f)
                    slots.append(s)
            else:
                tris.append(p[i])
                slots.append(int(m.estado[i]))
    tri = np.array(tris)
    slot = np.array(slots)
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normal /= np.linalg.norm(normal, axis=1)[:, None] + 1e-12
    luz = np.clip(normal @ ez, 0, 1)
    ordem = np.argsort(tri.mean(1) @ ez)
    plano = tri[ordem] @ np.c_[ex, ey]
    slot, luz = slot[ordem], luz[ordem]
    if regiao:
        x0, y0, x1, y1 = regiao
    else:
        x0, y0 = plano.reshape(-1, 2).min(0)
        x1, y1 = plano.reshape(-1, 2).max(0)
    escala = largura / (x1 - x0)
    altura = max(int((y1 - y0) * escala), 1)
    img = Image.new("RGB", (largura, altura), (58, 58, 68))
    d = ImageDraw.Draw(img)
    for pts, s, l in zip(plano.tolist(), slot.tolist(), luz.tolist()):
        cor = paleta[s - 1] if 0 < s <= len(paleta) else (128, 128, 128)
        cor = tuple(int(k * (0.55 + 0.45 * l)) for k in cor)
        d.polygon([((x - x0) * escala, (y1 - y) * escala) for x, y in pts], fill=cor)
    return _png(img)
