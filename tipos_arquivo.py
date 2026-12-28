"""
tipos_arquivo.py — o que é mídia (abre no app padrão) e o que é qualquer outro arquivo baixado da internet
(só é mostrado na pasta e leva a marca de origem do Windows, como nos navegadores).

A mesma lista existe em stk/Cachalot.Module/Downloads/MediaFiles.cs; um teste confere que são iguais.
"""

import os
from urllib.parse import urlsplit

EXTS_MIDIA = frozenset({
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".flv", ".ts", ".m2ts", ".mpg", ".mpeg", ".wmv", ".3gp", ".ogv",
    ".mp3", ".m4a", ".m4b", ".opus", ".ogg", ".oga", ".wav", ".flac", ".aac", ".wma", ".aiff", ".aif", ".mka", ".weba",
    ".jpg", ".jpeg", ".jfif", ".png", ".gif", ".webp", ".avif", ".heic", ".bmp", ".tif", ".tiff", ".pdf", ".epub",
})


def e_midia(caminho: str) -> bool:
    return os.path.splitext(caminho or "")[1].lower() in EXTS_MIDIA


def _url_de_origem(url: str) -> str:
    """Só esquema, servidor e caminho: usuário, senha, query e fragmento ficam de fora."""
    try:
        p = urlsplit(url or "")
        if p.scheme not in ("http", "https") or not p.hostname:
            return ""
        host = f"[{p.hostname}]" if ":" in p.hostname else p.hostname
        porta = f":{p.port}" if p.port else ""
    except ValueError:
        return ""
    limpa = f"{p.scheme}://{host}{porta}{p.path}"
    return "".join(c for c in limpa if c.isprintable())


def marcar_origem(caminho: str, url: str, nome_final: str = "") -> None:
    """
    Grava o fluxo Zone.Identifier (zona da internet) em arquivos que não são mídia. `nome_final`: o nome que o
    arquivo ainda vai receber (o fluxo acompanha a renomeação). Nunca falha: FAT e exFAT não têm fluxos.
    """
    if os.name != "nt" or not caminho or e_midia(nome_final or caminho) or not os.path.isfile(caminho):
        return
    origem = _url_de_origem(url)
    try:
        with open(caminho + ":Zone.Identifier", "w", encoding="utf-8", newline="\r\n") as f:
            f.write("[ZoneTransfer]\nZoneId=3\n" + (f"HostUrl={origem}\n" if origem else ""))
    except (OSError, ValueError):
        pass
