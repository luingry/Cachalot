"""Quem pode falar com o servidor e o que ele aceita de fora. Sem rede: só 127.0.0.1, portas livres e pastas temporárias."""

import http.client
import http.server
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

RAIZ = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, RAIZ)

import controlador  # noqa: E402
import dependencias  # noqa: E402
import direto  # noqa: E402
import opcoes_ytdlp  # noqa: E402
import servidor  # noqa: E402
import sessao  # noqa: E402
import sniffer  # noqa: E402
import tipos_arquivo  # noqa: E402

TOKEN = "0123456789abcdef" * 4
NODE = shutil.which("node")


def ler(*partes) -> str:
    with open(os.path.join(RAIZ, *partes), encoding="utf-8-sig") as f:
        return f.read()


def porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ServidorReal:
    """servidor.py num processo próprio, com dados e downloads numa pasta temporária."""

    def __init__(self, hospedado: bool, token: str | None = None, programa: str = ""):
        self.pasta = tempfile.mkdtemp(prefix="cachalot-teste-")
        self.codigo = os.path.join(self.pasta, "app com espaço")
        os.makedirs(self.codigo)
        for nome in os.listdir(RAIZ):
            if nome.endswith(".py") or nome == "index.html":
                shutil.copy(os.path.join(RAIZ, nome), self.codigo)
        self.downloads = os.path.join(self.pasta, "baixados")
        os.makedirs(self.downloads)
        self.porta = porta_livre()
        env = {k: v for k, v in os.environ.items() if not k.startswith("VDGET_")}
        env.update(VDGET_HOST="127.0.0.1" if hospedado else "localhost", VDGET_PORT=str(self.porta), VDGET_DATA=self.pasta,
                   VDGET_DOWNLOADS=self.downloads, VDGET_AUTO_UPDATE="0", VDGET_SNIFFER="0", VDGET_IDLE_SECONDS="0",
                   VDGET_HOSTED="1" if hospedado else "0", PIP_NO_INDEX="1")
        if token is not None:
            env["VDGET_TOKEN"] = token
        alvo = ["-c", programa] if programa else [os.path.join(self.codigo, "servidor.py")]
        self.log = open(os.path.join(self.pasta, "saida.log"), "w+b")
        self.processo = subprocess.Popen([sys.executable, "-B", "-u", "-X", "utf8", *alvo], cwd=self.codigo, env=env,
                                         stdout=self.log, stderr=subprocess.STDOUT,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def esperar_porta(self):
        fim = time.monotonic() + 60
        while time.monotonic() < fim:
            if self.processo.poll() is not None:
                raise AssertionError("o servidor saiu: " + self.saida())
            try:
                socket.create_connection(("127.0.0.1", self.porta), 1).close()
                return self
            except OSError:
                time.sleep(0.1)
        raise AssertionError("o servidor não abriu a porta: " + self.saida())

    def saida(self) -> str:
        with open(self.log.name, encoding="utf-8", errors="replace") as f:
            return f.read()

    def aperto(self, caminho="/", host=None, **cabecalhos) -> tuple[int, bytes]:
        """Status da resposta ao pedido de WebSocket e o que veio depois dela."""
        linhas = [f"GET {caminho} HTTP/1.1", f"Host: {host or f'127.0.0.1:{self.porta}'}", "Upgrade: websocket", "Connection: Upgrade",
                  "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==", "Sec-WebSocket-Version: 13"]
        linhas += [f"{k.replace('_', '-')}: {v}" for k, v in cabecalhos.items()]
        with socket.create_connection(("127.0.0.1", self.porta), 10) as s:
            s.sendall(("\r\n".join(linhas) + "\r\n\r\n").encode())
            s.settimeout(1.5)
            dados = b""
            try:
                while bloco := s.recv(65536):
                    dados += bloco
            except (TimeoutError, ConnectionError):
                pass
        return int(dados.split(b" ", 2)[1]), dados

    def fechar(self):
        if self.processo.poll() is None:
            self.processo.kill()
        self.processo.wait(10)
        self.log.close()
        shutil.rmtree(self.pasta, ignore_errors=True)


class _Arquivos(http.server.BaseHTTPRequestHandler):
    CORPO = b"conteudo de teste " * 200

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(self.CORPO)))
        self.end_headers()
        self.wfile.write(self.CORPO)

    do_HEAD = do_GET

    def log_message(self, *a):
        pass


