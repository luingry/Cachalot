<p align="center">
  <img src="assets/brand/cachalot-256.png" alt="Cachalot icon: a blue sperm whale with a yellow download arrow going into its blowhole" width="112" height="112" />
</p>

<h1 align="center">Cachalot</h1>

<p align="center">
  <strong>Paste a link, get the file.</strong><br />
  Videos, music, photos, whole galleries and torrents from more than 1,800 sites, in a queue that takes care of itself.
</p>

<p align="center">
  <a href="https://github.com/luingry/Cachalot/releases/latest"><img src="https://img.shields.io/github/v/release/luingry/Cachalot?style=flat-square&label=release&color=F2C14E" alt="Latest release" /></a>
  <img src="https://img.shields.io/badge/SwissTechKnife-module-E8743C?style=flat-square" alt="SwissTechKnife module" />
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?style=flat-square&logo=windows&logoColor=white" alt="Windows 10 | 11" />
  <img src="https://img.shields.io/badge/Chrome-extension-4285F4?style=flat-square&logo=googlechrome&logoColor=white" alt="Chrome extension" />
  <img src="https://img.shields.io/badge/language-Portugu%C3%AAs-555?style=flat-square" alt="Interface in Portuguese" />
</p>

<p align="center">
  <a href="#getting-started"><b>⬇ Install</b></a>
  &nbsp;·&nbsp;
  <a href="#how-it-works">How it works</a>
  &nbsp;·&nbsp;
  <a href="#browser-extension">Browser extension</a>
  &nbsp;·&nbsp;
  <a href="#for-developers">For developers</a>
  &nbsp;·&nbsp;
  <a href="README.pt-BR.md">Leia em português</a>
</p>

<p align="center">
  <img src="assets/screenshot.png" alt="The Cachalot page with downloads in progress and finished" width="820" />
</p>

## Why

Every site hides its download in a different way: YouTube needs one program, Instagram another, a DeviantArt gallery a third, and a torrent one more. Cachalot puts it all in one place. You paste the link, and it works out where it comes from, the best way to download it and what to do if the site resists.

- **One field for everything.** Video links, playlists, profiles, galleries, direct files, magnets or just the name of a song.
- **Choose the quality.** Video from 4K to 360p, or only the audio (original, M4A, MP3, Opus, FLAC, WAV).
- **A queue that copes.** Several downloads at once, without annoying the sites, and automatic retries when something fails.
- **Pause means pause.** Resuming continues from where it stopped, even after you close SwissTechKnife.
- **One click from the browser.** The extension sends the page, a link or a detected video straight to the queue.
- **Local and private.** Everything runs on your PC; your cookies and files stay on it.

> The name is a pun: a *cachalot* is a sperm whale, which swallows the ocean, and Cachalot will *cache a lot*. It used to be called **VDGET**.

## Getting started

