"""Servidor MCP: deixa o Claude inspecionar, planejar e converter 3MF para a Kobra X e outras Anycubic com ACE."""

from __future__ import annotations

import json
from pathlib import Path

from mcp.server.mcpserver import Image, MCPServer

from . import ace as modulo_ace
from . import avaliacao
from . import ilhas, purga
from . import marcas as marcas_mod
from .conversor import converter, planejar
from .projeto import ler_projeto
from .verificar import verificar

mcp = MCPServer(
    "conversor-3mf-kobra-x",
    instructions=(
        "Converte projetos 3MF feitos para impressoras Bambu Lab (MakerWorld) para a Anycubic Kobra X "
        "(ou outra Anycubic com ACE: Kobra 3, S1, 4, conforme o molde; nelas é experimental, então avise "
        "o usuário para conferir no slicer antes de imprimir) com ACE, ou para qualquer impressora do "
        "OrcaSlicer (experimental: molde salvo no OrcaSlicer), colocando cada cor do modelo no slot do ACE onde aquele carretel está. "
        "Fluxo: ver_ace para saber os carretéis carregados; planejar_conversao para mostrar ao usuário "
        "em qual slot cada cor vai sair; se alguma cor ficar 'ruim', pergunte se ele quer trocar o carretel "
        "(alterar_slot) ou forçar outro slot (mapa); só então converter_3mf. Converter nunca sobrescreve "
        "o original. "
        "Quando o usuário trocar carretéis, o jeito mais rápido é ele sincronizar o ACE no Anycubic Slicer "
        "Next (ou acertar os filamentos no OrcaSlicer, se o molde for de lá), fechar o slicer e você "
        "chamar ler_ace_do_slicer. "
        "Para saber se um arquivo vai imprimir bem (suporte, base, paredes, preenchimento), chame "
        "avaliar_impressao e mostre o mapa: explique os pontos de problema e de atenção com a sugestão de "
        "cada um, em linguagem simples, e deixe claro que é uma estimativa. "
        "Para recolorir partes de um modelo (ex.: 'folhas em verde'), use mapa_de_ilhas: ele devolve uma "
        "imagem com o número de cada região contínua de mesma cor (ilha). Olhe a imagem, escolha os números "
        "(use regiao para dar zoom se estiverem amontoados, e outra vista se a parte não aparecer de cima), "
        "confira tamanho/altura na lista e chame repintar_ilhas. Mostre a prévia ao usuário. "
        "Para pintar algo que não existe na malha (texto, logos, olhos, pintas), use pintar_marcas: "
        "ache as coordenadas com mapa_de_ilhas na vista certa e confira o resultado com previa_pintura "
        "(com regiao para zoom) antes de entregar. Texto com menos de ~2 mm de altura não imprime bem "
        "com bico 0,4. "
        "Purga (filamento descartado em cada troca de cor): se o usuário disser que uma cor manchou "
        "depois de outra (ex.: 'o branco saiu acinzentado depois do preto'), chame ajustar_purga com "
        "de=cor anterior, para=cor que manchou, mudanca='mais', e depois aplicar_purga no arquivo. "
        "Se ele quiser economizar filamento, use nivel_purga('economia') ou ajuste pares com 'menos'. "
        "A conversão já usa a calibração salva. "
        "Na primeira vez, se ver_ace disser que não há molde, peça ao usuário para sincronizar o ACE no "
        "Anycubic Slicer Next (ou escolher a impressora e os filamentos no OrcaSlicer), salvar um projeto e informar o caminho para definir_molde_ace. "
        "Responda no idioma do usuário."
    ),
)


def _mapa(mapa: dict[str, int] | None) -> dict[int, int]:
    return {int(k): int(v) for k, v in (mapa or {}).items()}


@mcp.tool()
def ver_ace() -> dict:
    """Mostra os slots do ACE (cor, tipo e nome de cada carretel) e de qual projeto o molde foi tirado."""
    return modulo_ace.carregar().resumo()


@mcp.tool()
def definir_molde_ace(projeto_3mf: str) -> dict:
    """Usa um projeto salvo pelo Anycubic Slicer Next (ACE sincronizado) ou pelo OrcaSlicer como molde.

    Isso define impressora, perfis de filamento e a ordem real dos carretéis. Use quando o
    usuário trocar o tipo de material de algum slot ou na primeira configuração.
    """
    return modulo_ace.definir_molde(projeto_3mf).resumo()


@mcp.tool()
def alterar_slot_ace(slot: int, cor: str | None = None, tipo: str | None = None, nome: str | None = None) -> dict:
    """Atualiza um slot do ACE depois que o usuário troca o carretel.

    cor em hexadecimal (#RRGGBB); tipo precisa existir em algum slot do molde (ex.: PLA, PETG).
    """
    return modulo_ace.alterar_slot(slot, cor, tipo, nome).resumo()


