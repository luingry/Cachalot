"""
sessao.py — quem pode falar com o servidor (servidor.py).

Cada início do servidor tem um token novo e a conexão só é aceita com ele, antes de qualquer estado ser enviado:
- Hospedado (módulo do SwissTechKnife): o módulo cria o token, passa por variável de ambiente e o devolve no
  cabeçalho X-Cachalot-Token. Sem token o servidor não abre a porta.
- Avulso (iniciar.bat, controlador.py): o servidor cria o token e grava vdget_sessao.js ao lado do index.html. A
  página aberta como arquivo lê esse script; a do controlador.py pede o token a ele.

Além do token: Host precisa ser este PC na porta certa e o Origin, quando existe, precisa ser o da interface.
"""

import hmac
import json
import os
import re
import secrets
from urllib.parse import parse_qs, urlsplit

CABECALHO = "X-Cachalot-Token"
ARQUIVO = "vdget_sessao.js"
PORTA_PAINEL = 8764
_TAMANHO_MINIMO = 32
_HOSTS_LOCAIS = ("localhost", "127.0.0.1", "[::1]")


def novo_token() -> str:
    return secrets.token_hex(32)


def token_valido(token: str) -> bool:
    return len(token or "") >= _TAMANHO_MINIMO


def host_local(host: str, porta: int, extras: tuple[str, ...] = ()) -> bool:
    """`Host:` deste PC, com a porta exata."""
    return (host or "").strip().lower() in {f"{h}:{porta}" for h in (*_HOSTS_LOCAIS, *extras)}


def origens_do_painel(porta: int = PORTA_PAINEL) -> frozenset[str]:
    return frozenset({f"http://127.0.0.1:{porta}", f"http://localhost:{porta}"})


# O navegador manda "file://" ou "null" quando a página é um arquivo aberto do disco.
_ORIGENS_AVULSO = frozenset({"file://", "null"}) | origens_do_painel()


class Porteiro:
    def __init__(self, token: str, porta: int, hospedado: bool, host: str = ""):
        self._token = token
        self._porta = porta
        self._hospedado = hospedado
        self._extras = (host.lower(),) if host else ()

    def aceita(self, caminho: str, cabecalhos) -> bool:
        """`cabecalhos`: o Headers do websockets (get_all devolve todos os valores do nome)."""
        hosts = cabecalhos.get_all("Host")
        if len(hosts) != 1 or not host_local(hosts[0], self._porta, self._extras):
            return False
        origens = cabecalhos.get_all("Origin")
        if self._hospedado:
            if origens:  # o módulo nunca manda Origin; quem manda é navegador
                return False
            tokens = cabecalhos.get_all(CABECALHO)
        else:
            if any(o not in _ORIGENS_AVULSO for o in origens):
                return False
            tokens = parse_qs(urlsplit(caminho).query).get("token", [])
        return (len(tokens) == 1 and token_valido(self._token)
                and hmac.compare_digest(tokens[0].encode("utf-8", "replace"), self._token.encode("utf-8")))


# ── Versão avulsa: vdget_sessao.js ────────────────────────────────────────────
def _grafias(caminho_index: str) -> list[list[str]]:
    """Cada caractere do caminho do index.html com todas as formas que ele pode ter em location.pathname."""
    p = os.path.abspath(caminho_index).replace("\\", "/")
    if p.startswith("//"):  # \\servidor\pasta → file://servidor/pasta: o servidor fica no host
        p = "/" + p[2:].partition("/")[2]
    elif not p.startswith("/"):
        p = "/" + p
    formas = []
    for c in p:
        opcoes = {c}
        for v in {c, c.lower(), c.upper()}:
            codificado = "".join(f"%{b:02X}" for b in v.encode("utf-8", "surrogatepass"))
            opcoes.update((v, codificado, codificado.lower()))
        formas.append(sorted(opcoes, key=len, reverse=True))
    return formas


def script_da_sessao(token: str, caminho_index: str) -> str:
    """
    O token só é entregue ao próprio index.html: o script compara location.pathname com o caminho dele. Use só
    operadores da linguagem aqui dentro, nenhuma função global nem método.
    """
    return (
        "// Gerado pelo servidor.py a cada início. Não compartilhe nem versione.\n"
        "(function () {\n"
        f"  var e = {json.dumps(_grafias(caminho_index))};\n"
        "  var p = location.pathname, i = 0;\n"
        "  for (var k = 0; k < e.length; k++) {\n"
        "    var achou = false;\n"
        "    for (var j = 0; j < e[k].length && !achou; j++) {\n"
        "      var f = e[k][j], n = 0;\n"
        "      while (n < f.length && p[i + n] === f[n]) n++;\n"
        "      if (n === f.length) { i += n; achou = true; }\n"
        "    }\n"
        "    if (!achou) return;\n"
        "  }\n"
        f"  if (i === p.length && location.protocol === 'file:') window.VDGET_TOKEN = {json.dumps(token)};\n"
        "})();\n"
    )


def gravar(pasta: str, token: str) -> None:
    destino = os.path.join(pasta, ARQUIVO)
    with open(destino + ".tmp", "w", encoding="utf-8") as f:
        f.write(script_da_sessao(token, os.path.join(pasta, "index.html")))
    os.replace(destino + ".tmp", destino)


def ler(pasta: str) -> str:
    """Token do servidor avulso em execução, ou "" (controlador.py)."""
    try:
        with open(os.path.join(pasta, ARQUIVO), encoding="utf-8") as f:
            m = re.search(r'VDGET_TOKEN = "([0-9a-f]+)"', f.read())
    except OSError:
        return ""
    return m.group(1) if m else ""
