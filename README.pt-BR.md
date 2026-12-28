<p align="center">
  <img src="assets/brand/cachalot-256.png" alt="Ícone do Cachalot: um cachalote azul com uma seta amarela de download entrando pelo respiradouro" width="112" height="112" />
</p>

<h1 align="center">Cachalot</h1>

<p align="center">
  <strong>Cole um link, receba o arquivo.</strong><br />
  Vídeos, músicas, fotos, galerias inteiras e torrents de mais de 1.800 sites, numa fila que se vira sozinha.
</p>

<p align="center">
  <a href="https://github.com/luingry/Cachalot/releases/latest"><img src="https://img.shields.io/github/v/release/luingry/Cachalot?style=flat-square&label=release&color=F2C14E" alt="Última versão" /></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?style=flat-square&logo=windows&logoColor=white" alt="Windows 10 | 11" />
  <img src="https://img.shields.io/badge/SwissTechKnife-m%C3%B3dulo-E8743C?style=flat-square" alt="Módulo do SwissTechKnife" />
  <img src="https://img.shields.io/badge/Chrome-extens%C3%A3o-4285F4?style=flat-square&logo=googlechrome&logoColor=white" alt="Extensão do Chrome" />
  <img src="https://img.shields.io/badge/idioma-Portugu%C3%AAs-555?style=flat-square" alt="Português" />
</p>

<p align="center">
  <a href="#começando"><b>⬇ Instalar</b></a>
  &nbsp;·&nbsp;
  <a href="#como-usar">Como usar</a>
  &nbsp;·&nbsp;
  <a href="#extensão-do-navegador">Extensão do navegador</a>
  &nbsp;·&nbsp;
  <a href="#para-desenvolvedores">Para desenvolvedores</a>
  &nbsp;·&nbsp;
  <a href="README.md">Read in English</a>
</p>

<p align="center">
  <img src="assets/screenshot.png" alt="Página do Cachalot com downloads em andamento e concluídos" width="820" />
</p>

## Por quê

Cada site esconde o download de um jeito: o YouTube quer um programa, o Instagram outro, a galeria do DeviantArt um terceiro, e o torrent mais um. O Cachalot junta tudo num lugar só. Você cola o link e ele descobre sozinho de onde é, qual o melhor jeito de baixar e o que fazer se o site resistir.

- **Um campo para tudo.** Links de vídeo, playlists, perfis, galerias, arquivos diretos, magnets ou só o nome de uma música.
- **Escolha a qualidade.** Vídeo de 4K a 360p, ou só o áudio (original, M4A, MP3, Opus, FLAC, WAV).
- **Fila que se vira.** Vários downloads ao mesmo tempo, sem irritar os sites, com novas tentativas automáticas quando algo falha.
- **Pausar é pausar.** Retomar continua de onde parou, até depois de fechar o SwissTechKnife.
- **Do navegador, com um clique.** A extensão manda a página, um link ou um vídeo detectado direto para a fila.
- **Local e privado.** Tudo roda no seu PC; seus cookies e arquivos não saem dele.

> O nome é um trocadilho: o cachalote (*cachalot*) engole o oceano, e o Cachalot *cache a lot*, guarda muito. Antes se chamava **VDGET**.

## Começando

