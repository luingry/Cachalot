# Desenvolvimento do Cachalot

Arquitetura, build, releases e variáveis do backend. Para usar o Cachalot, veja o [README](../README.md).

## Como ele decide

1. **Reconhece a fonte** (`fontes.py`): plataforma, playlist ou item, arquivo direto (pela extensão ou por um `HEAD` rápido), galeria, torrent ou busca.
2. **Escolhe o motor** e encadeia reservas: extrator nativo → yt-dlp → gallery-dl → navegador invisível. O erro mostrado é o mais útil, em português, com o que fazer (`diagnostico.py`).
3. **Contorna bloqueios** antes de desistir: cookies do site, outro cliente do YouTube, impersonação de navegador (curl_cffi), IPv4 + referer em 403, formato mais simples quando o pedido não existe.
4. **Fila educada**: N downloads ao mesmo tempo, limite e intervalo por site (YouTube, Instagram, TikTok e X: 2; Reddit: 3; outros: 4), novas tentativas com espera crescente só para falhas passageiras.
5. **Pausar é pausar**: retomar continua do ponto (yt-dlp e HTTP segmentado), cancelar apaga só os parciais daquele download. O que estava baixando quando o SwissTechKnife fechou volta pausado.

## Estrutura

| Pasta/arquivo | Papel |
|---|---|
| `servidor.py` | Backend: WebSocket, fila (`Agendador`), motores e reservas |
| `fontes.py`, `nativos.py`, `opcoes_ytdlp.py`, `diagnostico.py` | Reconhecimento, extratores próprios, opções do yt-dlp, erros |
| `direto.py`, `galerias.py`, `torrents.py`, `sniffer.py`, `dependencias.py` | Motores HTTP, gallery-dl, libtorrent, navegador invisível, instalação sob demanda |
| `sessao.py`, `tipos_arquivo.py` | Quem pode conectar no servidor; o que é mídia e a marca de origem dos demais arquivos |
| `transientes.py` | Modo transiente: cache do áudio, PCM para a análise, corte das seções em WAV |
| `stk/Cachalot.Module` | Módulo WPF (.NET Framework 4.8): página, configurações, ponte da extensão, canais, atalho |
| `stk/Cachalot.DevHost` | Roda o módulo fora do host; `--snapshot <pasta>` renderiza a UI |
| `stk/Cachalot.Tests` | Testes C# (`--integration` usa o backend real e a rede) |
| `tests/` | Testes do backend Python (`py -3 -m unittest discover -s tests`) |
| `extension/chrome` | Extensão MV3 ([README](../extension/README.md)) |
| `assets/brand/cachalot-icon.json` | Fonte vetorial do ícone; `stk/scripts/render-icon.ps1` gera PNGs e SVG |

## Cookies

A extensão sempre manda os cookies da página junto com `POST /download`, `POST /cookies` e `POST /transient/prepare`; quem decide se eles valem é o módulo. `Preferences.CookiesEnabled` (chave `cookies_ativos`) desliga tudo e `Preferences.CookiesDisabledSites` (`cookies_sites_off`, domínios registráveis normalizados por `Preferences.NormalizeSite`) desliga por site, em **Configurações › Login e cookies**.

- **Módulo** (`DownloadService.SaveBrowserCookies`): não grava em `cookies/<site>.txt` o que chega de um site desligado (`POST /cookies` responde `count: 0`).
- **Backend** (`servidor.cookies_permitidos`): desligado, `cookies_para` devolve `{}` e o download vai sem nada: nem `cookies/<site>.txt`, nem o arquivo importado, nem `cookies.txt`, nem `--cookies-from-browser` (as reservas do YouTube pulam as estratégias de cookies; o extrator nativo vai sem `Cookie`).
- **Casamento** (igual nos dois lados, `Preferences.CookiesAllowedFor` e `_chaves_site`): o host, cada domínio acima dele e os apelidos do site (`youtu.be`/`youtube-nocookie.com` → `youtube.com`, `x.com` ↔ `twitter.com`). No backend também conta o host do `Referer`/`Origin` capturado pela extensão (link de CDN vindo de uma página desligada).

## Modo transiente

A extensão transforma o cartão de uma mídia na waveform do áudio, cortada nos transientes. Divisão do trabalho:

1. **Ponte** (`POST /transient/prepare|status|pcm|export|open`, `stk/Cachalot.Module/Bridge/TransientBridge.cs`):
   repassa à ação `transiente` do backend (pedido/resposta por `pedido`) e traduz as respostas; caminhos no disco
   nunca chegam à extensão. `pcm` devolve bytes (`application/octet-stream`), lidos só da pasta de dados do módulo.