@mcp.tool()
def ler_ace_do_slicer(conf: str | None = None) -> dict:
    """Atualiza os slots copiando a barra lateral do slicer do molde (Anycubic Slicer Next ou OrcaSlicer).

    O usuário sincroniza o ACE no slicer e fecha o programa (é ao fechar que a lista é gravada).
    Só cor e tipo mudam; se aparecer um material que o molde não tem, peça um projeto salvo
    para definir_molde_ace. Mostre 'mudancas' e 'slicer_salvou_em' ao usuário.
    conf: caminho do AnycubicSlicerNext.conf (ou OrcaSlicer.conf), se não for o padrão.
    """
    return modulo_ace.ler_do_slicer(conf)


@mcp.tool()
def avaliar_impressao(arquivo: str, fatiar: bool = True) -> list[Image | str]:
    """Avalia se o projeto vai imprimir bem, antes de mandar para a impressora.

    Olha a forma da peça (balanços que pedem suporte, pontos que começam no ar, pontes longas,
    contato com a mesa, malha com furos), as configurações (paredes, topo, fundo, preenchimento,
    suporte, mistura de materiais) e, com fatiar=True, fatia no Anycubic Slicer Next (ou no OrcaSlicer, para
    moldes do Orca e originais da Bambu) pela linha de comando para ler tempo, peso, suporte gerado e partes finas (leva de segundos a 1 minuto).
    Devolve um mapa (vermelho = precisa de suporte, laranja = balanço arriscado, roxo = ponte
    longa, círculo amarelo = começa no ar, verde = encosta na mesa) e o relatório com veredito e
    pontos (problema, atencao, ok, info), cada um com uma sugestão.
    """
    png, relatorio = avaliacao.avaliar(arquivo, fatiar)
    return [Image(data=png, format="png"), json.dumps(relatorio, ensure_ascii=False)]