1. Instale o [SwissTechKnife](https://github.com/luingry/SwissTechKnife/releases/latest).
2. No SwissTechKnife, abra **Módulos** → **Cachalot** → **Instalar**.
3. Clique em **Cachalot** na barra lateral, cole um link e pressione **Baixar**. Na primeira vez, o Cachalot busca sozinho o que precisa (cerca de 40 MB, um ou dois minutos).

Recomendado: instale o **FFmpeg** (`winget install Gyan.FFmpeg`) para juntar vídeo e áudio, converter formatos e embutir capa e legendas.

## O que ele baixa

| De onde | Exemplos |
|---|---|
| Sites de vídeo e música | YouTube, Vimeo, SoundCloud, Twitch, Facebook, Bilibili, Kick e mais de 1.800 outros |
| Redes sociais | X, Reddit, Instagram, TikTok, Pinterest, Bluesky, Threads, Douyin: fotos, carrosséis e vídeos |
| Playlists, canais e perfis | Cada item vira um download, na pasta da playlist |
| Galerias de imagem | DeviantArt, Pixiv, ArtStation, Imgur, Tumblr, perfis do X, subreddits e mais de 250 sites |
| Arquivos diretos | `.zip`, `.iso`, `.mp4`, `.pdf`…, com várias conexões e retomada |
| Torrents | Links magnet e arquivos `.torrent` |
| Players escondidos | Páginas que tocam vídeo sem expor o arquivo |
| Só o nome | “artista - música” busca no YouTube e baixa o primeiro resultado |

## Como usar

| Você quer… | Faça assim |
|---|---|
| Baixar alguma coisa | Cole o link (ou vários, um por linha) e clique em **Baixar** |
| Baixar só o áudio | Troque para **Áudio** e escolha o formato ao lado |
| Mandar um arquivo de links ou um torrent | Arraste o `.txt` ou o `.torrent` para a página |
| Aproveitar um link que você copiou | Ao voltar para a página, ele aparece pronto para adicionar |
| Trocar a pasta de destino | Escolha ao lado do campo; as 10 últimas ficam lembradas |
| Pausar, retomar ou cancelar | Use os botões de cada item, ou os de todos de uma vez |
| Baixar de qualquer lugar | Copie um link e pressione **Ctrl+Alt+D** (ligue o atalho nas configurações) |
| Ter sempre o mesmo formato de áudio em um site | **Configurações** → **Formato do áudio por site** |
| Baixar só um pedaço de um vídeo | Na extensão do navegador, clique no ícone de filme do vídeo, escolha o início e o fim e clique em **Baixar trecho** |
| Cortar uma música em trechos | Abra o [modo transiente](#modo-transiente) |
| Acompanhar um canal | **Configurações** → **Canais seguidos**: avisa ou já baixa o que for novo |

## Configurações

Ficam na aba **Configurações** do Cachalot no SwissTechKnife:

- **Arquivos:** nome dos arquivos, separar por plataforma, não baixar de novo, regras por site (pasta e formato).
- **Playlists:** inteira ou com limite, em pasta própria.
- **Extras:** metadados e capa embutidos, `.nfo` para Kodi/Jellyfin, capítulos, lives desde o começo, legendas, SponsorBlock.
- **Rede:** downloads simultâneos, conexões por download, novas tentativas, limite de velocidade, proxy.
- **Login nos sites:** cookies por site (pela extensão ou um `cookies.txt`) ou do seu navegador; dá para desligar os cookies de vez ou só em alguns sites.
- **Sistema:** não deixar o PC dormir durante downloads, atalho global, link copiado.

## Extensão do navegador

A extensão para Chrome, Edge e Brave manda para o Cachalot a página atual, um link (botão direito) ou um vídeo detectado na página, com os cookies do site para conteúdo que exige login (se eles são usados é escolha do Cachalot, em **Configurações** → **Login e cookies**). Pelo popup você acompanha o download e, quando termina, abre a pasta do arquivo. No SoundCloud, um botão no próprio player baixa a música que está tocando.

Para instalar: **Cachalot** → **Configurações** → **Extensão do navegador** → **Instalar no Chrome…**. O assistente guia a instalação e o pareamento. Detalhes em [extension/README.md](extension/README.md).

### Modo transiente

Feito para quem produz ou remixa. O Cachalot analisa a música, mostra a forma de onda e a divide em trechos alinhados às batidas. Ouça, ajuste os cortes e salve só os trechos que quiser.

- Abre no popup da extensão, a partir de uma música da página.
- Também funciona com um arquivo de áudio ou vídeo do seu PC: use o botão ao lado de **Abrir o Cachalot**, no popup, ou o da área de novo download, na página do Cachalot. O arquivo não é copiado nem alterado.

## Privacidade

- Tudo roda no seu computador. O Cachalot só fala com os sites de onde você pede para baixar e com as fontes das ferramentas que usa.
- A extensão conversa apenas com o Cachalot no próprio PC (`127.0.0.1`), e só depois de pareada com o código das configurações.
- Os cookies que você envia ficam guardados localmente e são usados só nos sites deles. Em **Login e cookies** você desliga todos ou os de um site: aí eles nem são guardados, e nenhum download desse site usa cookies (nem os importados, nem os do navegador).

## Bom saber

- O Cachalot traz o próprio Python, e o `yt-dlp` é atualizado sozinho, uma vez por dia. Se você já tem um Python com o `yt-dlp`, ele continua sendo usado. O gallery-dl e o suporte a torrents são instalados no primeiro uso.
- Sem o FFmpeg, os downloads saem no formato que o site entrega.
- Ter o Deno ou o Node instalado melhora os formatos disponíveis no YouTube.
- Se o YouTube pedir para “confirmar que você não é um robô”, o Cachalot tenta de novo com os cookies do site ou do seu navegador.
- Algo deu errado? **Salvar diagnóstico**, no fim das configurações, reúne em um arquivo de texto o que aconteceu nos últimos minutos, para você enviar a quem estiver ajudando.

## Requisitos

Windows 10 ou 11, [SwissTechKnife](https://github.com/luingry/SwissTechKnife) e internet no primeiro uso.

## Para desenvolvedores

```powershell
powershell -File stk/scripts/build.ps1          # build + testes + pacote do módulo
py -3 -m unittest discover -s tests             # testes do backend Python
```

- [Arquitetura, build, releases e variáveis](docs/DEVELOPMENT.md)
- Problemas conhecidos e soluções: [ERRORS.md](ERRORS.md)