1. Install [SwissTechKnife](https://github.com/luingry/SwissTechKnife/releases/latest), the app that brings small Windows tools together.
2. Open it and go to **Modules** → **Cachalot** → **Install**.
3. Click **Cachalot** in the sidebar, paste a link and press **Baixar** (download). The first time, Cachalot gets what it needs on its own (about 40 MB, a minute or two).

Recommended: install **FFmpeg** (`winget install Gyan.FFmpeg`) to join video and audio, convert formats and embed covers and subtitles.

The interface is in Portuguese, so the names below are the ones you see on the screen.

## What it downloads

| From | Examples |
|---|---|
| Video and music sites | YouTube, Vimeo, SoundCloud, Twitch, Facebook, Bilibili, Kick and more than 1,800 others |
| Social networks | X, Reddit, Instagram, TikTok, Pinterest, Bluesky, Threads, Douyin: photos, carousels and videos |
| Playlists, channels and profiles | Each item becomes a download, in the playlist's folder |
| Image galleries | DeviantArt, Pixiv, ArtStation, Imgur, Tumblr, X profiles, subreddits and more than 250 sites |
| Direct files | `.zip`, `.iso`, `.mp4`, `.pdf`…, over several connections and with resume |
| Torrents | Magnet links and `.torrent` files |
| Hidden players | Pages that play a video without exposing the file |
| Just the name | "artist - song" searches YouTube and downloads the first result |

## How it works

| You want to… | Do this |
|---|---|
| Download something | Paste the link (or several, one per line) and click **Baixar** |
| Download only the audio | Switch to **Áudio** and choose the format next to it |
| Send a list of links or a torrent | Drag the `.txt` or `.torrent` file onto the page |
| Use a link you copied | When you come back to the page, it is there, ready to add |
| Change the destination folder | Choose it next to the field; the last 10 are remembered |
| Pause, resume or cancel | Use the buttons on each item, or the ones for all of them |
| Download from anywhere | Copy a link and press **Ctrl + Alt + D** (turn the shortcut on in the settings) |
| Always get the same audio format from a site | **Configurações** → **Formato do áudio por site** |
| Download only a piece of a video | In the browser extension, click the film icon on the video, pick the start and end and click **Baixar trecho** |
| Cut a song into sections | Open [transient mode](#transient-mode) |
| Follow a channel | **Configurações** → **Canais seguidos**: it tells you about new items, or downloads them |

## Settings

In SwissTechKnife, open the settings tab of Cachalot:

- **Files:** file names, one folder per platform, skipping what you already have, rules per site (folder and format).
- **Playlists:** all of it or up to a limit, in a folder of its own.
- **Extras:** embedded metadata and cover, `.nfo` for Kodi/Jellyfin, chapters, live streams from the start, subtitles, SponsorBlock.
- **Network:** simultaneous downloads, connections per download, retries, speed limit, proxy.
- **Site sign-in:** cookies per site (from the extension or a `cookies.txt`) or from your browser. You can turn cookies off entirely, or only for some sites.
- **System:** keep the PC awake during downloads, global shortcut, copied link.

## Browser extension

The extension for Chrome, Edge and Brave sends Cachalot the current page, a link (right-click) or a video detected on the page, with the site's cookies for content that needs a sign-in. Whether they are used is decided in Cachalot, under **Configurações** → **Login e cookies**. The popup shows the progress and, when it ends, opens the file's folder. On SoundCloud, a button in the player itself downloads the song that is playing.

To install it: **Cachalot** → **Configurações** → **Extensão do navegador** → **Instalar no Chrome…**. An assistant guides you through installing and pairing. Details, in Portuguese, are in [extension/README.md](extension/README.md).

### Transient mode

Made for people who produce or remix (**Modo transiente** on the screen). Cachalot analyzes the song, shows its waveform and splits it into sections aligned to the beat. Listen, adjust the cuts and save only the sections you want.

- It opens in the extension's popup, from a song on the page.
- It also works with an audio or video file from your PC: use the button next to **Abrir o Cachalot** in the popup, or the one in the new download area of the Cachalot page. The file is neither copied nor changed.

## Privacy

- Everything runs on your computer. Cachalot only contacts the sites you ask it to download from, and the sources of the tools it uses.
- The extension talks only to Cachalot on the same PC (`127.0.0.1`), and only after you pair it with the code in the settings.
- The cookies you send are stored locally and used only on their own sites. Under **Login e cookies** you can turn off all of them or those of one site: they are then not even stored, and no download from that site uses cookies, imported or from the browser.

## Good to know

- Cachalot brings its own Python, and `yt-dlp` is updated on its own once a day. If you already have a Python with `yt-dlp`, it keeps being used. gallery-dl and torrent support are installed the first time you need them.
- Without FFmpeg, downloads come in the format the site delivers.
- Having Deno or Node installed improves the formats available on YouTube.
- If YouTube asks you to confirm you are not a robot, Cachalot tries again with the site's cookies or your browser's.
- Something went wrong? **Salvar diagnóstico**, at the end of the settings, puts what happened in the last few minutes in a text file you can send to whoever is helping you.

## Requirements

Windows 10 or 11, [SwissTechKnife](https://github.com/luingry/SwissTechKnife) and an internet connection the first time you use it.

## For developers

```powershell
powershell -File stk/scripts/build.ps1          # build + tests + module package
py -3 -m unittest discover -s tests             # Python backend tests
```

- [Architecture, build, releases and variables](docs/DEVELOPMENT.md)
- Known problems and their fixes: [ERRORS.md](ERRORS.md)