@mcp.tool()
def listar_3mf(pasta: str) -> list[dict]:
    """Lista os arquivos .3mf de uma pasta com tamanho e data, do mais novo para o mais antigo."""
    arquivos = sorted(Path(pasta).glob("*.3mf"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [{"arquivo": str(p), "tamanho_mb": round(p.stat().st_size / 1e6, 1)} for p in arquivos]


@mcp.tool()
def inspecionar_3mf(arquivo: str) -> dict:
    """Mostra impressora original, placas e cada filamento do projeto: cor, tipo e onde é usado."""
    return ler_projeto(arquivo).resumo()


@mcp.tool()
def planejar_conversao(arquivo: str, mapa: dict[str, int] | None = None) -> dict:
    """Mostra em qual slot do ACE cada cor do modelo vai sair, sem gravar nada.

    mapa força slots: {"numero do filamento no modelo": slot do ACE}, ex.: {"1": 3, "2": 1}.
    Filamentos fora do mapa são escolhidos automaticamente pela cor mais parecida.
    """
    return planejar(ler_projeto(arquivo), modulo_ace.carregar(), _mapa(mapa)).resumo()


@mcp.tool()
def converter_3mf(arquivo: str, mapa: dict[str, int] | None = None, saida: str | None = None) -> dict:
    """Grava o projeto convertido para a impressora do molde (padrão: <nome>_KobraX.3mf, ou o nome da impressora, ao lado do original) e confere no slicer.

    mapa funciona como em planejar_conversao. Nunca sobrescreve arquivos existentes.
    """
    resultado = converter(arquivo, saida, _mapa(mapa))
    dados = resultado.resumo()
    dados["verificacao"] = verificar(resultado.destino)
    return dados


@mcp.tool()
def mapa_de_ilhas(
    arquivo: str,
    vista: str = "cima",
    objeto: str | None = None,
    regiao: list[float] | None = None,
    numeros: bool = True,
) -> list[Image | str]:
    """Desenha o objeto com as cores reais e o número de cada ilha (região contínua de mesma cor).

    vista: cima, baixo, frente, tras, esquerda ou direita (também em inglês: top, bottom,
    front, back, left, right; ou espanhol: arriba, abajo, frente, atras, izquierda, derecha).
    objeto: id do objeto (padrão: o maior; a resposta lista os outros).
    regiao: zoom [x0, y0, x1, y1] em mm nas coordenadas da vista (as mesmas de centro_mm na
    vista de cima: x e y; nas vistas laterais o eixo vertical é z).
    numeros=False desenha só a prévia, sem números.
    Devolve a imagem e a lista das ilhas rotuladas (slot, cor, tamanho, centro, altura do topo).
    """
    png, info = ilhas.mapa_de_ilhas(arquivo, objeto, vista, regiao, rotulos=numeros)
    return [Image(data=png, format="png"), json.dumps(info, ensure_ascii=False)]


@mcp.tool()
def repintar_ilhas(
    arquivo: str,
    mudancas: dict[str, int],
    objeto: str | None = None,
    saida: str | None = None,
) -> list[Image | str]:
    """Grava um 3MF novo com as ilhas escolhidas em outro slot e devolve uma prévia.

    mudancas: {"número da ilha": slot}, ex.: {"32": 4, "3": 3}. Use os números de mapa_de_ilhas
    do mesmo arquivo e objeto. Ilha inteira muda (topo e laterais); em triângulos com várias
    cores só a parte da cor da ilha muda. Padrão de saída: <nome>_repintado.3mf; nunca sobrescreve.
    """
    resultado = ilhas.repintar_ilhas(arquivo, {int(k): v for k, v in mudancas.items()}, objeto, saida)
    resultado["verificacao"] = verificar(resultado["arquivo_repintado"])
    png, _ = ilhas.mapa_de_ilhas(resultado["arquivo_repintado"], resultado["objeto"], "cima", rotulos=False)
    return [Image(data=png, format="png"), json.dumps(resultado, ensure_ascii=False)]


@mcp.tool()
def pintar_marcas(
    arquivo: str,
    marcas: list[dict],
    slot: int | None = None,
    vista: str = "frente",
    objeto: str | None = None,
    saida: str | None = None,
) -> list[Image | str]:
    """Pinta texto, círculos e retângulos no modelo, como um carimbo projetado numa vista.

    marcas: lista de {"tipo": "texto"|"circulo"|"retangulo", "centro": [h, v] em mm nas
    coordenadas da vista (as de regiao em mapa_de_ilhas), e conforme o tipo "texto" +
    "altura_mm" (aceita japonês etc.; "fonte" opcional), "diametro_mm" ou "tamanho_mm": [l, a].
    Opcionais por marca: "vista", "slot", "rotacao" (graus). slot/vista do chamado valem para
    as marcas sem os seus. Pinta só a superfície mais próxima de quem olha. Para o outro lado
    do modelo use a vista oposta (frente/tras): nela o eixo horizontal é invertido.
    Padrão de saída: <nome>_marcas.3mf; nunca sobrescreve. Devolve uma prévia da vista.
    """
    resultado = marcas_mod.pintar_marcas(arquivo, marcas, slot, vista, objeto, saida)
    resultado["verificacao"] = verificar(resultado["arquivo_com_marcas"])
    png = marcas_mod.previa_marcas(resultado["arquivo_com_marcas"], vista, resultado["objeto"])
    return [Image(data=png, format="png"), json.dumps(resultado, ensure_ascii=False)]


@mcp.tool()
def previa_pintura(arquivo: str, vista: str = "frente", objeto: str | None = None,
                   regiao: list[float] | None = None) -> Image:
    """Desenha o objeto com a pintura fina (subdividida) de verdade, para conferir texto e marcas."""
    return Image(data=marcas_mod.previa_marcas(arquivo, vista, objeto, regiao), format="png")


def _cores_ace() -> list[str]:
    return [s.cor for s in modulo_ace.carregar().slots]


@mcp.tool()
def ver_purga() -> dict:
    """Mostra quanto filamento cada troca de cor do ACE purga (mm³ e gramas) e os ajustes salvos."""
    return purga.relatorio(_cores_ace())


@mcp.tool()
def ajustar_purga(de: str, para: str, mudanca: str = "mais") -> dict:
    """Calibra a purga de uma troca de cor e guarda para as próximas conversões.

    de/para: número do slot do ACE ("2") ou cor (#RRGGBB). de = cor que estava no bico,
    para = cor que entra (a que saiu manchada). mudanca: "mais" (+20%), "menos" (-20%) ou
    um fator (ex.: "1.5"). Para valer num arquivo já convertido, chame aplicar_purga depois.
    """
    resultado = purga.ajustar_par(de, para, mudanca, _cores_ace())
    return resultado | {"tabela": purga.relatorio(_cores_ace())["trocas"]}


@mcp.tool()
def nivel_purga(nivel: str) -> dict:
    """Fator geral de purga: economia (0,85), normal (1,0), caprichado (1,25) ou um número."""
    return {"fator_geral": purga.definir_nivel(nivel)}


@mcp.tool()
def aprender_purga(pastas_ou_arquivos: list[str]) -> dict:
    """Aprende a purga que o Anycubic Slicer Next calculou em projetos salvos por ele (pastas ou .3mf)."""
    return {"pares_aprendidos": purga.aprender(pastas_ou_arquivos)}


@mcp.tool()
def aplicar_purga(arquivo: str, saida: str | None = None) -> dict:
    """Grava uma cópia do projeto (<nome>_purga.3mf) com a tabela de purga recalculada para as
    cores dele, usando a calibração salva. Nunca sobrescreve."""
    return purga.aplicar_em_arquivo(arquivo, saida)


@mcp.tool()
def verificar_3mf(arquivo: str) -> dict:
    """Abre o arquivo no Anycubic Slicer Next pela linha de comando e confere impressora, cores e pintura."""
    return verificar(arquivo)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