2. **Backend** (`servidor.py` + `transientes.py`): `preparar` cria um download **oculto** (só áudio, `original`, sem
   sponsorblock nem capa) para `<dados>/transientes/<sha1 do link>`; `_ocultos` impede que ele chegue à interface
   (broadcast, `estado_inicial`, `ja_na_fila`, pausar todos). Pronto, o ffmpeg tira uma cópia mono de 22 050 Hz
   (`analise.pcm`, até 30 min). O cache guarda as 8 faixas mais recentes. `exportar` corta cada seção do arquivo
   original em WAV, FLAC ou MP3 (`formato`; a ponte manda o lembrado em `Preferences.TransientFormat`, vazio = a
   extensão pergunta, e `POST /transient/format` o devolve) (`-ss` antes do `-i`, fade de 3 ms no fim) na pasta de downloads; os fades de cada seção
   viram um `aeval` por amostra com ganho `x^p`, `p = 4^-curva` (a mesma fórmula de `fadeGain` na extensão).
3. **Extensão** (`src/lib/transients.js`, `popup/transient.js`): fluxo espectral multibanda (5 faixas normalizadas
   cada uma, estilo SuperFlux), picos com limiar adaptativo e força relativa, ataque refinado na energia fina,
   BPM por autocorrelação (por FFT, curva suavizada): o metro pela escada binária (¼, ½, 1, 2 e 4× o período se
   repetem) e a oitava em [90, 180) se for tocada (`estimateTempo`); o compasso 1 no primeiro golpe da música (uma
   anacruse bem mais fraca logo antes do drop não conta). `refineTempo` ajusta o BPM por mínimos quadrados na música
   inteira (no grave, tolerância até 20 ms) e `tempoMap` dá a grade: fixa (origem + k × tempo) ou, se a música varia,
   dinâmica (uma reta por 4 compassos). `trackBeats` só lê essa grade e `gridLines` corta em cada linha, então a
   seção tem o tamanho da divisão. Com `detect` (caixa *Transient detection*, sempre desligada ao abrir) o corte
   vai para o ataque do próprio tempo (`cutAt`) e a sensibilidade filtra os candidatos do Auto; sem ela o corte fica
   exatamente na linha. Auto e o recorte pelos transientes (`TRANSIENT_GRID`) quantizam (`quantized` em
   `detectCuts`): blocos de 1 (Auto) ou 4 compassos desde o compasso 1, divididos ao meio enquanto uma marca cai
   dentro, até a unidade de `sliceUnit` (1/16, 1/8 ou um tempo, o primeiro ≥ 150 ms); toda seção tem 2^k unidades e
   começa num múltiplo do próprio tamanho. Avaliação: gêneros sintéticos de `tests/songs.mjs` em `tests/tempo.test.mjs`. Tudo
   recalcula em tempo real. As edições do usuário (divisórias fixadas,
   suprimidas, início/fim, `origin` = início da música marcado pela bandeira) sobrevivem a uma nova detecção.
   `withOrigin` põe o compasso 1 no início marcado: a grade é contada dali e, antes dele, não há cortes.
4. **Arquivo do PC** (botão no topo do popup, ao lado de *Abrir o Cachalot*, e no cartão *Novo download* da página
   do módulo; `stk/Cachalot.Module/Bridge/LocalTransient.cs`): o seletor de arquivos é o diálogo do Windows aberto
   pelo módulo, porque o popup fecha quando perde o foco e o service worker morre com um `fetch` parado por mais de
   30 s. Por isso `POST /transient/pick` responde na hora e o módulo segue sozinho: diálogo (dono invisível e
   topmost quando o pedido veio do navegador), ação `preparar_arquivo` do backend (sem download: só o PCM, em
   `<dados>/transientes/<sha1 de "arquivo:<caminho>|<tamanho>|<data>">`; as seções são cortadas do arquivo do
   usuário, que fica fora do cache) e o Chrome aberto em `http://127.0.0.1:<porta>/transient/editor?id=<job>` (a
   linha de comando do Chrome só aceita URLs web). Essa página da ponte é só um texto; o `tabs.onUpdated` do
   service worker (`src/lib/localtransient.js`) troca a aba por `pages/transient.html?id=<job>`, que monta a mesma
   view com `request: { jobId }` (só `status`, nunca `prepare`). O caminho do arquivo nunca chega à extensão. Se o
   Cachalot reinicia, `estado` recarrega um job pronto do cache pelo id (`transientes.recarregar`).

## Trecho do vídeo

A extensão escolhe um pedaço do vídeo (`popup/clip.js`) e manda `section: { start, end }` (segundos, 2 casas)
no `POST /download`. O caminho até o arquivo:

1. **Ponte/módulo**: `ClipSection` (`stk/Cachalot.Module/Downloads`) lê o `section` (`BridgeDownload.Section`),
   vira a opção `trecho: { inicio, fim }` do backend (`JobOptions`) e fica no item (`DownloadItem.Section`, lido do
   campo `trecho` que o backend devolve, gravado no histórico): **Tentar de novo** e **Retomar** baixam o mesmo
   trecho. `GET /downloads` devolve `section` em cada item; a extensão acompanha um trecho pela chave
   `clipKey(url, section)` (`src/lib/progress.js`), separada da do vídeo inteiro.
2. **Backend**: `opcoes_ytdlp.trecho_de` valida (≥ 0,1 s); no yt-dlp, `--download-sections "*início-fim"` e, em
   vídeo, `--force-keyframes-at-cuts` (corte exato; sem isso o começo cai no keyframe anterior). Capítulos,
   SponsorBlock e "ao vivo do início" ficam de fora. O nome ganha `sufixo_trecho` (` [1m05s-2m10s]`, sem `:`), então
   `--no-overwrites` nunca confunde o trecho com o vídeo inteiro, e `ja_na_fila` compara o trecho também. Os motores
   que não sabem baixar só um pedaço (HTTP direto, extrator nativo, navegador invisível) baixam tudo e
   `cortar_trecho` corta com o ffmpeg no fim (vídeo recodificado em H.264/AAC; sem libx264, copiando; áudio copiado)
   e apaga o arquivo inteiro. Galerias nunca entram num trecho.
3. **Prévia**: o player embutido do YouTube não toca dentro de páginas de extensão (`ERRORS.md` -32), então a prévia
   do YouTube e de streams que o popup não toca vem do `<video>` da própria aba: `src/content/clipframes.js` é
   injetado no quadro certo (índice do elemento na varredura do popup), fala por uma porta `cachalot-clip`, obedece
   tocar/pausar/posição e manda quadros JPEG (até 640×360, ~10/s tocando, um depois de cada busca). Vídeo protegido
   (cross-origin sem CORS, DRM) não deixa copiar o quadro: o seletor avisa e segue só com a posição. Um arquivo de
   vídeo direto toca num `<video>` do próprio popup (com o `Referer` da regra de prévia).

## Instalação da extensão pelo módulo

`stk/Cachalot.Module/Setup`: na primeira vez que o módulo inicia com a janela do SwissTechKnife visível,
`ExtensionSetup` abre `Views/ExtensionSetupWindow` (se o Chrome existe e a extensão ainda não está nele);
`Preferences.ExtensionPromptShown` (o popup já apareceu) impede que pergunte de novo. Sem Chrome, ou com a extensão já carregada, ele só anota a instalação atual em `ExtensionCheckedInstall` (pasta do módulo + data de criação): desinstalar mantém a pasta de dados, então reinstalar reavalia. O botão **Instalar no Chrome…** abre o mesmo assistente.

- **Detecção** (`ChromeProbe`, só leitura): `Local State` → `profile.last_used`; em `Preferences` e
  `Secure Preferences` de cada perfil, o modo do desenvolvedor fica em `extensions.ui.developer_mode` **ou**
  `account_values.extensions.ui.developer_mode` (perfil sincronizado com conta Google), e a extensão descompactada é
  uma entrada de `extensions.settings` com `location: 4` e `path` igual à pasta. Ambos são protegidos por MAC
  (`protection.macs`): escrever neles faz o Chrome descartar/resetar, por isso o usuário liga o modo e carrega a
  pasta; o assistente só acompanha (a cada 1,5 s, relendo apenas arquivos alterados) e a ponte (`LocalBridge.LastPairedContact`)
  confirma na hora quando a extensão chama com o código certo.
- **Abrir a página de extensões** (`Native/ChromeTab`): o Chrome descarta URLs `chrome://` recebidas pela linha de
  comando, então `chrome.exe chrome://extensions` só abre uma janela vazia. O módulo acha a janela do Chrome mais
  recente (classe `Chrome_WidgetWin_1` de um `chrome.exe`), traz para a frente e manda Ctrl+T, o endereço e Enter,
  conferindo antes de cada tecla que o Chrome continua em primeiro plano. Sem janela, abre o Chrome e espera ela aparecer.
- **Cópia** (`ExtensionInstaller`): espelha `extension/chrome` do pacote em `<dados>/extensao-chrome` e grava
  `pairing.json` (código da ponte: a extensão se pareia sozinha, `src/lib/selfsetup.js`) e `build.json` (carimbo novo a
  cada cópia). Na partida do módulo, se a pasta existe e o hash do pacote mudou (`Preferences.ExtensionBuild`), copia de
  novo; a extensão compara o `build.json` do disco com o que carregou e chama `chrome.runtime.reload()` (sem popup ou
  página da extensão aberta, no máximo uma vez a cada 5 min). `sync-extension.ps1` também grava um `build.json`.

