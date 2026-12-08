"""Monta a versão web do conversor3mf: um arquivo HTML só, que roda no navegador.

uso: python web/build.py [saida.html]   (padrão: web/dist/index.html)

As chaves de filamento vêm do pacote Python, para as duas versões usarem a mesma lista.
"""
import json
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent))
from conversor3mf.ace import chaves_de_filamento_base  # noqa: E402


def montar(saida: Path) -> Path:
    html = (AQUI / "src" / "app.html").read_text(encoding="utf8")
    nucleo = (AQUI / "src" / "nucleo.js").read_text(encoding="utf8")
    assert "</script" not in nucleo
    html = html.replace("/*NUCLEO*/", nucleo, 1).replace("/*CHAVES*/[]", json.dumps(chaves_de_filamento_base()), 1)
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.write_text(html, encoding="utf8")
    return saida


if __name__ == "__main__":
    saida = montar(Path(sys.argv[1]) if len(sys.argv) > 1 else AQUI / "dist" / "index.html")
    print(f"{saida} ({saida.stat().st_size // 1024} KB)")