def baixar_por(ws, pasta: str) -> str:
    """Pede um arquivo de um servidor local pela conexão `ws` e devolve o caminho salvo."""
    site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Arquivos)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    try:
        ws.send(json.dumps({"acao": "adicionar", "urls": [f"http://127.0.0.1:{site.server_address[1]}/pacote.zip?chave=abc"], "destino": pasta}))
        fim = time.monotonic() + 40
        while time.monotonic() < fim:
            d = json.loads(ws.recv(timeout=40)).get("download") or {}
            if d.get("status") == "erro":
                raise AssertionError(d.get("erro"))
            if d.get("status") == "concluido":
                return d["arquivo"]
        raise AssertionError("o download não terminou")
    finally:
        site.shutdown()
        site.server_close()


class ConexaoHospedada(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = ServidorReal(True, TOKEN)
        cls.addClassCleanup(cls.s.fechar)
        cls.s.esperar_porta()

    def recusado(self, *a, **k):
        status, dados = self.s.aperto(*a, **k)
        self.assertEqual(status, 403)
        self.assertNotIn(b"estado_inicial", dados)

    def test_recusas(self):
        self.recusado()
        self.recusado(X_Cachalot_Token="f" * 64)
        self.recusado(X_Cachalot_Token=TOKEN[:-1])
        self.recusado(f"/?token={TOKEN}")  # no módulo, só pelo cabeçalho
        for origem in ("https://exemplo.com", "null", "file://", "http://127.0.0.1:8764"):
            self.recusado(X_Cachalot_Token=TOKEN, Origin=origem)
        for host in ("exemplo.com", f"exemplo.com:{self.s.porta}", "127.0.0.1", f"127.0.0.1:{self.s.porta + 1}"):
            self.recusado(host=host, X_Cachalot_Token=TOKEN)

    def test_cliente_certo(self):
        from websockets.sync.client import connect
        with connect(f"ws://127.0.0.1:{self.s.porta}/", additional_headers={"X-Cachalot-Token": TOKEN}, max_size=None) as ws:
            self.assertEqual(json.loads(ws.recv(timeout=30))["tipo"], "estado_inicial")
            arquivo = baixar_por(ws, self.s.downloads)
        with open(arquivo, "rb") as f:
            self.assertEqual(f.read(), _Arquivos.CORPO)
        if os.name == "nt":
            with open(arquivo + ":Zone.Identifier", encoding="utf-8") as f:
                marca = f.read()
            self.assertIn("ZoneId=3", marca)
            self.assertRegex(marca, r"HostUrl=http://127\.0\.0\.1:\d+/pacote\.zip\n")
        self.assertNotIn(TOKEN, self.s.saida())


class ConexaoAvulsa(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = ServidorReal(False)
        cls.addClassCleanup(cls.s.fechar)
        cls.s.esperar_porta()
        fim = time.monotonic() + 10
        while not sessao.ler(cls.s.codigo) and time.monotonic() < fim:
            time.sleep(0.05)
        cls.token = sessao.ler(cls.s.codigo)

    def test_recusas(self):
        certo = f"/?token={self.token}"
        for caminho, host, origem in (
                ("/", None, "file://"), ("/", None, "null"), ("/", None, "https://exemplo.com"), ("/", None, None),
                ("/?token=" + "f" * 64, None, "null"), (certo, None, "https://exemplo.com"),
                (certo, None, "http://localhost:3000"), (certo, f"exemplo.com:{self.s.porta}", "null")):
            with self.subTest(caminho=caminho[:9], host=host, origem=origem):
                status, dados = self.s.aperto(caminho, host, **({"Origin": origem} if origem else {}))
                self.assertEqual(status, 403)
                self.assertNotIn(b"estado_inicial", dados)

    def test_pagina_do_disco_e_do_painel(self):
        self.assertTrue(sessao.token_valido(self.token))
        for origem in ("file://", "null", "http://127.0.0.1:8764", "http://localhost:8764"):
            status, dados = self.s.aperto(f"/?token={self.token}", f"localhost:{self.s.porta}", Origin=origem)
            self.assertEqual(status, 101)
            self.assertIn(b"estado_inicial", dados)
        self.assertNotIn(self.token, self.s.saida())

    def test_segundo_servidor_nao_troca_o_token(self):
        env = {**os.environ, "VDGET_PORT": str(self.s.porta), "VDGET_HOST": "localhost", "VDGET_AUTO_UPDATE": "0", "VDGET_SNIFFER": "0",
               "VDGET_HOSTED": "0", "VDGET_DATA": self.s.pasta}
        r = subprocess.run([sys.executable, "-B", os.path.join(self.s.codigo, "servidor.py")], env=env, capture_output=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(sessao.ler(self.s.codigo), self.token)


class InicioDoServidor(unittest.TestCase):
    def test_hospedado_sem_token_nao_abre(self):
        for token in (None, "", "curto"):
            s = ServidorReal(True, token)
            try:
                self.assertNotEqual(s.processo.wait(60), 0)
                self.assertIn("sem token", s.saida())
            finally:
                s.fechar()

    def test_subprocessos_nao_herdam_o_token(self):
        s = ServidorReal(True, TOKEN, "import os, subprocess, sys, servidor\n"
                                      "assert servidor._TOKEN_DO_MODULO\n"
                                      "r = subprocess.run([sys.executable, '-c', 'import os; print(os.environ.get(\"VDGET_TOKEN\"))'],"
                                      " capture_output=True, text=True)\nprint('filho:', r.stdout.strip())")
        try:
            self.assertEqual(s.processo.wait(60), 0, s.saida())
            self.assertIn("filho: None", s.saida())
        finally:
            s.fechar()

    def test_websockets_antigo(self):
        """Sem websockets.asyncio (< 13), a mesma regra vale pela API antiga."""
        try:
            import websockets.legacy.server  # noqa: F401
        except ImportError:
            self.skipTest("esta versão do websockets não tem mais a API antiga")
        s = ServidorReal(True, TOKEN, "import asyncio, sys, warnings; warnings.simplefilter('ignore')\n"
                                      "import websockets, websockets.legacy.server as antigo\n"
                                      "sys.modules['websockets.asyncio.server'] = None\n"
                                      "import servidor\n"
                                      "servidor.websockets = type('W', (), {'serve': antigo.serve, 'exceptions': websockets.exceptions})\n"
                                      "asyncio.run(servidor.main())")
        try:
            s.esperar_porta()
            self.assertEqual(s.aperto()[0], 403)
            self.assertEqual(s.aperto(X_Cachalot_Token=TOKEN, Origin="null")[0], 403)
            status, dados = s.aperto(X_Cachalot_Token=TOKEN)
            self.assertEqual(status, 101)
            self.assertIn(b"estado_inicial", dados)
        finally:
            s.fechar()


@unittest.skipUnless(NODE, "sem node")
class PaginaAvulsa(unittest.TestCase):
    def node(self, codigo: str, dados) -> object:
        r = subprocess.run([NODE, "-e", codigo, json.dumps(dados)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def token_em(self, index: str, protocolo: str, *caminhos: str) -> list:
        return self.node("""
            const [script, protocolo, caminhos] = JSON.parse(process.argv[1]);
            console.log(JSON.stringify(caminhos.map(pathname => {
              const window = {};
              new Function('window', 'location', script)(window, { pathname, protocol: protocolo });
              return window.VDGET_TOKEN || '';
            })));""", [sessao.script_da_sessao(TOKEN, index), protocolo, caminhos])

    @unittest.skipUnless(os.name == "nt", "caminhos do Windows")
    def test_token_so_para_o_index_deste_servidor(self):
        index = r"D:\Meus Vídeos\100% (vd)\index.html"
        certos = ["/D:/Meus%20V%C3%ADdeos/100%25%20(vd)/index.html", "/d:/meus%20v%c3%addeos/100%25%20%28vd%29/INDEX.html",
                  "/D:/Meus Vídeos/100% (vd)/index.html"]
        self.assertEqual(self.token_em(index, "file:", *certos), [TOKEN] * len(certos))
        errados = ["/D:/Meus%20V%C3%ADdeos/100%25%20(vd)/downloads/index.html", "/D:/Meus%20V%C3%ADdeos/100%25%20(vd)/pagina.html",
                   "/D:/Meus%20V%C3%ADdeos/100%25%20(vd)/index.html2", "/D:/Meus%20V%C3%ADdeos/", "", "/"]
        self.assertEqual(self.token_em(index, "file:", *errados), [""] * len(errados))
        self.assertEqual(self.token_em(index, "https:", certos[0]), [""])
        self.assertEqual(self.token_em(r"\\nas\vd\index.html", "file:", "/vd/index.html"), [TOKEN])

    def test_cartao_escapa_o_que_vem_do_servidor(self):
        pagina = ler("index.html")
        script = pagina[pagina.index("<script>") + 8:pagina.rindex("</script>")]
        funcoes = "\n".join(re.search(rf"^function {n}\(.*?^}}", script, re.S | re.M).group(0) for n in ("pctBarra", "buildCardHTML", "escHtml"))
        veneno = "<img src=x>\"'"
        html = self.node("const ICON_THUMB = {}, ICON_THUMB_FALLBACK = '', ICON_FOLDER_BTN = '', ICON_PLAY_BTN = '', ICON_X_BTN = '';\n" + funcoes + """
            const v = JSON.parse(process.argv[1]);
            const base = Object.fromEntries(['id','url','titulo','velocidade','baixado','total','eta','erro','fim','arquivo','thumb'].map(k => [k, v]));
            console.log(JSON.stringify(['baixando','analisando','erro','concluido', v].map(status => buildCardHTML({ ...base, status, progresso: v })).join('')));""", veneno)
        self.assertNotIn("<img src=x>", html)
        self.assertNotIn("\"'", html)
        self.assertIn("&lt;img src=x&gt;", html)


class Painel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = controlador.ThreadingHTTPServer(("127.0.0.1", 0), controlador.Handler)
        cls.porta = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.httpd.server_close)
        cls.addClassCleanup(cls.httpd.shutdown)

    def pedir(self, metodo, caminho, host=None, origem=None):
        c = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=10)
        cab = {"Host": host or f"127.0.0.1:{self.porta}", **({"Origin": origem} if origem else {})}
        with mock.patch.object(controlador.Handler, "log_message"), mock.patch.object(controlador, "api_start", return_value={"ok": True}) as ligar, \
                mock.patch.object(sessao, "ler", return_value=TOKEN):
            c.request(metodo, caminho, headers=cab)
            r = c.getresponse()
            corpo = r.read().decode("utf-8")
        c.close()
        self.assertIsNone(r.getheader("Access-Control-Allow-Origin"))
        return r.status, corpo, ligar.called

    def test_pagina_do_painel(self):
        propria = f"http://127.0.0.1:{self.porta}"
        self.assertEqual(self.pedir("GET", "/")[0], 200)
        self.assertEqual(json.loads(self.pedir("GET", "/api/sessao", f"localhost:{self.porta}")[1]), {"token": TOKEN})
        self.assertEqual(self.pedir("POST", "/api/start", origem=propria)[::2], (200, True))

    def test_recusas(self):
        for origem in (None, "null", "https://exemplo.com", "file://"):
            self.assertEqual(self.pedir("POST", "/api/start", origem=origem)[::2], (403, False), origem)
        for host in ("exemplo.com", f"exemplo.com:{self.porta}", "127.0.0.1:1"):
            status, corpo, _ = self.pedir("GET", "/api/sessao", host=host)
            self.assertEqual(status, 403)
            self.assertNotIn(TOKEN, corpo)
        self.assertEqual(self.pedir("GET", "/api/status", origem="https://exemplo.com")[0], 403)
        self.assertEqual(self.pedir("OPTIONS", "/api/start", origem="https://exemplo.com")[0], 501)


class AbrirArquivo(unittest.TestCase):
    def abrir(self, nome: str, conhecido: bool) -> str:
        import asyncio
        platform.system()  # guarda o resultado: a primeira chamada pode abrir um subprocesso, trocado abaixo
        with tempfile.TemporaryDirectory() as pasta:
            caminho = os.path.join(pasta, nome)
            open(caminho, "wb").close()
            feitos = []
            conhecidos = {"d1": {"id": "d1", "arquivo": caminho, "status": "concluido"}} if conhecido else {}
            with mock.patch.dict(servidor.downloads, conhecidos, clear=True), \
                    mock.patch.object(servidor.os, "startfile", create=True, side_effect=lambda c: feitos.append("abriu")), \
                    mock.patch.object(servidor.subprocess, "Popen", side_effect=lambda a, **k: feitos.append(a[0])), \
                    mock.patch.object(servidor.subprocess, "run", side_effect=lambda a, **k: feitos.append(a[0])):
                asyncio.run(servidor.tratar(None, {"acao": "abrir_arquivo", "id": "d1", "arquivo": caminho}))
            return feitos[0] if feitos else ""

    @unittest.skipUnless(os.name == "nt", "Explorer")
    def test_so_midia_abre(self):
        for conhecido in (True, False):
            self.assertEqual(self.abrir("filme.MP4", conhecido), "abriu")
            for nome in ("programa.exe", "atalho.lnk", "script.bat", "pagina.html", "pacote.zip", "sem_extensao"):
                self.assertEqual(self.abrir(nome, conhecido), "explorer", nome)

    def test_mesma_lista_no_modulo(self):
        cs = ler("stk", "Cachalot.Module", "Downloads", "MediaFiles.cs")
        bloco = cs[cs.index("Extensions = "):cs.index("};")]
        self.assertEqual(set(re.findall(r'"(\.\w+)"', bloco)), set(tipos_arquivo.EXTS_MIDIA))


class Ffmpeg(unittest.TestCase):
    def setUp(self):
        self.pasta = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.pasta, True)
        self.addCleanup(dependencias.definir_ffmpeg, "")
        for n in ("ffmpeg.exe", "ffmpeg-8.0.exe", "outro.exe", "ffmpeg.bat"):
            open(os.path.join(self.pasta, n), "wb").close()

    @unittest.skipUnless(os.name == "nt", "nomes do Windows")
    def test_so_o_ffmpeg(self):
        for certo in ("ffmpeg.exe", "ffmpeg-8.0.exe"):
            dependencias.definir_ffmpeg(os.path.join(self.pasta, certo))
            self.assertEqual(dependencias.ffmpeg(), os.path.join(self.pasta, certo))
        dependencias.definir_ffmpeg(self.pasta)
        self.assertEqual(dependencias.ffmpeg(), os.path.join(self.pasta, "ffmpeg.exe"))
        for errado in ("outro.exe", "ffmpeg.bat"):
            dependencias.definir_ffmpeg(os.path.join(self.pasta, errado))
            self.assertNotIn(self.pasta, dependencias.ffmpeg())

    def test_so_das_configuracoes_do_modulo(self):
        caminho = os.path.join(self.pasta, "ffmpeg.exe")
        with mock.patch.dict(servidor.config), mock.patch.object(dependencias, "definir_ffmpeg") as definir:
            for hospedado, esperado in ((True, caminho), (False, "")):
                with mock.patch.object(servidor, "MODO_HOSPEDADO", hospedado):
                    servidor._aplicar_config({"ffmpeg": caminho})
                definir.assert_called_with(esperado)


class Miniaturas(unittest.TestCase):
    def test_so_web_e_data(self):
        for boa in ("https://a.b/c.jpg", "HTTP://a.b/c", "data:image/png;base64,AA=="):
            self.assertEqual(servidor.thumb_segura(boa), boa)
        self.assertEqual(servidor.thumb_segura("//cdn.a/b.jpg"), "https://cdn.a/b.jpg")
        for ruim in (r"\\host\x.jpg", r"C:\x.jpg", "file:///C:/x.jpg", r"\\?\C:\x.jpg", "javascript:1", "data:text/html,x", "", None):
            self.assertEqual(servidor.thumb_segura(ruim), "")
        self.assertEqual(servidor.melhor_thumbnail({"thumbnail": r"\\host\x.jpg", "thumbnails": [{"url": "https://a/b.jpg"}]}), "https://a/b.jpg")
        self.assertEqual(servidor.melhor_thumbnail({"thumbnails": [{"url": r"\\host\x.jpg"}]}), "")


class Origem(unittest.TestCase):
    def test_url_sem_credenciais_nem_query(self):
        self.assertEqual(tipos_arquivo._url_de_origem("https://eu:senha@site.com:8443/a/b.zip?chave=1#x"), "https://site.com:8443/a/b.zip")
        self.assertEqual(tipos_arquivo._url_de_origem("magnet:?xt=1"), "")
        self.assertEqual(tipos_arquivo._url_de_origem("https://site.com:porta/x"), "")

    @unittest.skipUnless(os.name == "nt", "NTFS")
    def test_marca(self):
        with tempfile.TemporaryDirectory() as pasta:
            for nome, marcado in (("a.zip", True), ("a.exe", True), ("a.mp4", False), ("a.JPG", False)):
                caminho = os.path.join(pasta, nome)
                open(caminho, "wb").close()
                tipos_arquivo.marcar_origem(caminho, "https://site.com/x")
                self.assertEqual(os.path.exists(caminho + ":Zone.Identifier"), marcado, nome)
            with mock.patch("builtins.open", side_effect=OSError):  # FAT/exFAT: o download não pode falhar por isso
                tipos_arquivo.marcar_origem(os.path.join(pasta, "a.zip"), "https://site.com/x")

    @unittest.skipUnless(os.name == "nt", "NTFS")
    def test_arquivos_do_ytdlp(self):
        import asyncio
        with tempfile.TemporaryDirectory() as pasta:
            caminho = os.path.join(pasta, "a.zip")
            url = "https://site.com/video?chave=1"
            ctl = servidor.Controle({})

            async def manifesto():
                await servidor.baixar_ytdlp_de_manifesto("d1", ctl, url, pasta, {}, "a", {})

            async def comum():
                await servidor.baixar_ytdlp("d1", ctl, url, pasta, {"salvar_capa": True})

            dl = {"id": "d1", "titulo": "t", "thumb": "", "status": "baixando"}
            ydl = mock.MagicMock()
            ydl.return_value.__enter__.return_value.extract_info.return_value = {"title": "t"}
            ydl.return_value.__enter__.return_value.process_ie_result.return_value = {"title": "t"}
            with mock.patch.dict(servidor.downloads, {"d1": dl}, clear=True), mock.patch.object(servidor.yt_dlp, "YoutubeDL", ydl), \
                    mock.patch.object(servidor, "url_exige_impersonate_browser", return_value=False), \
                    mock.patch.object(servidor, "_montar_opts", side_effect=lambda *a, **k: ({}, servidor.LogYtdlp())), \
                    mock.patch.object(servidor, "caminho_arquivo_baixado", return_value=caminho):
                for baixar in (manifesto, comum):
                    open(caminho, "wb").close()
                    asyncio.run(baixar())
                    with open(caminho + ":Zone.Identifier", encoding="utf-8") as f:
                        self.assertEqual(f.read(), "[ZoneTransfer]\nZoneId=3\nHostUrl=https://site.com/video\n", baixar.__name__)
                    os.remove(caminho)


class FlagsExtras(unittest.TestCase):
    def test_bloqueadas_em_todas_as_formas(self):
        v = opcoes_ytdlp.flags_extras_validas
        for texto in ("--exec calc", "--exec=calc", "--exec-before calc", "--netrc-c calc", "--plugin-d x", "--ffmpeg-loc x", "--ffmpeg-location=x",
                      "--external-downloader x", "--external-downloader-a x", "--downloader x", "--config-loc x", "--config-location x",
                      "--use-post Exec:exec_cmd=calc", "--print-to-f a b", "--alias a b", "--batch x", "-a x", "-ax", "--load-info x", "-U",
                      "--update-to x", "--js-runtimes node:C:/x.exe", "--js-run=deno:x"):
            self.assertEqual(v(texto + " --embed-chapters"), ["--embed-chapters"], texto)

    def test_inofensivas_continuam(self):
        v = opcoes_ytdlp.flags_extras_validas
        for lista in (["--embed-chapters", "-x"], ["--write-desc"], ["-xk"], ["-fbest"], ["-f", "best", "--no-mtime"], ["--js-runtimes", "node"],
                      ["--match-title", "--exec"], ["--add-headers", "A:b"], ["--replace-in-metadata", "title", "a", "b"], ["--opcao-inexistente"],
                      ["--no-exec"], ["-t", "mp3"], ["--sub-langs=pt,en"]):
            import shlex
            self.assertEqual(v(shlex.join(lista)), lista)
        self.assertEqual(v("-kU -xa lista.txt"), ["-k", "-x"])
        with self.assertRaises(ValueError):
            v('"aberta')


class Pacotes(unittest.TestCase):
    def test_versoes_e_wheels(self):
        for pacote in dependencias.VERSOES:
            comando = dependencias.comando_pip(pacote)
            self.assertEqual(comando[-1], f"{pacote}=={dependencias.VERSOES[pacote]}")
            self.assertEqual(comando[comando.index("--only-binary") + 1], ":all:")
        atualizar = dependencias.comando_pip(dependencias.YTDLP, atualizar=True)
        self.assertIn("-U", atualizar)
        self.assertIn("--only-binary", atualizar)
        self.assertEqual(atualizar[-1], "yt-dlp[default,curl-cffi]")

    def test_mesmas_versoes_no_iniciar_e_no_modulo(self):
        ws = {}
        for py310 in (False, True):
            versao = (3, 10, 0) if py310 else (3, 14, 0)
            r = subprocess.run([sys.executable, "-B", "-c", f"import sys; sys.version_info = {versao}; import dependencias; print(dependencias.VERSOES['websockets'])"],
                               cwd=RAIZ, capture_output=True, text=True, timeout=60)
            ws[py310] = r.stdout.strip()
        bat = ler("iniciar.bat")
        self.assertIn(f"websockets=={ws[False]}; python_version>='3.11'", bat)
        self.assertIn(f"websockets=={ws[True]}; python_version<'3.11'", bat)
        runtime = ler("stk", "Cachalot.Module", "Backend", "PrivateRuntime.cs")
        self.assertIn(f'Websockets = "websockets=={ws[False]}"', runtime)
        for texto in (bat, runtime):
            self.assertNotIn("--prefer-binary", texto)
            self.assertIn("--only-binary :all:", texto)

    def test_todo_motor_vai_no_pacote(self):
        projeto = ler("stk", "Cachalot.Module", "Cachalot.Module.csproj")
        for nome in ("servidor", "sessao", "tipos_arquivo", "dependencias"):
            self.assertIn(f'Link="backend\\{nome}.py"', projeto)


class NavegadorOculto(unittest.TestCase):
    def test_isolamento_e_certificados(self):
        self.assertFalse([a for a in sniffer._ARGS_LANCAMENTO if "IsolateOrigins" in a or "site-per-process" in a or "certificate" in a])
        import asyncio

        class Parou(Exception):
            pass

        for ligado in (False, True):
            contexto = mock.AsyncMock(side_effect=Parou)
            with mock.patch.object(sniffer, "garantir_dependencias", mock.AsyncMock(return_value=True)), \
                    mock.patch.object(sniffer, "_obter_browser", mock.AsyncMock(return_value=mock.Mock(new_context=contexto))), \
                    mock.patch.object(sniffer, "_semaforo_sniff", asyncio.Semaphore(1)), mock.patch("builtins.print"):
                asyncio.run(sniffer.descobrir_manifesto("https://exemplo.com", ignorar_tls=ligado))
            self.assertIs(contexto.call_args.kwargs["ignore_https_errors"], ligado)


if __name__ == "__main__":
    unittest.main()