## Build, testes e release

```powershell
powershell -File stk/scripts/build.ps1                # build + testes + snapshots + pacote
powershell -File stk/scripts/build.ps1 -Integration   # + teste com o backend real e a rede
powershell -File stk/scripts/sync-extension.ps1       # copia a extensão para a pasta que o Chrome carrega
powershell -File stk/scripts/install-local.ps1        # instala o build no SwissTechKnife desta máquina e reinicia
powershell -File stk/scripts/render-icon.ps1          # depois de editar o ícone
powershell -File stk/scripts/update-sdk.ps1 -HostRepo ..\SwissTechKnife
```

- Pacote: `artifacts/vd-get-<versão>.zip`.
- Release: subir a `Version` em `stk/Directory.Build.props` na `main` publica `module-v<versão>` (`.github/workflows/module-release.yml`) e o catálogo do SwissTechKnife se atualiza sozinho. As notas (em inglês) ficam em `releaseNotes` de `stk/Cachalot.Module/module.json`. Só as 3 releases mais recentes ficam no GitHub: depois de publicar, o workflow apaga as mais antigas (regra em `docs/MODULES.md`, *Releases kept*, no repositório do SwissTechKnife).
- O id do módulo continua `vd-get` (nome antigo), para manter histórico e configurações de quem já usava.

## Variáveis do `servidor.py`

Todas opcionais, menos `VDGET_TOKEN` no modo módulo:

| Variável | Efeito |
|---|---|
| `VDGET_HOSTED=1` | Modo módulo: não mexe em janelas da versão avulsa; exige `VDGET_TOKEN` |
| `VDGET_TOKEN` | Token da conexão, criado pelo módulo a cada início (ver *Conexão com o servidor*). Lido e apagado do ambiente na partida |
| `VDGET_HOST` / `VDGET_PORT` | Endereço e porta do WebSocket (padrão `localhost:8765`) |
| `VDGET_IDLE_SECONDS` | Segundos sem atividade até fechar (padrão 180; `0` desliga) |
| `VDGET_DOWNLOADS` / `VDGET_DATA` | Pasta de downloads padrão / pasta gravável (cookies, histórico do gallery-dl, metadados de torrent) |
| `VDGET_SNIFFER=0` / `VDGET_AUTO_UPDATE=0` | Desligam o navegador invisível / a atualização diária do yt-dlp |

## Conexão com o servidor

`sessao.py` decide quem conecta no WebSocket, antes de o `handler` rodar; quem não passa recebe 403. Cada início tem
um token novo de 32 bytes, que nunca vai para a linha de comando nem para log.

- **Módulo:** `BackendHost` cria o token, passa em `VDGET_TOKEN` e o manda no cabeçalho `X-Cachalot-Token`. `Origin`
  presente é recusado. Sem token o `servidor.py` sai com erro.
- **Versão avulsa:** o servidor cria o token e, já com a porta aberta, grava `vdget_sessao.js` ao lado do `index.html`
  (fora do git). A página aberta como arquivo carrega esse script a cada tentativa de conexão; ele só entrega o token se
  `location.pathname` for o do próprio `index.html`. A página do `controlador.py` (porta 8764) pede o token em
  `GET /api/sessao`. Origens aceitas: página do disco (`file://`/`null`) e as do painel.
- **Os dois:** `Host` precisa ser deste PC com a porta exata.

Outras regras do que vem de fora: `tipos_arquivo.py` (o que abre no app padrão e o que só é mostrado na pasta e leva
`Zone.Identifier`; mesma lista em `Downloads/MediaFiles.cs`), `thumb_segura` (miniaturas só http/https/data) e
`flags_extras_validas` (flags do yt-dlp).

## Versões dos pacotes

`dependencias.VERSOES` fixa o que é instalado pelo pip, sempre com `--only-binary :all:`; o `websockets` se repete em
`iniciar.bat` e `PrivateRuntime.cs` (um teste compara). O `yt-dlp` fica sem versão e se atualiza todo dia. Ao subir uma
versão, conferir no PyPI os wheels de Windows para cada Python aceito (3.10+; o próprio é o 3.14) e a faixa de
`curl-cffi` que o yt-dlp aceita. O `gallery-dl` acompanha mudanças dos sites: subir junto com as releases.

## Versão avulsa (navegador)

`iniciar.bat` + `index.html` continuam funcionando com o mesmo backend (protocolo compatível), com os recursos de antes; as opções novas existem só no módulo. Detalhes do protocolo `vdget://` e do `controlador.py` no histórico do repositório.
