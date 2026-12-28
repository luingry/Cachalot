"""End-to-end test of the Cachalot Chrome extension.

Starts the mock bridge and the test site (Node), launches Playwright's
Chromium with the unpacked extension, drives the popup and options pages and
asserts what the bridge received. Screenshots go to <work>/screens.

    py -3 extension/chrome/tests/e2e/run_e2e.py --work <scratch dir> [--headed] [--ext <dir>] [--wait-ports 120]

Needs: node, Python Playwright with a downloaded Chromium, optionally ffmpeg
(real test clips) and the `cryptography` package (HTTPS YouTube look-alike).
"""

import argparse
import datetime
import json
import os
import pathlib
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
import zlib

from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
EXT = HERE.parent.parent
BRIDGE_PORT = 47821
SITE_PORT = 47900
HTTPS_PORT = 47943
CODE = "ABCD2345"
SITE = f"http://www.cachalot-test.com:{SITE_PORT}"
CDN = f"http://cdn.cachalot-test.com:{SITE_PORT}"
PAGE_URL = SITE + "/"
PAGE_TITLE = "Página de teste do Cachalot"
HOST_RULES = ", ".join(
    f"MAP {h} 127.0.0.1"
    # i.ytimg.com: YouTube's pictures must not reach the internet in the test (refused at once)
    for h in ("www.cachalot-test.com", "cdn.cachalot-test.com", "other-site.com", "www.youtube.com", "i.ytimg.com",
              "soundcloud.com", "w.soundcloud.com", "artista.bandcamp.com")
)


# ---- small helpers -----------------------------------------------------------


class Checks:
    def __init__(self):
        self.results = []

    def check(self, name, ok, detail=""):
        self.results.append((name, bool(ok), detail))
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {name}" + (f" -- {detail}" if detail and not ok else ""), flush=True)
        return bool(ok)

    def skip(self, name, why):
        self.results.append((name, None, why))
        print(f"[SKIP] {name} -- {why}", flush=True)

    def summary(self):
        passed = sum(1 for _, ok, _ in self.results if ok is True)
        failed = [r for r in self.results if r[1] is False]
        skipped = sum(1 for _, ok, _ in self.results if ok is None)
        return passed, failed, skipped


def chromium_executable():
    explicit = os.environ.get("CACHALOT_CHROMIUM")
    if explicit:
        return explicit
    base = pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    found = sorted(base.glob("chromium-*/chrome-win64/chrome.exe"), key=lambda p: int(p.parts[-3].split("-")[1]))
    return str(found[-1]) if found else None


def wait_port(port, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket() as s:
            s.settimeout(0.3)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.1)
    return False


def port_free(port):
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) != 0


def start_node(script, args, log_path):
    log = open(log_path, "w", encoding="utf-8")
    return subprocess.Popen(["node", str(HERE / script), *args], stdout=log, stderr=subprocess.STDOUT)


def bridge(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{BRIDGE_PORT}{path}", data=data, method="POST" if body is not None else "GET",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=5) as res:
        return json.loads(res.read().decode())


def bridge_site(path):
    with urllib.request.urlopen(f"http://127.0.0.1:{SITE_PORT}{path}", timeout=5) as res:
        return json.loads(res.read().decode())


def poll(fn, cond, timeout=10.0, interval=0.2):
    deadline = time.time() + timeout
    value = fn()
    while not cond(value) and time.time() < deadline:
        time.sleep(interval)
        value = fn()
    return value


def generate_media(media_dir):
    """Real WebM/MP3 clips via ffmpeg when available, otherwise filler bytes."""
    media_dir.mkdir(parents=True, exist_ok=True)
    clip, song = media_dir / "clip.webm", media_dir / "song.mp3"
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg and not clip.exists():
        for codec in ("libvpx-vp9", "libvpx"):
            r = subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24",
                                "-t", "4", "-c:v", codec, "-b:v", "900k", "-an", str(clip)])
            if r.returncode == 0:
                break
    if ffmpeg and not song.exists():
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                        "-c:a", "libmp3lame", "-b:a", "128k", str(song)])
    # Real streams for the popup previews (the page itself only fetches them).
    hls_dir = media_dir / "hls" / "v42" / "720p"
    if ffmpeg and not (hls_dir / "index.m3u8").exists():
        hls_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24",
                        "-f", "lavfi", "-i", "sine=frequency=330:duration=6", "-t", "6", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-g", "48", "-c:a", "aac", "-hls_time", "2", "-hls_list_size", "0", "-start_number", "1",
                        "-hls_segment_filename", str(hls_dir / "seg-%03d.ts"), str(hls_dir / "index.m3u8")])
    sc_dir = media_dir / "hls" / "sc"
    if ffmpeg and not (sc_dir / "stream.m3u8").exists():  # an audio-only HLS stream, like SoundCloud's
        sc_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=520:duration=20",
                        "-c:a", "aac", "-b:a", "96k", "-hls_time", "2", "-hls_list_size", "0",
                        "-hls_segment_filename", "seg-%03d.ts", "stream.m3u8"], cwd=sc_dir)
    dash_dir = media_dir / "dash" / "show"
    if ffmpeg and not (dash_dir / "manifest.mpd").exists():
        dash_dir.mkdir(parents=True, exist_ok=True)
        # cwd: on Windows the dash muxer writes the segments to the working directory, not next to the manifest
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24", "-t", "6",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "48", "-an", "-f", "dash", "-seg_duration", "2",
                        "-use_template", "1", "-use_timeline", "1", "-init_seg_name", "init-$RepresentationID$.m4s",
                        "-media_seg_name", "chunk-$RepresentationID$-$Number$.m4s", "manifest.mpd"], cwd=dash_dir)
    cover = media_dir / "cover.png"
    if ffmpeg and not cover.exists():
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360", "-frames:v", "1", str(cover)])
    if not cover.exists():  # 1x1 PNG
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        cover.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
                          + chunk(b"IDAT", zlib.compress(b"\x00\xe8\x74\x3c\xff")) + chunk(b"IEND", b""))
    if not clip.exists():
        clip.write_bytes(os.urandom(600_000))
    if not song.exists():
        song.write_bytes(os.urandom(200_000))
    return clip.stat().st_size, song.stat().st_size, bool(ffmpeg)


def make_cert(cert_dir):
    """Self-signed certificate for www.youtube.com, or None without `cryptography`."""
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
    except ImportError:
        return None
    cert_dir.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "www.youtube.com")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=7))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("www.youtube.com")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    key_path, cert_path = cert_dir / "key.pem", cert_dir / "cert.pem"
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                           serialization.NoEncryption()))
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return key_path, cert_path


# ---- the test ------------------------------------------------------------------


def run(args):
    work = pathlib.Path(args.work).resolve()
    ext_dir = pathlib.Path(args.ext).resolve() if args.ext else EXT
    print(f"extension under test: {ext_dir}")
    screens = work / "screens"
    screens.mkdir(parents=True, exist_ok=True)
    profile = work / "profile"
    shutil.rmtree(profile, ignore_errors=True)
    checks = Checks()

    global BRIDGE_PORT
    BRIDGE_PORT = args.bridge_port
    # A bridge port outside 47821–47830 (with --only) lets the test run while Cachalot itself is open: the
    # extension is pointed at the mock with its port override and never probes the real app.
    probing = 47821 <= BRIDGE_PORT <= 47830
    ports = [*(range(47821, 47831) if probing else [BRIDGE_PORT]), SITE_PORT, HTTPS_PORT]
    deadline = time.time() + args.wait_ports
    busy = [port for port in ports if not port_free(port)]
    if busy:
        print(f"waiting up to {args.wait_ports}s for ports {busy} (Cachalot itself running?)", flush=True)
    while busy and time.time() < deadline:
        time.sleep(2)
        busy = [port for port in ports if not port_free(port)]
    if busy:
        print(f"ports {busy} are busy: stop whatever listens there (Cachalot itself?) and retry")
        return 2

    clip_size, song_size, real_media = generate_media(work / "media")
    print(f"media: clip.webm {clip_size} B, song.mp3 {song_size} B ({'ffmpeg' if real_media else 'filler bytes'})")
    cert = make_cert(work / "cert")

    site_args = ["--port", str(SITE_PORT), "--media-dir", str(work / "media")]
    if cert:
        site_args += ["--https-port", str(HTTPS_PORT), "--key", str(cert[0]), "--cert", str(cert[1])]
    site = start_node("site_server.mjs", site_args, work / "site.log")
    mock = start_node("mock_bridge.mjs", ["--port", str(BRIDGE_PORT), "--code", CODE], work / "bridge.log")
    procs = [site, mock]
    page_errors = []
    try:
        if not (wait_port(SITE_PORT) and wait_port(BRIDGE_PORT)):
            print("servers did not start; see site.log / bridge.log")
            return 2

        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                str(profile),
                executable_path=chromium_executable(),
                headless=not args.headed,
                args=[
                    f"--disable-extensions-except={ext_dir}",
                    f"--load-extension={ext_dir}",
                    f"--host-resolver-rules={HOST_RULES}",
                    "--disable-features=HttpsUpgrades,HttpsFirstBalancedModeAutoEnable",
                    "--autoplay-policy=no-user-gesture-required",
                ],
                ignore_https_errors=True,
                viewport={"width": 1000, "height": 800},
            )
            try:
                _scenario(ctx, checks, screens, work, clip_size, song_size, cert, mock, page_errors, real_media, only=args.only)
            except Exception:
                traceback.print_exc()
                checks.check("scenario finished without exceptions", False, "see traceback")
            finally:
                ctx.close()
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()

    passed, failed, skipped = checks.summary()
    print("\n==== summary ====")
    print(f"passed: {passed}  failed: {len(failed)}  skipped: {skipped}")
    for name, _, detail in failed:
        print(f"  FAILED: {name} -- {detail}")
    print(f"screenshots: {screens}")
    return 0 if not failed else 1


def _scenario(ctx, checks, screens, work, clip_size, song_size, cert, mock, page_errors, real_media=True, only=None):
    c = checks.check

    def get_sw():
        for w in ctx.service_workers:
            if w.url.startswith("chrome-extension://"):
                return w
        return ctx.wait_for_event("serviceworker", timeout=15000)

    sw = get_sw()
    ext_id = sw.url.split("/")[2]
    print(f"extension id: {ext_id}")

    def sw_eval(expr, arg=None):
        return get_sw().evaluate(expr, arg)

    def tab_id_for(prefix):
        tabs = sw_eval("async () => (await chrome.tabs.query({})).map(t => ({ id: t.id, url: t.url || t.pendingUrl }))")
        return next((t["id"] for t in tabs if (t["url"] or "").startswith(prefix)), None)

    def items(tab_id):
        return sw_eval(
            "async (id) => ((await chrome.storage.session.get('media:' + id))['media:' + id] || { items: [] }).items",
            tab_id,
        )

    def badge(tab_id):
        return sw_eval("(id) => chrome.action.getBadgeText({ tabId: id })", tab_id)

    def icon_state(tab_id):
        return sw_eval("(id) => globalThis.cachalot.iconState(id)", tab_id)

    def local_storage():
        return sw_eval("() => chrome.storage.local.get(null)")

    def log():
        return bridge("/__log")

    def wait_request(path, count_before, timeout=6.0):
        entries = poll(lambda: [e for e in log() if e["path"] == path], lambda v: len(v) > count_before, timeout)
        return entries[-1] if len(entries) > count_before else None

    def count(path):
        return len([e for e in log() if e["path"] == path])

    def watch(page):
        # Only the extension's own pages count; the test site may 404 its favicon.
        def ours():
            return page.url.startswith("chrome-extension://")

        page.on("pageerror", lambda e: ours() and page_errors.append(f"{page.url}: {e}"))
        page.on("console", lambda m: m.type == "error" and ours() and page_errors.append(f"{page.url}: {m.text}"))
        return page

    def shot(page, name, full=False):
        path = screens / name
        if full:
            page.screenshot(path=str(path), full_page=True)
        else:
            page.locator("body").screenshot(path=str(path))
        print(f"  screenshot {path}")

    # On install the worker calls chrome.runtime.openOptionsPage(); here the
    # options tab is usually replaced by Playwright's initial about:blank, so
    # it is closed if present and not asserted.
    time.sleep(0.5)
    for pg in list(ctx.pages):
        if pg.url.startswith(f"chrome-extension://{ext_id}/pages/options.html"):
            pg.close()

    # 1. Cookies of another site that must never be sent.
    page = watch(ctx.pages[0] if ctx.pages else ctx.new_page())
    page.goto(f"http://other-site.com:{SITE_PORT}/other")

    # 2. Test page with video, audio, HLS, DASH and noise requests.
    page.goto(PAGE_URL)
    page.wait_for_function("() => window.__done === true", timeout=15000)
    tab_id = tab_id_for(SITE)
    c("test page tab found", tab_id is not None)

    def kinds_ready(v):
        k = sorted(e["kind"] for e in v)
        return k.count("hls") >= 2 and "dash" in k and "video" in k and "audio" in k

    got = poll(lambda: items(tab_id), kinds_ready, timeout=12)
    urls = [e["url"] for e in got]
    c("sniffer lists HLS master + variant, DASH, video and audio", kinds_ready(got), f"got {urls}")
    noise = [u for u in urls if any(s in u for s in ("seg-001.ts", "chunk-1.m4s", "big.mp4", "init.mp4", "data.json"))]
    c("sniffer hides segments, range fragments, init chunks and JSON", not noise, f"noise {noise}")
    c("sniffer keeps a single entry per origin+path", len(urls) == len({u.split("?")[0] for u in urls}), str(urls))
    by_url = {e["url"]: e for e in got}
    master = by_url.get(CDN + "/hls/v42/master.m3u8", {})
    mh = master.get("headers", {})
    c("HLS entry captured Referer", mh.get("Referer", "").startswith(SITE), str(mh))
    c("HLS entry captured Origin", mh.get("Origin") == SITE, str(mh))
    c("HLS entry captured User-Agent", len(mh.get("User-Agent", "")) > 10, str(mh))
    clip = by_url.get(CDN + "/media/clip.webm", {})
    c("video entry size comes from Content-Length/Content-Range", clip.get("size") == clip_size, f"{clip.get('size')} vs {clip_size}")
    c("video entry captured Referer", clip.get("headers", {}).get("Referer", "").startswith(SITE), str(clip.get("headers")))
    song = by_url.get(CDN + "/media/song.mp3", {})
    c("audio entry size", song.get("size") == song_size, f"{song.get('size')} vs {song_size}")
    c("toolbar badge shows grouped media count (4)", poll(lambda: badge(tab_id), lambda v: v == "4") == "4", badge(tab_id))
    c("toolbar icon is active on a page with media", icon_state(tab_id) == "active", str(icon_state(tab_id)))

    # 3. Popup, unpaired.
    popup = watch(ctx.new_page())
    popup.set_viewport_size({"width": 360, "height": 640})
    popup_url = f"chrome-extension://{ext_id}/popup/popup.html?tab={tab_id}"

    def open_popup(url=popup_url):
        popup.goto(url)
        popup.wait_for_selector("body[data-ready='1']", timeout=15000)
        popup.wait_for_function("() => document.getElementById('status').dataset.state !== 'checking'", timeout=15000)

    if only:
        # Just one part, already paired with the mock (on its own port when Cachalot itself is running).
        sw_eval("([code, port]) => chrome.storage.local.set({ pairingCode: code, portOverride: port })", [CODE, BRIDGE_PORT])
        open_popup()
        c("popup paired with the mock; connected, no status block and no cookie switch",
          popup.eval_on_selector("#status", "e => e.dataset.state") == "paired" and popup.locator("#status").is_hidden()
          and popup.locator(".cookies").count() == 0)
        AUDIO = "Áudio"

        def row_css(label):
            return f'.media-row:has(.chip:text-is("{label}"))'

        if only == "transient":
            _transient(c, popup, open_popup, row_css, AUDIO, count, wait_request, shot)
            _local_file(c, ctx, ext_id, popup_url, watch, count, wait_request, shot)
        elif only == "clip":
            _clip(c, ctx, popup, open_popup, row_css, count, wait_request, shot, watch, ext_id, tab_id_for, poll, cert)
        relevant = [e for e in page_errors if "favicon" not in e and "ERR_CONNECTION_REFUSED" not in e]
        c("no errors in extension pages", not relevant, "; ".join(relevant[:5]))
        return

    def status_state():
        return popup.eval_on_selector("#status", "e => e.dataset.state")

    def text(sel):
        return popup.locator(sel).inner_text().strip()

    open_popup()
    c("popup: unpaired state without a code", status_state() == "unpaired", status_state())
    c("popup: status text asks for the code", text("#statusText") == "Cole o código de pareamento", text("#statusText"))
    c("popup: inline pairing field visible", popup.locator("#pairInput").is_visible())
    c("popup: send buttons disabled while unpaired", popup.locator("#sendPage").is_disabled())
    HLS, DASH, VIDEO, AUDIO = "Vídeo HLS", "DASH", "Vídeo", "Áudio"

    def row_css(label):
        return f'.media-row:has(.chip:text-is("{label}"))'

    def row_labels():
        return popup.locator(".media-row .chip").all_inner_texts()

    labels = row_labels()
    c("popup: one row per media (HLS variants grouped)", sorted(labels) == sorted([HLS, DASH, VIDEO, AUDIO]), str(labels))
    # Newest first by default, by the detection times the worker stored (an HLS group: its first playlist).
    first_seen = {}
    for e in items(tab_id):
        label = {"hls": HLS, "dash": DASH, "video": VIDEO, "audio": AUDIO}[e["kind"]]
        first_seen[label] = min(first_seen.get(label, e["detectedAt"]), e["detectedAt"])
    # oldest → newest (ties keep detection order), then reversed: what the popup does
    newest = list(reversed(sorted(first_seen, key=lambda k: first_seen[k])))
    c("popup: newest media first by default", labels == newest, f"{labels} vs {newest}")
    c("popup: order toggle next to the count",
      popup.locator(".section-tools #sortOrder + #mediaCount").count() == 1 and popup.locator("#sortOrder").is_visible()
      and popup.get_attribute("#sortOrder", "aria-pressed") == "false")
    popup.click("#sortOrder")
    c("popup: the toggle shows the oldest first", row_labels() == newest[::-1], str(row_labels()))
    c("popup: toggle state exposed (aria-pressed, title)",
      popup.get_attribute("#sortOrder", "aria-pressed") == "true" and "antigas" in popup.get_attribute("#sortOrder", "title"))
    open_popup()
    c("popup: the chosen order is remembered", row_labels() == newest[::-1], str(row_labels()))
    popup.click("#sortOrder")
    c("popup: toggling again restores newest first", row_labels() == newest, str(row_labels()))
    meta_hls = popup.locator(row_css(HLS) + " .media-meta").inner_text()
    c("popup: HLS row shows +1 variante", meta_hls.startswith("+1 variante"), meta_hls)
    meta_video = popup.locator(row_css(VIDEO) + " .media-meta").inner_text()
    c("popup: video row shows the size", "KB" in meta_video or "MB" in meta_video, meta_video)
    c("popup: page title shown", text("#pageTitle") == PAGE_TITLE, text("#pageTitle"))
    c("popup: media section shown when there is media", popup.locator("section.media").is_visible())
    # a click renames the page's media in place (same font); emptied, it goes back to the tab's title
    font = popup.eval_on_selector("#pageTitle", "e => getComputedStyle(e).font")
    popup.click("#pageTitle")
    popup.keyboard.type("Nome novo")
    popup.keyboard.press("Enter")
    c("popup: the page name is editable with a click", text("#pageTitle") == "Nome novo"
      and popup.eval_on_selector("#pageTitle", "e => getComputedStyle(e).font") == font, text("#pageTitle"))
    popup.click("#pageTitle")
    popup.keyboard.press("Delete")
    popup.keyboard.press("Enter")
    c("popup: an emptied name goes back to the tab's title", text("#pageTitle") == PAGE_TITLE, text("#pageTitle"))
    c("popup: no cookie switch (cookies are chosen in Cachalot's settings)",
      popup.locator("#cookieSwitch").count() == 0 and popup.locator(".cookies").count() == 0)

    # Thumbnails and previews by media type. The streams are hotlink-protected
    # (Referer required): they only load through the popup's Referer rule.
    def previews():
        return popup.eval_on_selector_all(
            ".media-row",
            "rs => rs.map(r => { const t = r.querySelector('.thumb'); return { label: r.querySelector('.chip').textContent,"
            " kind: t.dataset.preview || '', src: (t.querySelector('.thumb-media') || {}).src || '' }; })",
        )

    def by_label(v):
        return {p["label"]: {"kind": p["kind"], "src": p["src"]} for p in v}

    def previews_settled(v):
        return len(v) == 4 and all(p["kind"] for p in v)

    def pop_state():
        return popup.eval_on_selector(
            "#previewPop",
            "p => ({ open: p.classList.contains('is-open'), tag: p.firstElementChild ? p.firstElementChild.tagName : '',"
            " playing: p.dataset.playing === '1', frame: p.firstElementChild && p.firstElementChild.videoWidth > 0 })",
        )

    def hover_preview(label):
        popup.hover(row_css(label) + " .thumb")
        return poll(pop_state, lambda s: s["playing"], timeout=12)

    def unhover():
        popup.mouse.move(5, 5)
        popup.wait_for_function("() => !document.getElementById('previewPop').classList.contains('is-open')", timeout=3000)

    popup.wait_for_function("() => Number(document.body.dataset.previews || 0) >= 1", timeout=15000)
    pv = by_label(poll(previews, previews_settled, timeout=20))
    cover_url = SITE + "/media/cover.png"
    if real_media:
        c("thumbs: HLS row shows a frame of the stream (native HLS, lightest variant)",
          pv[HLS]["kind"] == "stream" and pv[HLS]["src"] == CDN + "/hls/v42/720p/index.m3u8", str(pv.get(HLS)))
        c("thumbs: DASH row shows a frame of the stream (MSE)", pv[DASH]["kind"] == "stream" and pv[DASH]["src"].startswith("blob:"), str(pv.get(DASH)))
        c("thumbs: direct video shows a frame of the file", pv[VIDEO]["kind"] == "video" and pv[VIDEO]["src"].startswith(CDN + "/media/clip.webm"), str(pv.get(VIDEO)))
    c("thumbs: audio row shows the page cover", pv[AUDIO] == {"kind": "image", "src": cover_url}, str(pv.get(AUDIO)))
    popup.wait_for_function("() => document.querySelectorAll('.thumb.has-media').length === 4", timeout=5000)
    shot(popup, "01-unpaired.png")

    if real_media:
        st = hover_preview(HLS)
        c("preview: hovering HLS plays the stream", st["open"] and st["tag"] == "VIDEO" and st["playing"] and st["frame"], str(st))
        time.sleep(0.6)
        shot(popup, "01b-hover-hls.png")
        unhover()
        st = hover_preview(DASH)
        c("preview: hovering DASH plays the stream", st["open"] and st["tag"] == "VIDEO" and st["playing"] and st["frame"], str(st))
        unhover()
        st = hover_preview(VIDEO)
        c("preview: hovering a video file plays it", st["open"] and st["tag"] == "VIDEO" and st["playing"], str(st))
        unhover()
    c("thumbs: leaving the thumbnail closes the preview", not pop_state()["open"])
    popup.hover(row_css(AUDIO) + " .thumb")
    st = poll(pop_state, lambda s: s["open"], timeout=3)
    c("preview: hovering audio shows its cover, silently", st["open"] and st["tag"] == "IMG" and not st["playing"], str(st))
    popup.click(row_css(AUDIO) + " .thumb")
    listening = poll(lambda: popup.eval_on_selector(row_css(AUDIO) + " .thumb", "t => t.classList.contains('is-playing')"),
                     lambda v: v, timeout=8)
    c("preview: clicking an audio thumbnail plays it", listening is True, str(listening))
    shot(popup, "01c-audio-playing.png")
    popup.click(row_css(AUDIO) + " .thumb")
    stopped = poll(lambda: popup.eval_on_selector(row_css(AUDIO) + " .thumb", "t => t.classList.contains('is-playing')"),
                   lambda v: v is False, timeout=4)
    c("preview: clicking again pauses it", stopped is False, str(stopped))
    unhover()
    refused = bridge_site("/__refused").get("refused", -1)
    c("previews went through the hotlink check (Referer rule)", refused == 0, f"{refused} requests refused")
    rules = sw_eval("async () => (await chrome.declarativeNetRequest.getSessionRules()).map(r => r.id)")
    c("Referer rule active while the popup is open", rules == [1], str(rules))

    # With the test page in front, a playing MSE-like <video> (no http src, no poster) is
    # captured from the tab for the HLS row. A canvas stream stands in for hls.js.
    page.evaluate("""() => {
      const cv = Object.assign(document.createElement('canvas'), { width: 320, height: 180 });
      const g = cv.getContext('2d');
      let hue = 0;
      setInterval(() => { g.fillStyle = 'hsl(' + (hue = (hue + 7) % 360) + ' 70% 50%)'; g.fillRect(0, 0, 320, 180); }, 100);
      const live = Object.assign(document.createElement('video'), { id: 'live', muted: true, autoplay: true, playsInline: true, width: 320, height: 180 });
      document.querySelector('h1').after(live);
      live.srcObject = cv.captureStream(10);
      return live.play().catch(() => {});
    }""")
    page.bring_to_front()
    open_popup(popup_url + "&nostreams=1")
    popup.wait_for_function("() => Number(document.body.dataset.previews || 0) >= 1", timeout=15000)
    pv = by_label(poll(previews, lambda v: len(v) == 4 and by_label(v)[HLS]["kind"] != "", timeout=10))
    c("thumbs: visible playing video is captured for the HLS row",
      pv[HLS]["kind"] == "capture" and pv[HLS]["src"].startswith("data:image/jpeg"), f"{pv[HLS]['kind']} {pv[HLS]['src'][:40]}")
    popup.bring_to_front()

    popup.fill("#pairInput", "abc")
    popup.click("#pairButton")
    c("popup: malformed code rejected locally", "8 caracteres" in text("#pairError"), text("#pairError"))
    popup.fill("#pairInput", "zzzz-9999")
    popup.click("#pairButton")
    popup.wait_for_function("() => document.getElementById('pairError').textContent.includes('não reconhecido')", timeout=8000)
    c("popup: wrong code reported", "não reconhecido" in text("#pairError"))
    shot(popup, "02-wrong-code.png")

    popup.fill("#pairInput", "  abcd 2345 ")
    popup.click("#pairButton")
    popup.wait_for_function("() => document.getElementById('status').dataset.state === 'paired'", timeout=8000)
    c("popup: pairing normalizes the code and connects; connected, the status block goes away",
      popup.locator("#status").is_hidden() and text("#statusText") == "Conectado ao Cachalot")
    stored = local_storage()
    c("code stored normalized", stored.get("pairingCode") == CODE, str(stored.get("pairingCode")))
    c("working port remembered", stored.get("bridgePort") == BRIDGE_PORT, str(stored.get("bridgePort")))
    pings = [e for e in log() if e["path"] == "/ping"]
    c("ping carries the bearer code", pings and pings[-1]["authorization"] == f"Bearer {CODE}", str(pings[-1:]))
    shot(popup, "03-paired.png")

    # 4. Sending sniffed media rows.
    n = count("/download")
    popup.locator(row_css(HLS) + " button.btn").click()
    req = wait_request("/download", n)
    body = req["body"] if req else {}
    c("HLS row: POST /download received", req is not None)
    if req:
        c("HLS row: bearer + JSON", req["authorization"] == f"Bearer {CODE}" and req["contentType"].startswith("application/json"), str(req))
        c("HLS row: sends the master playlist", body.get("urls") == [CDN + "/hls/v42/master.m3u8"], str(body.get("urls")))
        c("HLS row: mode video, quality null", body.get("mode") == "video" and body.get("quality") is None and "quality" in body, str(body))
        c("HLS row: pageUrl and title", body.get("pageUrl") == PAGE_URL and body.get("title") == PAGE_TITLE, f"{body.get('pageUrl')} / {body.get('title')}")
        h = body.get("headers", {})
        c("HLS row: replays Referer/Origin/User-Agent", h.get("Referer", "").startswith(SITE) and h.get("Origin") == SITE and h.get("User-Agent"), str(h))
        names = sorted(ck["name"] for ck in body.get("cookies", []))
        c("HLS row: cookies of the page domain only", names == ["site_session", "www_only"], str(names))
        ck_fields = sorted(body.get("cookies", [{}])[0].keys())
        c("cookies use the contract fields", set(ck_fields) <= {"domain", "path", "secure", "httpOnly", "hostOnly", "expirationDate", "name", "value"}, str(ck_fields))
    hls_button = popup.locator(row_css(HLS) + " button.btn")
    popup.mouse.move(5, 5)  # hovered, the button says what a click does ("Cancelar", "Baixar") instead of the progress
    seen = set()

    def watch_button():
        t = hls_button.inner_text().strip()
        seen.add("%" if t.endswith("%") else t)
        return t

    final = poll(watch_button, lambda t: t == "✓ Baixado", timeout=10, interval=0.1)
    c("progress: the clicked row follows its download (queue → % → done)",
      final == "✓ Baixado" and "%" in seen and ("Na fila…" in seen or "✓ Na fila" in seen), f"{final} via {sorted(seen)}")
    c("progress: a downloaded item stays marked and can be sent again", not hls_button.is_disabled()
      and popup.eval_on_selector(row_css(HLS) + " button.btn", "b => b.dataset.dl") == "done")
    open_popup()
    again = poll(lambda: popup.locator(row_css(HLS) + " button.btn").inner_text().strip(), lambda t: t == "✓ Baixado", timeout=5)
    c("progress: reopening the popup still shows it downloaded", again == "✓ Baixado", again)
    folder_css = row_css(HLS) + " button.folder-btn"
    c("folder: a folder button sits left of ✓ Baixado", popup.locator(folder_css).count() == 1
      and popup.eval_on_selector(row_css(HLS) + " button.btn", "b => b.previousElementSibling?.classList.contains('folder-btn')"))
    shot(popup, "04a-progress.png")
    n = count("/open-folder")
    popup.locator(folder_css).click()
    req = wait_request("/open-folder", n)
    folder_id = str(((req or {}).get("body") or {}).get("id", ""))
    c("folder: click asks Cachalot to open the download's folder by id",
      req is not None and folder_id.startswith("dl-") and req["authorization"] == f"Bearer {CODE}", str(req))
    c("folder: no error shown after a successful open",
      not popup.eval_on_selector(folder_css, "b => b.classList.contains('is-error')"))

    n = count("/download")
    popup.locator(row_css(VIDEO) + " button.btn").click()
    req = wait_request("/download", n)
    body = req["body"] if req else {}
    c("video row: sends clip.webm with mode video", body.get("urls") == [CDN + "/media/clip.webm"] and body.get("mode") == "video", str(body.get("urls")))
    c("video row: replays Referer + User-Agent", body.get("headers", {}).get("Referer", "").startswith(SITE) and body.get("headers", {}).get("User-Agent"), str(body.get("headers")))

    n = count("/download")
    popup.locator(row_css(AUDIO) + " button.btn").click()
    req = wait_request("/download", n)
    body = req["body"] if req else {}
    c("audio row: mode audio", body.get("urls") == [CDN + "/media/song.mp3"] and body.get("mode") == "audio", str(body))

    # 5. Page card.
    n = count("/download")
    popup.click("#sendPage")
    req = wait_request("/download", n)
    body = req["body"] if req else {}
    c("page Baixar: sends the page URL, mode null", body.get("urls") == [PAGE_URL] and body.get("mode") is None and "mode" in body, str(body))
    c("page Baixar: no replay headers for page URLs", "headers" not in body, str(body.get("headers")))
    c("page Baixar: cookies attached", len(body.get("cookies", [])) == 2, str(body.get("cookies")))
    popup.wait_for_selector("#sendPage[data-dl]", timeout=5000)
    c("page Baixar: no extra message below the button (it shows the queue itself)", popup.locator("#pageFeedback").is_hidden())
    shot(popup, "04-sent.png")

    n = count("/download")
    popup.click("#sendAudio")
    req = wait_request("/download", n)
    body = req["body"] if req else {}
    c("Só áudio: mode audio", body.get("mode") == "audio" and body.get("urls") == [PAGE_URL], str(body))
    c("Só áudio: the site's cookies always go along (Cachalot decides whether to use them)",
      len(body.get("cookies", [])) == 2, str(body.get("cookies")))

    # 5b. Transient mode: the waveform icon right of "Baixar" turns the card into its waveform.
    _transient(c, popup, open_popup, row_css, AUDIO, count, wait_request, shot)
    _local_file(c, ctx, ext_id, popup_url, watch, count, wait_request, shot)

    # 6. Context menu and keyboard shortcut (handlers invoked directly: native
    # menus cannot be clicked from automation).
    def context_click(info):
        return sw_eval(
            "async ([info, id]) => globalThis.cachalot.handleContextClick(info, await chrome.tabs.get(id))",
            [info, tab_id],
        )

    n = count("/download")
    res = context_click({"menuItemId": "cachalot-audio", "linkUrl": SITE + "/watch/123", "pageUrl": PAGE_URL})
    req = wait_request("/download", n)
    body = req["body"] if req else {}
    c("context menu (link, só áudio): link URL + mode audio", res.get("ok") and body.get("urls") == [SITE + "/watch/123"] and body.get("mode") == "audio", str(body))
    c("context menu: badge shows ✓", badge(tab_id) == "✓", badge(tab_id))
    time.sleep(2.4)
    c("context menu: badge back to the count after 2 s", badge(tab_id) == "4", badge(tab_id))

    n = count("/download")
    context_click({"menuItemId": "cachalot-download", "srcUrl": CDN + "/media/clip.webm?x=1", "mediaType": "video", "pageUrl": PAGE_URL})
    req = wait_request("/download", n)
    body = req["body"] if req else {}
    c("context menu (video src): sniffed headers attached", body.get("urls") == [CDN + "/media/clip.webm?x=1"] and body.get("headers", {}).get("Referer", "").startswith(SITE) and body.get("mode") == "video", str(body))

    magnet = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=teste"
    n = count("/download")
    context_click({"menuItemId": "cachalot-download", "linkUrl": magnet, "pageUrl": PAGE_URL})
    req = wait_request("/download", n)
    body = req["body"] if req else {}
    c("context menu (magnet link): magnet URL sent", body.get("urls") == [magnet], str(body.get("urls")))

    n = count("/download")
    context_click({"menuItemId": "cachalot-download", "pageUrl": PAGE_URL})
    req = wait_request("/download", n)
    body = req["body"] if req else {}
    c("context menu (page): page URL, mode null, cookies", body.get("urls") == [PAGE_URL] and body.get("mode") is None and len(body.get("cookies", [])) == 2, str(body))

    n = count("/download")
    sw_eval("async (id) => globalThis.cachalot.handleCommand('send-page', await chrome.tabs.get(id))", tab_id)
    req = wait_request("/download", n)
    body = req["body"] if req else {}
    c("shortcut command: sends the page", body.get("urls") == [PAGE_URL], str(body))
    commands = sw_eval("() => chrome.commands.getAll()")
    cmd = next((x for x in commands if x["name"] == "send-page"), {})
    c("shortcut registered as Alt+Shift+D", cmd.get("shortcut", "").replace(" ", "") in ("Alt+Shift+D", "Shift+Alt+D"), str(cmd))

    # 7. 401 -> pairing UI.
    bridge("/__mode", {"revoked": True})
    res = context_click({"menuItemId": "cachalot-download", "pageUrl": PAGE_URL})
    c("context menu with revoked code: error result", res.get("ok") is False and res.get("error") == "unauthorized", str(res))
    c("context menu failure: badge shows !", badge(tab_id) == "!", badge(tab_id))
    time.sleep(2.4)
    c("context menu failure: badge back to the count after 2 s", badge(tab_id) == "4", badge(tab_id))
    popup.click("#sendAudio")  # Baixar shows the page's finished download now
    popup.wait_for_function("() => document.getElementById('status').dataset.state === 'unpaired'", timeout=8000)
    c("401: popup switches to the pairing UI", popup.locator("#pairInput").is_visible())
    c("401: explains the code is no longer valid", "pareie novamente" in text("#pairError"), text("#pairError"))
    c("401: page feedback says it was not sent", text("#pageFeedback") == "Não enviado: pareie de novo acima.", text("#pageFeedback"))
    shot(popup, "05-unauthorized.png")
    bridge("/__mode", {"revoked": False})

    # 8. Options page.
    options = watch(ctx.new_page())
    options.set_viewport_size({"width": 900, "height": 1000})
    options.goto(f"chrome-extension://{ext_id}/pages/options.html")
    options.wait_for_selector("body[data-ready='1']")
    c("options: shows the stored code", options.input_value("#code") == "ABCD-2345", options.input_value("#code"))
    options.click("#test")
    options.wait_for_function("() => document.getElementById('result').textContent.includes('Conectado')", timeout=8000)
    c("options: Testar conexão reports the version and port", "v9.9.9 na porta 47821" in options.inner_text("#result"), options.inner_text("#result"))
    shot(options, "07-options.png", full=True)
    options.locator("#portAuto").uncheck()
    options.fill("#port", "47822")
    options.press("#port", "Tab")
    time.sleep(0.3)
    c("options: fixed port stored", local_storage().get("portOverride") == 47822, str(local_storage().get("portOverride")))
    options.click("#test")
    options.wait_for_function("() => document.getElementById('result').textContent.includes('fechado')", timeout=8000)
    c("options: fixed wrong port -> Cachalot fechado", "fechado" in options.inner_text("#result"), options.inner_text("#result"))
    shot(options, "07b-options-port.png", full=True)
    options.locator("#portAuto").check()
    time.sleep(0.3)
    c("options: automatic port clears the override", local_storage().get("portOverride") is None, str(local_storage().get("portOverride")))
    options.fill("#code", "wxyz-6789")
    options.click("#save")
    options.wait_for_function("() => document.getElementById('result').textContent.includes('não reconhecido')", timeout=8000)
    c("options: wrong code is not saved", local_storage().get("pairingCode") == CODE, str(local_storage().get("pairingCode")))
    options.fill("#code", CODE.lower())
    options.click("#save")
    options.wait_for_function("() => document.getElementById('result').textContent.includes('Pareado')", timeout=8000)
    c("options: valid code paired", "Pareado" in options.inner_text("#result"), options.inner_text("#result"))

    # 9. Service-worker restart keeps the sniffed list (chrome.storage.session).
    # The worker is stopped from chrome://serviceworker-internals; a marker set
    # in the old instance proves that a fresh instance answered afterwards.
    # A ✓ / ! badge shown right before the stop must not stay stuck.
    try:
        internals = ctx.new_page()
        internals.goto("chrome://serviceworker-internals/")
        reg = internals.locator(f".serviceworker-registration:has-text('{ext_id}')")
        stop_button = reg.locator("cr-button[data-command=stop]").first
        stop_button.wait_for()
        sw_eval("() => { globalThis.__e2eMarker = 1; }")
        bridge("/__mode", {"revoked": True})
        context_click({"menuItemId": "cachalot-download", "pageUrl": PAGE_URL})
        bridge("/__mode", {"revoked": False})
        c("badge shows ! right before the worker stops", badge(tab_id) == "!", badge(tab_id))
        stop_button.click()  # well inside the 2 s feedback window
        running = reg.locator(".serviceworker-running-status .value").first
        stopped = poll(lambda: running.inner_text().strip(), lambda v: v == "STOPPED", timeout=6)
        c("service worker stopped", stopped == "STOPPED", stopped)
        # Read the badge from an extension page: asking the worker would wake it.
        def badge_raw(tid):
            return options.evaluate("(id) => chrome.action.getBadgeText({ tabId: id })", tid)

        time.sleep(2.2)
        c("the stopped worker left the ! badge behind", badge_raw(tab_id) == "!", str(badge_raw(tab_id)))
        open_popup()
        c("after a worker restart the media list survives", popup.locator(".media-row").count() == 4, str(popup.locator(".media-row").count()))
        c("after a worker restart the bridge is still paired", status_state() == "paired", status_state())
        c("a fresh worker instance answered", sw_eval("() => globalThis.__e2eMarker ?? null") is None)
        c("a feedback badge interrupted by the stop is repaired by the next worker", poll(lambda: badge(tab_id), lambda v: v == "4") == "4", badge(tab_id))
        internals.close()
    except Exception as exc:  # noqa: BLE001
        checks.skip("service worker restart", f"could not stop the worker: {exc}")

    # 9b. Music pages: what is playing gets its title/artist/cover, the page's other tracks are
    #     listed as they load, and sound plays in the row's player (play ⇄ stop, seekable line).
    if real_media:
        _music(c, ctx, popup, open_popup, ext_id, tab_id_for, items, watch, shot, poll, count, wait_request, pop_state, unhover)

    # 10. Bridge down -> "Cachalot fechado".
    received = log()
    (work / "bridge-requests.json").write_text(json.dumps(received, indent=2, ensure_ascii=False), encoding="utf-8")
    origins = sorted({e["origin"] for e in received if "origin" in e})  # not /transient/editor: a page Chrome opens
    c("bridge calls never carry a web-page Origin (the real bridge answers 403)", all(not o.startswith("http") for o in origins), str(origins))
    mock.terminate()
    mock.wait(5)
    open_popup()
    c("closed: status line", text("#statusText") == "Cachalot fechado — abra o SwissTechKnife", text("#statusText"))
    c("closed: retry button", popup.locator("#retry").is_visible())
    popup.click("#sendAudio")
    popup.wait_for_selector("#pageFeedback:not([hidden])", timeout=8000)
    c("closed: sending reports the app is closed", text("#pageFeedback") == "Não enviado: o Cachalot está fechado.", text("#pageFeedback"))
    shot(popup, "06-closed.png")

    # 11. Unsupported page (an extension page).
    # Without the "tabs" permission extension-page URLs are hidden, so ask the
    # options page for its own tab id.
    options_tab = options.evaluate("async () => (await chrome.tabs.getCurrent()).id")
    c("options tab id resolved", isinstance(options_tab, int), str(options_tab))
    open_popup(f"chrome-extension://{ext_id}/popup/popup.html?tab={options_tab}")
    c("unsupported page: explained", "não pode ser enviada" in text("#pageTitle"), text("#pageTitle"))
    c("unsupported page: buttons disabled", popup.locator("#sendPage").is_disabled() and popup.locator("#sendAudio").is_disabled())
    c("unsupported page: no media section (it only shows with media)", popup.locator("section.media").is_hidden())
    c("unsupported page: the name is not editable", "is-locked" in (popup.get_attribute("#pageTitle", "class") or ""))
    shot(popup, "09-unsupported.png")

    # 12. YouTube: the page's own video is previewed in the page card (never listed);
    #     the list shows the other videos the page displays with a thumbnail.
    if cert:
        yt = watch(ctx.new_page())
        yt.goto(f"https://www.youtube.com:{HTTPS_PORT}/watch?v=e2eTestVid1")
        yt.wait_for_function("() => window.__done === true", timeout=15000)
        time.sleep(1.5)
        yt_tab = tab_id_for(f"https://www.youtube.com:{HTTPS_PORT}/")
        c("YouTube: nothing sniffed", items(yt_tab) == [], str(items(yt_tab)))
        c("YouTube: icon active (known platform)", poll(lambda: icon_state(yt_tab), lambda v: v == "active") == "active", str(icon_state(yt_tab)))
        c("YouTube: no badge", badge(yt_tab) == "", badge(yt_tab))
        popup.bring_to_front()  # the YouTube tab in the background: no capture, the page picture is used
        open_popup(f"chrome-extension://{ext_id}/popup/popup.html?tab={yt_tab}")
        c("YouTube: popup tags the platform", text("#pagePlatform") == "YouTube", text("#pagePlatform"))

        def yt_rows():
            return popup.eval_on_selector_all(
                ".media-row",
                "rs => rs.map(r => [r.querySelector('.chip').textContent, r.querySelector('.media-name').textContent,"
                " (r.querySelector('.duration') || {}).textContent || ''])",
            )

        got_rows = poll(yt_rows, lambda v: len(v) >= 3, timeout=12)
        c("YouTube: the list shows the other videos with thumbnails, newest (lowest on the page) first",
          got_rows == [["Shorts", "Um short", ""], ["YouTube", "Outro vídeo dois", "12:05"], ["YouTube", "Outro vídeo um", "3:21"]],
          str(got_rows))
        names = [r[1] for r in got_rows]
        c("YouTube: the page's own video is not listed (no duplicate)", "Este mesmo vídeo" not in names, str(names))
        c("YouTube: plain text links are not videos", "link de texto" not in names, str(names))
        c("YouTube: list thumbnails load (YouTube's picture, else the page's)",
          poll(lambda: popup.eval_on_selector_all(".media-row .thumb.has-media", "ts => ts.length"), lambda v: v == 3, timeout=10) == 3)
        main = popup.locator(".page-head .page-thumb.has-media")
        c("YouTube: the page card previews the page's video", poll(lambda: main.count(), lambda v: v == 1, timeout=10) == 1)
        c("YouTube: the favicon gives way to the preview", not popup.locator(".page-head .favicon").is_visible())
        main_dur = popup.locator(".page-head .page-thumb .duration")
        c("YouTube: the page card shows the video duration", main_dur.count() == 1 and main_dur.inner_text() == "0:04",
          main_dur.inner_text() if main_dur.count() else "none")
        popup.hover(".page-head .page-thumb")
        st = poll(pop_state, lambda s: s["open"], timeout=3)
        c("YouTube: hovering the page card opens the larger preview", st["open"] and st["tag"] == "IMG", str(st))
        unhover()
        shot(popup, "08-youtube.png")
        yt.evaluate("() => window.__more()")  # the page loads more cards (scrolling)
        grown = poll(yt_rows, lambda v: len(v) == 4, timeout=8)
        c("YouTube: videos that load while the popup is open join the list, on top",
          len(grown) == 4 and grown[0] == ["YouTube", "Vídeo que apareceu ao rolar", "0:45"], str(grown[:1]))
        popup.click(".media-row:nth-child(1) button")
        err = popup.locator(".media-row:nth-child(1) .media-error")
        poll(lambda: err.count(), lambda v: v == 1, timeout=8)
        c("YouTube: a listed video goes out through the bridge (closed here)",
          err.count() == 1 and "fechado" in err.inner_text(), err.inner_text() if err.count() else "no message")
        shot(popup, "08b-youtube-more.png")
    else:
        checks.skip("YouTube look-alike", "python package `cryptography` missing")

    # 13. Navigation clears the list, badge and active icon.
    page.goto(SITE + "/empty")
    cleared = poll(lambda: items(tab_id), lambda v: v == [], timeout=6)
    c("navigation clears the tab's media list", cleared == [], str(cleared))
    c("navigation clears the badge", poll(lambda: badge(tab_id), lambda v: v == "") == "", badge(tab_id))
    c("plain page without media: icon inactive", poll(lambda: icon_state(tab_id), lambda v: v == "inactive") == "inactive", str(icon_state(tab_id)))

    # 14. Closing the tab drops its stored list.
    page.goto(PAGE_URL)
    page.wait_for_function("() => window.__done === true", timeout=15000)
    poll(lambda: items(tab_id), lambda v: len(v) > 0, timeout=8)
    page.close()
    gone = poll(lambda: sw_eval("async (id) => Object.keys(await chrome.storage.session.get('media:' + id)).length", tab_id), lambda v: v == 0, timeout=5)
    c("closing the tab removes its stored list", gone == 0, str(gone))

    # 15. Long sessions (an infinite feed): the per-tab list stays capped and small.
    flood = watch(ctx.new_page())
    flood.goto(SITE + "/flood?n=200")
    flood.wait_for_function("() => window.__done === true", timeout=60000)
    flood_tab = tab_id_for(SITE + "/flood")
    t0 = time.time()
    got = poll(lambda: items(flood_tab), lambda v: len(v) == 50 and any(e["url"].endswith("/199.mp4") for e in v), timeout=20)
    settle = time.time() - t0
    kept = sorted(int(e["url"].rsplit("/", 1)[1].split(".")[0]) for e in got)
    c("200 media on one page: the list keeps only the newest 50", len(got) == 50 and kept[0] >= 150 and kept[-1] == 199, f"{len(got)} items, {kept[:1]}..{kept[-1:]}")
    used = sw_eval("async (id) => chrome.storage.session.getBytesInUse('media:' + id)", flood_tab)
    c("the capped list stays small in storage", used < 120_000, f"{used} bytes")
    c("badge shows the capped count", poll(lambda: badge(flood_tab), lambda v: v == "50") == "50", badge(flood_tab))
    print(f"  flood: 200 media, list settled {settle:.1f}s after the page finished, {used} bytes stored")
    flood.close()

    relevant = [e for e in page_errors if "favicon" not in e and "ERR_CONNECTION_REFUSED" not in e]
    c("no errors in extension pages", not relevant, "; ".join(relevant[:5]))


def _transient(c, popup, open_popup, row_css, AUDIO, count, wait_request, shot):
    popup.set_viewport_size({"width": 600, "height": 760})
    row = row_css(AUDIO)
    c("transient: a waveform button right of Baixar on each row",
      popup.locator(".media-row .transient-open").count() == popup.locator(".media-row").count()
      and popup.eval_on_selector(row + " .transient-open", "b => b.previousElementSibling?.classList.contains('btn')"))
    n = count("/transient/prepare")
    popup.locator(row + " .transient-open").click()
    req = wait_request("/transient/prepare", n)
    body = (req or {}).get("body") or {}
    c("transient: prepare asks Cachalot for the row's media with its headers",
      body.get("url") == CDN + "/media/song.mp3" and body.get("headers", {}).get("Referer", "").startswith(SITE), str(body))
    c("transient: prepare carries the site's cookies", len(body.get("cookies", [])) == 2, str(body.get("cookies")))
    c("transient: the card turns into the view and the popup widens", popup.evaluate(
        "() => document.body.classList.contains('has-transient') && document.body.offsetWidth >= 590"
        " && !!document.querySelector('.media-row.is-transient .transient')"))
    overlay = popup.locator(".tr-overlay-text").inner_text()
    c("transient: shows the audio being prepared", any(w in overlay for w in ("Preparando", "Baixando", "Carregando", "Detectando")), overlay)
    popup.wait_for_selector(".transient.is-ready", timeout=20000)
    view = ".transient"

    def ds(key):
        return popup.eval_on_selector(view, f"n => n.dataset.{key}")

    def dividers_now():
        return json.loads(ds("dividers"))

    c("transient: title from Cachalot at the top left", popup.locator(".tr-title").inner_text() == "Loop de teste",
      popup.locator(".tr-title").inner_text())
    info = popup.locator(".tr-info").inner_text()
    c("transient: tempo detected (120 BPM)", any(f"{b} BPM" in info for b in (119, 120, 121)), info)
    shot(popup, "05a-transient.png")
    c("transient: a new song opens on 1:1", popup.get_attribute(".tr-grid-btn:text-is('1:1')", "aria-pressed") == "true")
    # "Transient detection", right of Loop: always off at first; off, every cut sits exactly on the tempo's grid
    det = ".tr-controls-top > .tr-detect input[type=checkbox]"
    c("transient: Transient detection checkbox right of Loop, off", popup.locator(det).count() == 1
      and not popup.locator(det).is_checked() and "Transient detection" in popup.locator(".tr-detect").inner_text()
      and popup.eval_on_selector(".tr-detect", "e => e.getBoundingClientRect().left")
      > popup.eval_on_selector(".tr-loop", "e => e.getBoundingClientRect().right"))
    c("transient: without the detection the sensitivity and the recut are hidden",
      popup.locator(".tr-sens").is_hidden() and popup.locator(".tr-recut").is_hidden())
    left = lambda sel: popup.eval_on_selector(sel, "e => e.getBoundingClientRect().left")
    right = lambda sel: popup.eval_on_selector(sel, "e => e.getBoundingClientRect().right")
    c("transient: Show slices right of Loop (on), the sensitivity right after the recut button",
      popup.locator(".tr-slices input").is_checked() and left(".tr-slices") > right(".tr-loop")
      and popup.locator(".tr-controls-top > .tr-recut + .tr-sens").count() == 1)
    # renaming the song in the view
    popup.click(".tr-title")
    popup.keyboard.type("Outro nome")
    popup.keyboard.press("Enter")
    c("transient: the song's name is editable with a click", popup.locator(".tr-title").inner_text() == "Outro nome",
      popup.locator(".tr-title").inner_text())
    popup.click(".tr-title")
    popup.keyboard.press("Delete")
    popup.keyboard.press("Enter")
    c("transient: emptied, the name goes back to Cachalot's", popup.locator(".tr-title").inner_text() == "Loop de teste",
      popup.locator(".tr-title").inner_text())
    # Ctrl + click: the song plays from exactly the point clicked
    cb = popup.locator(".tr-canvas").bounding_box()
    dur = float(ds("duration"))
    before_seek = dividers_now()
    # right on the middle of the song: a divider sits there, with its merge button; with Alt it plays, not merges
    popup.mouse.move(cb["x"] + cb["width"] * 0.5, cb["y"] + cb["height"] / 2)
    popup.keyboard.down("Alt")
    popup.mouse.move(cb["x"] + cb["width"] * 0.5 + 1, cb["y"] + cb["height"] / 2)
    popup.mouse.click(cb["x"] + cb["width"] * 0.5, cb["y"] + cb["height"] / 2)
    popup.keyboard.up("Alt")
    popup.wait_for_timeout(150)
    pr = ds("playRange") or ""
    c("transient: Alt+click plays the whole song from the point clicked", pr == f"0,{dur}" or pr.startswith("0,"), pr)
    popup.locator(".tr-play").click()  # pause
    paused = float(ds("paused") or -1)
    c("transient: ...from about the middle, nothing merged", abs(paused - dur * 0.5) < 1.5 and dividers_now() == before_seek,
      f"{paused} {dur}")
    # Show slices off: no sections over the waveform, any click plays the song from there, on to its end
    popup.locator(".tr-slices").click()
    c("transient: Show slices off hides the sections", "is-sliceless" in (popup.get_attribute(view, "class") or ""))
    popup.mouse.click(cb["x"] + cb["width"] * 0.25, cb["y"] + cb["height"] / 2)
    popup.wait_for_timeout(150)
    c("transient: with the slices hidden a click plays the whole song", (ds("playRange") or "").startswith("0,")
      and float((ds("playRange") or "0,0").split(",")[1]) == dur, ds("playRange"))
    popup.locator(".tr-play").click()
    popup.locator(".tr-slices").click()
    c("transient: Show slices back on", popup.locator(".tr-slices input").is_checked()
      and "is-sliceless" not in (popup.get_attribute(view, "class") or ""))
    # leave nothing playing or paused: a click plays a section (clearing the pause), a second one stops it
    vs0, ve0 = map(float, ds("view").split(","))
    d0 = dividers_now()
    k0 = max(range(len(d0) - 1), key=lambda k: d0[k + 1] - d0[k])  # the widest section, clicked in its middle
    x0 = cb["x"] + ((d0[k0] + d0[k0 + 1]) / 2 - vs0) / (ve0 - vs0) * cb["width"]
    for _ in range(2):
        popup.mouse.click(x0, cb["y"] + cb["height"] / 2)
        popup.wait_for_timeout(700)
    c("transient: nothing playing or paused after the seek checks", not ds("playing") and not ds("paused"),
      f"{ds('playing')} {ds('paused')}")
    popup.evaluate("() => document.activeElement && document.activeElement.blur()")
    inner = dividers_now()[1:-1]
    gaps = [b - a for a, b in zip(inner, inner[1:])]
    c("transient: without the detection 1:1 cuts exactly on the grid (equal bars)",
      len(gaps) >= 6 and max(gaps) - min(gaps) < 3e-4, str(gaps))
    popup.locator(".tr-grid-btn:text-is('Auto')").click()
    c("transient: picking Auto turns the detection on, the sensitivity and the recut show up", popup.locator(det).is_checked()
      and popup.locator(".tr-sens input").is_visible() and popup.locator(".tr-recut").is_visible()
      and left(".tr-sens") > right(".tr-recut"))
    popup.locator(".tr-detect").click()
    c("transient: turning it off on Auto goes back to 1:1", not popup.locator(det).is_checked()
      and popup.get_attribute(".tr-grid-btn:text-is('1:1')", "aria-pressed") == "true")
    popup.locator(".tr-detect").click()
    c("transient: with the detection on, 1:1 cuts move onto the attacks",
      popup.locator(det).is_checked() and dividers_now()[1:-1] != inner, str(dividers_now()[1:4]))

    def set_sens(value):
        popup.eval_on_selector(".tr-sens input", "(i, v) => { i.value = String(v); i.dispatchEvent(new Event('input')); }", value)
        popup.wait_for_timeout(150)
        return int(ds("sections"))

    def pick_grid(label):
        popup.locator(f".tr-grid-btn:text-is('{label}')").click()
        return int(ds("sections"))

    bars = pick_grid("1:1")
    beats = pick_grid("1:4")
    set_sens(95)  # the hats on the eighths are faint: only a sensitive detection sees them
    eighths = pick_grid("1:8")
    grid32 = pick_grid("1:32")
    grid64 = pick_grid("1:64")
    set_sens(50)
    c("transient: 1:32 and 1:64 are offered and cut at least as finely as 1:8",
      grid64 >= grid32 >= eighths and popup.locator(".tr-grid-btn").all_inner_texts()
      == ["32:1", "16:1", "8:1", "4:1", "2:1", "1:1", "1:2", "1:4", "1:8", "1:16", "1:32", "1:64", "Auto"],
      f"{eighths} {grid32} {grid64}")
    tops = popup.eval_on_selector_all(".tr-grid-btn", "bs => bs.map(b => Math.round(b.getBoundingClientRect().top))")
    c("transient: every division sits in one row, below the sensitivity, Loop and tempo line",
      popup.locator(".tr-grid").count() == 1 and len(set(tops)) == 1
      and popup.locator(".tr-controls-top > .tr-sens").count() == 1 and popup.locator(".tr-controls-top > .tr-loop").count() == 1
      and popup.eval_on_selector(".tr-controls-top", "e => e.getBoundingClientRect().bottom") <= min(tops), str(tops))
    # 8 bars from 0.37 s: 4:1 cuts at 0.37 (after the intro), 8.37 and 16.37 (the tail) -> 4 sections
    four = pick_grid("4:1")
    c("transient: 4:1 makes sections of four bars", four == 4, str(four))
    auto = pick_grid("Auto")
    auto_cuts = dividers_now()[1:-1]
    bar_starts = [0.37 + 2 * k for k in range(8)]
    c("transient: Auto marks the bars first (every bar starts a section)",
      all(any(abs(t - b) < 0.01 for t in auto_cuts) for b in bar_starts), str(auto_cuts[:12]))
    # the loop: 0.37 s of quiet, 8 bars at 120 BPM (2 s each), 1 s of tail -> the grid fills all of it
    c("transient: 1:1 makes one section per bar (plus intro and tail)", bars == 10, str(bars))
    c("transient: 1:4 makes one section per beat", beats == 35, str(beats))
    c("transient: finer grids give more sections", eighths > beats > bars, f"{bars} {beats} {eighths}")
    c("transient: the chosen grid is pressed", popup.get_attribute(".tr-grid-btn:text-is('Auto')", "aria-pressed") == "true")

    pick_grid("Auto")
    low, mid, high = set_sens(5), set_sens(50), set_sens(100)
    c("transient: sensitivity changes the cuts live (weak transients only when sensitive)", low < high and low <= mid <= high,
      f"{low} {mid} {high}")
    pick_grid("1:4")
    set_sens(50)

    canvas = popup.locator(".tr-canvas")
    box = canvas.bounding_box()
    duration = float(ds("duration"))
    y = box["y"] + box["height"] / 2

    def x_of(t):
        return box["x"] + t / duration * box["width"]

    dividers = dividers_now()
    # hover the 3rd section: download and disable buttons appear on it
    mid_t = (dividers[2] + dividers[3]) / 2
    popup.mouse.move(x_of(mid_t), y)
    popup.wait_for_selector(".tr-tools:not([hidden])", timeout=3000)
    c("transient: hovering a section shows download, split, double, reset and disable", popup.locator(".tr-tools .tr-tool").count() == 5)
    shot(popup, "05b-transient-hover.png")
    # no format remembered: downloading asks MP3 / WAV / FLAC, with "Lembrar escolha"; Esc gives up
    n = count("/transient/export")
    popup.locator(".tr-tools .tr-tool").first.click()
    popup.wait_for_selector(".tr-format", timeout=3000)
    c("transient: download asks the format (MP3, WAV, FLAC) with a remember checkbox",
      popup.locator(".tr-format-btn").all_inner_texts() == ["MP3", "WAV", "FLAC"]
      and "Lembrar escolha" in popup.locator(".tr-format-remember").inner_text(), popup.locator(".tr-format").inner_text())
    shot(popup, "05b2-transient-format.png")
    popup.keyboard.press("Escape")
    popup.wait_for_timeout(300)
    c("transient: Esc closes the format popup without saving", popup.locator(".tr-format").count() == 0
      and count("/transient/export") == n)
    popup.mouse.move(x_of(mid_t), y + 2)
    popup.wait_for_selector(".tr-tools:not([hidden])", timeout=3000)
    popup.locator(".tr-tools .tr-tool").first.click()
    popup.wait_for_selector(".tr-format", timeout=3000)
    popup.locator(".tr-format-remember input").check()
    popup.locator(".tr-format-btn:text-is('FLAC')").click()
    req = wait_request("/transient/export", n)
    eb = (req or {}).get("body") or {}
    seg = (eb.get("segments") or [{}])[0]
    c("transient: download of one section sends just it, numbered by position",
      eb.get("folder") is False and len(eb.get("segments") or []) == 1 and seg.get("number") == 3
      and abs(seg.get("start", 0) - dividers[2]) < 1e-3 and abs(seg.get("end", 0) - dividers[3]) < 1e-3, str(eb))
    c("transient: the chosen format goes with it, remembered when ticked",
      eb.get("format") == "flac" and eb.get("remember") is True, str({k: eb.get(k) for k in ("format", "remember")}))
    popup.wait_for_selector(".tr-foot-text.is-ok", timeout=5000)
    c("transient: confirms the saved file", "Salvo" in popup.locator(".tr-foot-text").inner_text(), popup.locator(".tr-foot-text").inner_text())

    total = int(ds("sections"))
    popup.mouse.move(x_of(mid_t), y + 3)
    popup.wait_for_selector(".tr-tools:not([hidden])", timeout=3000)
    popup.locator(".tr-tools .tr-toggle").click()
    c("transient: disabling a section leaves it out", int(ds("active")) == total - 1, f"{ds('active')} / {total}")
    c("transient: Baixar todos counts the active ones", popup.locator(".tr-all").inner_text().strip() == f"Baixar {total - 1}",
      popup.locator(".tr-all").inner_text())
    n = count("/transient/export")
    popup.locator(".tr-all").click()
    req = wait_request("/transient/export", n)
    eb = (req or {}).get("body") or {}
    segs = eb.get("segments") or []
    c("transient: Baixar todos sends every active section to one folder, numbered 1…N",
      eb.get("folder") is True and len(segs) == total - 1 and [s.get("number") for s in segs] == list(range(1, total))
      and all(abs(s["start"] - dividers[2]) > 1e-3 for s in segs), f"{len(segs)} segments")
    c("transient: a remembered format is used without asking again",
      eb.get("format") == "flac" and not eb.get("remember") and popup.locator(".tr-format").count() == 0, str(eb.get("format")))
    popup.wait_for_selector(".tr-foot-folder:not([hidden])", timeout=5000)
    n = count("/transient/open")
    popup.locator(".tr-foot-folder").click()
    c("transient: the folder button asks Cachalot to open it", wait_request("/transient/open", n) is not None)

    # the "music starts here" flag in the ruler: dragging it moves bar 1, the grid follows and the intro is one section
    origin0 = float(ds("flag"))
    c("transient: the start flag sits at the start of the audio, not on a detected start", origin0 == 0, str(origin0))
    yf = box["y"] + box["height"] - 6
    xf = x_of(origin0) + 6
    popup.mouse.move(xf, yf)
    popup.keyboard.down("Alt")
    popup.mouse.down()
    popup.mouse.move(xf + 15, yf, steps=2)
    popup.mouse.move(xf + 30, yf, steps=2)
    popup.mouse.up()
    popup.keyboard.up("Alt")
    origin1 = float(ds("flag"))
    marked = dividers_now()
    beat_s = 0.5
    c("transient: dragging the flag moves the start", abs(origin1 - (origin0 + 30 / box["width"] * duration)) < 0.02,
      f"{origin0:.3f} -> {origin1:.3f}")
    c("transient: the sections start on the flag (one intro section before it, 1:4 counted from it)",
      abs(marked[1] - origin1) < 1e-3 and abs(marked[2] - origin1 - beat_s) < 0.1, str(marked[:4]))
    shot(popup, "05b3-transient-start.png")
    popup.mouse.dblclick(x_of(origin1) + 6, yf)
    popup.wait_for_timeout(300)
    c("transient: a double click on the flag puts it back at the start of the audio",
      float(ds("flag")) == 0 and dividers_now() == dividers, ds("flag"))

    # drag the 5th divider 10 px to the right (Alt: no snapping; the next one is a beat, ~16 px, away)
    # (grabbed above the middle: the middle of a divider holds its merge button)
    d_index = 4
    x0 = x_of(dividers[d_index])
    yd = box["y"] + 40
    popup.mouse.move(x0, yd)
    popup.keyboard.down("Alt")
    popup.mouse.down()
    popup.mouse.move(x0 + 5, yd, steps=2)
    popup.mouse.move(x0 + 10, yd, steps=2)
    popup.mouse.up()
    popup.keyboard.up("Alt")
    moved = dividers_now()
    expected = dividers[d_index] + 10 / box["width"] * duration
    c("transient: a divider drags to where the mouse leaves it", abs(moved[d_index] - expected) < 0.05,
      f"{dividers[d_index]:.3f} -> {moved[d_index]:.3f} (expected {expected:.3f})")
    before = len(moved)
    gap_t = (moved[6] + moved[7]) / 2
    popup.keyboard.down("Alt")
    popup.mouse.dblclick(x_of(gap_t), yd)
    popup.keyboard.up("Alt")
    c("transient: a double click adds a divider", len(dividers_now()) == before + 1, str(len(dividers_now())))
    popup.mouse.dblclick(x_of(gap_t), yd)
    c("transient: a double click on a divider removes it", len(dividers_now()) == before, str(len(dividers_now())))

    # reset: the dragged section goes back to its detected size; Ctrl+Z / Ctrl+Shift+Z walk the edits
    # section 4 (its end is the dragged divider; section 5 is only ~6 px wide now)
    popup.mouse.move(x_of((moved[d_index - 1] + moved[d_index]) / 2), y)
    popup.wait_for_selector(".tr-tools:not([hidden])", timeout=3000)
    reset_btn = popup.locator(".tr-tools .tr-reset")
    c("transient: hover shows reset between download and disable",
      popup.eval_on_selector(".tr-tools", "t => [...t.children].map(b => b.classList.contains('tr-reset')).join()") == "false,false,false,true,false"
      and reset_btn.is_enabled())
    reset_btn.click()
    c("transient: reset puts the section back at its original size",
      abs(dividers_now()[d_index] - dividers[d_index]) < 1e-3, f"{dividers_now()[d_index]} vs {dividers[d_index]}")
    popup.keyboard.press("Control+z")
    c("transient: Ctrl+Z undoes the reset", abs(dividers_now()[d_index] - moved[d_index]) < 1e-3, str(dividers_now()[d_index]))
    popup.keyboard.press("Control+Shift+z")
    c("transient: Ctrl+Shift+Z redoes it", abs(dividers_now()[d_index] - dividers[d_index]) < 1e-3, str(dividers_now()[d_index]))
    popup.keyboard.press("Control+z")
    popup.keyboard.press("Control+z")
    c("transient: Ctrl+Z goes further back (the double-click edits)", len(dividers_now()) == before + 1, str(len(dividers_now())))
    popup.keyboard.press("Control+Shift+z")
    popup.keyboard.press("Control+Shift+z")
    c("transient: …and redo comes back to the latest state", abs(dividers_now()[d_index] - dividers[d_index]) < 1e-3
      and len(dividers_now()) == before)
    popup.keyboard.press("Control+z")  # keep the drag for the reopen check below
    moved = dividers_now()

    # ÷2 and ×2 in the hover buttons (on bars: wide enough to hover each half)
    pick_grid("1:1")
    bars_div = dividers_now()
    sections_before = int(ds("sections"))
    s_a, s_b = bars_div[3], bars_div[4]
    popup.mouse.move(x_of((s_a + s_b) / 2 - 0.3), y + 20)
    popup.wait_for_selector(".tr-tools:not([hidden])", timeout=3000)
    popup.locator(".tr-tools .tr-split").click()
    halves = dividers_now()
    c("transient: split cuts the section in two equal halves", int(ds("sections")) == sections_before + 1
      and any(abs(t - (s_a + s_b) / 2) < 1e-3 for t in halves), str(len(halves)))
    popup.mouse.move(x_of(s_a + (s_b - s_a) / 4), y + 20)
    popup.wait_for_selector(".tr-tools:not([hidden])", timeout=3000)
    popup.locator(".tr-tools .tr-double").click()
    c("transient: x2 doubles it back", int(ds("sections")) == sections_before
      and not any(abs(t - (s_a + s_b) / 2) < 1e-3 for t in dividers_now()), ds("sections"))
    popup.mouse.move(x_of((s_a + s_b) / 2), y + 20)
    popup.wait_for_selector(".tr-tools:not([hidden])", timeout=3000)
    popup.locator(".tr-tools .tr-double").click()
    doubled = dividers_now()
    c("transient: x2 on a bar makes it two bars long", any(abs(t - (s_a + 2 * (s_b - s_a))) < 0.02 for t in doubled)
      and not any(abs(t - s_b) < 1e-3 for t in doubled), str([round(t, 2) for t in doubled[:8]]))
    for _ in range(3):
        popup.keyboard.press("Control+z")
    pick_grid("1:4")
    c("transient: Ctrl+Z undoes them all", dividers_now() == moved, ds("sections"))

    # merge: near a divider a button appears on its middle; it joins the two sections
    sections_before = int(ds("sections"))
    xm = x_of(moved[20])
    popup.mouse.move(xm + 2, y)
    popup.wait_for_selector(".tr-merge:not([hidden])", timeout=3000)
    box_m = popup.locator(".tr-merge").bounding_box()
    c("transient: the merge button sits centered on the divider",
      abs(box_m["x"] + box_m["width"] / 2 - xm) < 1.5 and abs(box_m["y"] + box_m["height"] / 2 - (box["y"] + 16 + (box["height"] - 31) / 2)) < 1.5,
      str(box_m))
    shot(popup, "05g-transient-merge.png")
    popup.locator(".tr-merge").click()
    after_merge = dividers_now()
    c("transient: merge joins the two sections", int(ds("sections")) == sections_before - 1
      and all(abs(t - moved[20]) > 1e-3 for t in after_merge), ds("sections"))
    popup.mouse.move(x_of((moved[18] + moved[19]) / 2), y)
    c("transient: the merge button stays hidden away from dividers", popup.locator(".tr-merge").is_hidden())
    popup.keyboard.press("Control+z")
    c("transient: Ctrl+Z splits them again", int(ds("sections")) == sections_before, ds("sections"))

    # drag across sections 9-12 to select them; the hover buttons then act on all of them
    active_before = int(ds("active"))
    popup.mouse.move(x_of((moved[8] + moved[9]) / 2), y)
    popup.mouse.down()
    popup.mouse.move(x_of((moved[10] + moved[11]) / 2), y, steps=4)
    popup.mouse.move(x_of((moved[11] + moved[12]) / 2), y, steps=4)
    popup.mouse.up()
    c("transient: dragging selects the sections it crosses", ds("selected") == "4", ds("selected"))
    popup.mouse.move(x_of((moved[9] + moved[10]) / 2), y + 2)
    popup.wait_for_selector(".tr-tools:not([hidden])", timeout=3000)
    shot(popup, "05d-transient-selection.png")
    n = count("/transient/export")
    popup.locator(".tr-tools .tr-tool").first.click()
    req = wait_request("/transient/export", n)
    eb = (req or {}).get("body") or {}
    segs = eb.get("segments") or []
    c("transient: download on a selection saves each section as its own file",
      eb.get("folder") is False and [s.get("number") for s in segs] == [9, 10, 11, 12]
      and all(abs(s["start"] - moved[s["number"] - 1]) < 1e-3 and abs(s["end"] - moved[s["number"]]) < 1e-3 for s in segs), str(eb))
    popup.wait_for_selector(".tr-foot-text.is-ok", timeout=5000)
    c("transient: confirms the files", "4 arquivos" in popup.locator(".tr-foot-text").inner_text(), popup.locator(".tr-foot-text").inner_text())
    popup.mouse.move(x_of((moved[9] + moved[10]) / 2), y)
    popup.wait_for_selector(".tr-tools:not([hidden])", timeout=3000)
    popup.locator(".tr-tools .tr-toggle").click()
    c("transient: disable on a selection disables all of it", int(ds("active")) == active_before - 4, f"{ds('active')} vs {active_before}")
    popup.keyboard.press("Control+z")
    c("transient: …and Ctrl+Z brings them back", int(ds("active")) == active_before, ds("active"))
    popup.mouse.click(x_of((moved[14] + moved[15]) / 2), y)
    c("transient: a plain click clears the selection", ds("selected") == "0", ds("selected"))

    # Loop: the clicked section keeps playing round; off, it stops at its end
    popup.wait_for_timeout(300)
    if ds("playing"):
        popup.mouse.click(x_of((moved[14] + moved[15]) / 2), y)  # the click above started it: stop
        popup.wait_for_timeout(400)
    c("transient: Loop checkbox next to the other controls", popup.locator(".tr-controls .tr-loop input[type=checkbox]").count() == 1)
    popup.locator(".tr-loop").click()
    popup.mouse.click(x_of((moved[14] + moved[15]) / 2), y)
    popup.wait_for_timeout(400)
    section_len = moved[15] - moved[14]
    popup.wait_for_timeout(int(section_len * 3000))
    c("transient: with Loop on the section keeps playing past its end", ds("playing") == "loop", str(ds("playing")))
    # resizing the looping section: the loop takes the new end at once (the end divider dragged 5 px left)
    xe = x_of(moved[15])
    popup.mouse.move(xe, yd)
    popup.keyboard.down("Alt")
    popup.mouse.down()
    popup.mouse.move(xe - 3, yd, steps=2)
    popup.mouse.move(xe - 5, yd, steps=2)
    popup.mouse.up()
    popup.keyboard.up("Alt")
    new_end = dividers_now()[15]
    pr = [float(x) for x in (ds("playRange") or "0,0").split(",")]
    c("transient: the loop follows the section's new size exactly",
      ds("playing") == "loop" and abs(pr[0] - moved[14]) < 1e-3 and abs(pr[1] - new_end) < 1e-3 and new_end < moved[15] - 0.05,
      f"{pr} vs {moved[14]:.4f}-{new_end:.4f}")
    popup.keyboard.press("Control+z")
    pr = [float(x) for x in (ds("playRange") or "0,0").split(",")]
    c("transient: and Ctrl+Z gives the loop its old end back", abs(pr[1] - moved[15]) < 1e-3, str(pr))
    popup.locator(".tr-loop").click()
    popup.wait_for_timeout(int(section_len * 1000) + 500)
    c("transient: turning Loop off lets it end", not ds("playing"), str(ds("playing")))
    # the play / pause button, left of the title
    c("transient: play button left of the title", popup.eval_on_selector(".tr-head", "h => h.firstElementChild.classList.contains('tr-play')"))
    popup.locator(".tr-play").click()
    popup.wait_for_timeout(500)
    c("transient: play plays the song and turns into pause", ds("playing") == "once" and ds("playRange").startswith("0,")
      and "Pausar" in popup.get_attribute(".tr-play", "title"), f"{ds('playing')} {ds('playRange')}")
    popup.locator(".tr-play").click()
    paused_at = float(ds("paused") or 0)
    c("transient: pause stops and keeps the place", not ds("playing") and paused_at > 0.3
      and "Continuar" in popup.get_attribute(".tr-play", "title"), f"{ds('playing')} at {paused_at}")
    popup.wait_for_timeout(300)
    popup.locator(".tr-play").click()
    popup.wait_for_timeout(200)
    c("transient: play again goes on from there", ds("playing") == "once" and not ds("paused"), f"{ds('playing')} {ds('paused')}")
    popup.locator(".tr-play").click()

    c("transient: Loop is remembered", popup.evaluate(
        "async () => (await chrome.storage.local.get('transientSettings')).transientSettings.loop") is False)
    popup.mouse.move(x_of(duration / 2), y)
    popup.mouse.wheel(0, -400)
    popup.wait_for_timeout(150)
    c("transient: the scroll wheel zooms the waveform", popup.eval_on_selector(view, "n => n.classList.contains('is-zoomed')"))
    shot(popup, "05c-transient-zoomed.png")

    # fades: on the hovered section, the ■ at the top edge sets the length, the ● on the curve its shape
    vs, ve = (float(x) for x in ds("view").split(","))

    def xz(t):
        return box["x"] + (t - vs) / (ve - vs) * box["width"]

    top = box["y"] + 16  # LANE_TOP
    bottom = box["y"] + box["height"] - 15  # LANE_BOTTOM
    inside = [k for k in range(len(moved) - 1) if moved[k] > vs + 0.3 and moved[k + 1] < ve - 0.3 and moved[k + 1] - moved[k] > 0.4]
    k = inside[len(inside) // 2]
    s0, s1 = moved[k], moved[k + 1]
    popup.mouse.move((xz(s0) + xz(s1)) / 2, y)
    popup.wait_for_timeout(100)
    shot(popup, "05e-transient-fade-handles.png")
    popup.mouse.move(xz(s0) + 5, top + 6)
    popup.mouse.down()
    popup.mouse.move(xz(s0) + 15, top + 6, steps=3)
    popup.mouse.move(xz(s0) + 26, top + 6, steps=3)
    popup.mouse.up()
    fades = json.loads(ds("fades"))
    fade = next(iter(fades.values()), {})
    expected_len = 21 / box["width"] * (ve - vs)
    c("transient: dragging the square handle at a section's start sets its fade-in length",
      len(fades) == 1 and abs(fade.get("in", 0) - expected_len) < 0.02 and fade.get("inCurve") == 0, f"{fades} vs {expected_len:.3f}")
    waveH = bottom - top
    curve_x = xz(s0 + fade.get("in", 0) / 2)
    popup.mouse.move(curve_x, bottom - 0.5 * waveH)
    popup.mouse.down()
    popup.mouse.move(curve_x, bottom - 0.5 * waveH - 15, steps=3)
    popup.mouse.move(curve_x, bottom - 0.5 * waveH - 30, steps=3)
    popup.mouse.up()
    fade = next(iter(json.loads(ds("fades")).values()), {})
    c("transient: dragging the curve dot up makes the curve more aggressive", abs(fade.get("inCurve", 0) - 0.5) < 0.05, str(fade))
    popup.mouse.move(xz(s1) - 5, top + 6)
    popup.mouse.down()
    popup.mouse.move(xz(s1) - 20, top + 6, steps=4)
    popup.mouse.up()
    fade = next(iter(json.loads(ds("fades")).values()), {})
    c("transient: the square handle at the end sets the fade-out", fade.get("out", 0) > 0.1, str(fade))
    shot(popup, "05f-transient-fades.png")
    popup.mouse.move((xz(s0) + xz(s1)) / 2, bottom - 20)
    popup.wait_for_selector(".tr-tools:not([hidden])", timeout=3000)
    n = count("/transient/export")
    popup.locator(".tr-tools .tr-tool").first.click()
    req = wait_request("/transient/export", n)
    seg = (((req or {}).get("body") or {}).get("segments") or [{}])[0]
    c("transient: the download carries the section's fades",
      abs(seg.get("fadeIn", 0) - fade["in"]) < 1e-6 and abs(seg.get("fadeInCurve", 0) - fade["inCurve"]) < 1e-6
      and abs(seg.get("fadeOut", 0) - fade["out"]) < 1e-6, str(seg))
    popup.keyboard.press("Control+z")
    fade = next(iter(json.loads(ds("fades")).values()), {})
    c("transient: Ctrl+Z undoes a fade change", fade.get("out", 1) == 0 and fade.get("in", 0) > 0, str(fade))
    popup.mouse.dblclick(xz(s0 + fade["in"]), top + 6)
    c("transient: double click on the square handle removes the fade", json.loads(ds("fades")) == {}, ds("fades"))
    popup.keyboard.press("Control+z")
    c("transient: …and Ctrl+Z brings it back", len(json.loads(ds("fades"))) == 1, ds("fades"))

    # the right button drags the waveform sideways
    popup.mouse.move(box["x"] + box["width"] / 2, y)
    popup.mouse.down(button="right")
    popup.mouse.move(box["x"] + box["width"] / 2 - 60, y, steps=4)
    popup.mouse.move(box["x"] + box["width"] / 2 - 120, y, steps=4)
    popup.mouse.up(button="right")
    vs2, ve2 = (float(x) for x in ds("view").split(","))
    c("transient: dragging with the right button moves the view", vs2 > vs + 0.5 and abs((ve2 - vs2) - (ve - vs)) < 1e-6,
      f"{vs:.2f}-{ve:.2f} -> {vs2:.2f}-{ve2:.2f}")
    kept_fades = ds("fades")

    # the overview: the whole song below, a quarter of the height; its window shows and moves the view
    ov = popup.locator(".tr-overview-canvas").bounding_box()
    c("transient: overview waveform below, a quarter of the height", ov is not None and abs(ov["height"] - box["height"] / 4) <= 1.5
      and ov["y"] > box["y"] + box["height"] - 1, str(ov))
    vs, ve = (float(x) for x in ds("view").split(","))
    oxs = lambda t: ov["x"] + t / duration * ov["width"]  # noqa: E731
    mid_win = (oxs(vs) + oxs(ve)) / 2
    popup.mouse.move(mid_win, ov["y"] + ov["height"] / 2)
    popup.mouse.down()
    popup.mouse.move(mid_win + 20, ov["y"] + ov["height"] / 2, steps=3)
    popup.mouse.move(mid_win + 40, ov["y"] + ov["height"] / 2, steps=3)
    popup.mouse.up()
    vs2, ve2 = (float(x) for x in ds("view").split(","))
    moved_by = 40 / ov["width"] * duration
    c("transient: dragging the overview window moves the view", abs((vs2 - vs) - moved_by) < 0.05 and abs((ve2 - vs2) - (ve - vs)) < 1e-6,
      f"{vs:.2f}-{ve:.2f} -> {vs2:.2f}-{ve2:.2f}")
    popup.mouse.move(oxs(ve2), ov["y"] + ov["height"] / 2)
    popup.mouse.down()
    popup.mouse.move(oxs(ve2) + 30, ov["y"] + ov["height"] / 2, steps=4)
    popup.mouse.up()
    vs3, ve3 = (float(x) for x in ds("view").split(","))
    c("transient: dragging the window's edge zooms (wider view)", abs(vs3 - vs2) < 1e-6 and (ve3 - vs3) > (ve2 - vs2) + 0.5,
      f"{vs2:.2f}-{ve2:.2f} -> {vs3:.2f}-{ve3:.2f}")
    popup.mouse.click(ov["x"] + 5, ov["y"] + ov["height"] / 2)
    vs4, ve4 = (float(x) for x in ds("view").split(","))
    c("transient: a click outside the window brings the view there", vs4 < 0.5, f"{vs4:.2f}-{ve4:.2f}")
    popup.locator(".tr-play").click()
    popup.wait_for_timeout(300)
    shot(popup, "05h-transient-overview.png")
    popup.locator(".tr-play").click()
    kept = ds("dividers")
    kept_grid = popup.locator(".tr-grid-btn[aria-pressed=true]").inner_text()
    popup.wait_for_timeout(400)  # edits are saved 300 ms after the last change

    open_popup()
    popup.wait_for_selector(".transient.is-ready", timeout=15000)
    c("transient: reopened, Transient detection is off again", not popup.locator(det).is_checked())
    popup.locator(".tr-detect").click()
    c("transient: reopening the popup brings the view back with its edits",
      ds("dividers") == kept and int(ds("active")) == int(ds("sections")) - 1 and ds("fades") == kept_fades,
      f"{ds('dividers')[:80]}…")
    c("transient: and with the division chosen for this song",
      popup.get_attribute(f".tr-grid-btn:text-is('{kept_grid}')", "aria-pressed") == "true", kept_grid)
    _transient_tools(c, popup, ds, dividers_now, pick_grid, det)
    popup.locator(".tr-close").click()
    c("transient: closing restores the card and the popup width", popup.evaluate(
        "() => !document.querySelector('.transient') && !document.body.classList.contains('has-transient')"
        " && !document.querySelector('.is-transient')"))
    open_popup()
    c("transient: once closed it stays closed", popup.locator(".transient").count() == 0)
    popup.set_viewport_size({"width": 360, "height": 640})


def _local_file(c, ctx, ext_id, popup_url, watch, count, wait_request, shot):
    """Transient mode on a file of the PC: the header button asks Cachalot to pick one, the editor opens in a tab."""
    pop = watch(ctx.new_page())  # its own page: the popup closes itself once Cachalot has the request
    pop.set_viewport_size({"width": 360, "height": 640})
    pop.goto(popup_url)
    pop.wait_for_selector("body[data-ready='1']", timeout=15000)
    pop.wait_for_function("() => !document.getElementById('transientFile').disabled", timeout=15000)
    c("local file: a button left of 'Abrir o Cachalot' in the header",
      pop.eval_on_selector("#transientFile", "b => b.nextElementSibling?.id === 'showCachalot' && !!b.closest('.top-tools')"))
    n = count("/transient/pick")
    pop.click("#transientFile")
    c("local file: the button asks Cachalot for the Windows picker", wait_request("/transient/pick", n) is not None)
    try:
        pop.wait_for_event("close", timeout=3000)
        closed = True
    except Exception:
        closed = pop.is_closed()
    c("local file: the popup closes (the picker takes the focus)", closed)
    if not pop.is_closed():
        pop.close()

    # what the module does after the pick: Chrome on the bridge's editor page; the extension swaps it for its editor
    tab = watch(ctx.new_page())
    tab.set_viewport_size({"width": 1100, "height": 800})
    target = f"chrome-extension://{ext_id}/pages/transient.html?id=0a1b2c3d4e5f"
    try:
        tab.goto(f"http://127.0.0.1:{BRIDGE_PORT}/transient/editor?id=0a1b2c3d4e5f")
    except Exception:
        pass  # the redirect may abort the first navigation
    try:
        tab.wait_for_url(target, timeout=10000)
    except Exception:
        pass
    c("local file: the bridge's editor page becomes the extension's editor", tab.url == target, tab.url)
    if tab.url != target:
        tab.close()
        return
    tab.wait_for_selector(".transient.is-ready", timeout=20000)
    c("local file: the waveform of the file, with the title Cachalot gave",
      tab.locator(".tr-title").inner_text() == "Faixa local" and tab.locator(".tr-canvas").count() == 1,
      tab.locator(".tr-title").inner_text())
    c("local file: the tab is named after the song", "Faixa local" in tab.title(), tab.title())
    c("local file: the editor uses the tab's width", tab.eval_on_selector(".tr-canvas", "e => e.getBoundingClientRect().width") > 900)
    shot(tab, "05z-transient-local-file.png")
    tab.click(".tr-close")
    try:
        tab.wait_for_event("close", timeout=3000)
    except Exception:
        pass
    c("local file: leaving transient mode closes the tab", tab.is_closed())
    if not tab.is_closed():
        tab.close()


def _transient_tools(c, popup, ds, dividers_now, pick_grid, det):
    """The recut from the transient marks, the tempo typed by hand and moving a section (detection on, at first)."""
    close = lambda a, b, tol=2e-3: len(a) == len(b) and all(abs(x - y) < tol for x, y in zip(a, b))  # noqa: E731

    # recalcular: right of "Transient detection", only with it on; one section per transient mark; Ctrl+Z undoes it
    recut = ".tr-controls-top > .tr-detect + .tr-recut"
    c("transient: recut button (icon) right of Transient detection, enabled with the detection",
      popup.locator(recut).count() == 1 and popup.locator(recut).is_enabled() and popup.locator(recut + " svg").count() == 1)
    pick_grid("1:4")
    before = ds("dividers")
    popup.locator(recut).click()
    c("transient: recut makes the sections from the transient marks (no division pressed)",
      popup.get_attribute(recut, "aria-pressed") == "true" and popup.locator(".tr-grid-btn[aria-pressed=true]").count() == 0
      and ds("dividers") != before, ds("dividers")[:80])
    popup.locator(".tr-undo").click()
    c("transient: undoing the recut brings the dividers and the division back",
      ds("dividers") == before and popup.get_attribute(".tr-grid-btn:text-is('1:4')", "aria-pressed") == "true"
      and popup.get_attribute(recut, "aria-pressed") == "false")
    popup.locator(".tr-detect").click()
    c("transient: turning the detection off goes back to the default division (1:1), recut off",
      not popup.locator(det).is_checked() and popup.get_attribute(".tr-grid-btn:text-is('1:1')", "aria-pressed") == "true"
      and popup.locator(recut).is_hidden())

    # the tempo: a click types it, the grid is redone on it; empty goes back to the detected one
    def gaps():
        inner = dividers_now()[1:-1]
        return [round(b - a, 3) for a, b in zip(inner, inner[1:])]

    popup.locator(".tr-bpm").click()
    popup.locator(".tr-bpm-input").fill("60")
    popup.keyboard.press("Enter")
    info = popup.locator(".tr-info").inner_text()
    c("transient: a typed 60 BPM redoes the grid (bars of 4 s)",
      "60 BPM" in info and sum(abs(g - 4) < 2e-3 for g in gaps()) >= 2 and float(ds("bpm")) == 60, f"{info} {gaps()}")
    popup.locator(".tr-bpm").click()
    popup.locator(".tr-bpm-input").fill("")
    popup.keyboard.press("Enter")
    info = popup.locator(".tr-info").inner_text()
    c("transient: an empty tempo goes back to the detected one",
      any(f"{b} BPM" in info for b in (119, 120, 121)) and sum(abs(g - 2) < 2e-3 for g in gaps()) >= 2, f"{info} {gaps()}")

    # moving a section: the button sits centered right above the hover tools; the section keeps its length, the
    # space it leaves is a new disabled section, what it lands on gives way; it snaps to the grid (Alt: free)
    canvas = popup.locator(".tr-canvas")
    box = canvas.bounding_box()
    popup.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    for _ in range(12):
        popup.mouse.wheel(0, 400)  # all the song in view
        popup.wait_for_timeout(30)
    vs, ve = (float(x) for x in ds("view").split(","))

    def vx(t):
        return box["x"] + (t - vs) / (ve - vs) * box["width"]

    d = dividers_now()
    off = set(json.loads(ds("disabled")))
    # two whole bars in a row (2 s each at 120 BPM), both active: the earlier steps edited some of the others
    i = next(k for k in range(1, len(d) - 2)
             if d[k] >= vs and d[k + 2] <= ve and abs(d[k + 1] - d[k] - 2) < 2e-3 and abs(d[k + 2] - d[k + 1] - 2) < 2e-3
             and k not in off and k + 1 not in off)
    length = d[i + 1] - d[i]
    y = box["y"] + box["height"] / 2

    def grab():
        popup.mouse.move(vx((d[i] + d[i + 1]) / 2), y)
        popup.wait_for_selector(".tr-move:not([hidden])", timeout=3000)
        return popup.locator(".tr-move").bounding_box()

    mb = grab()
    tb = popup.locator(".tr-tools").bounding_box()
    c("transient: the move button sits centered right above the hover tools",
      abs((mb["x"] + mb["width"] / 2) - (tb["x"] + tb["width"] / 2)) < 1.5 and mb["y"] + mb["height"] <= tb["y"] + 0.5
      and tb["y"] - (mb["y"] + mb["height"]) < 6, f"{mb} {tb}")
    sections, active = int(ds("sections")), int(ds("active"))
    shift = 0.5
    px = shift / (ve - vs) * box["width"]
    cx, cy = mb["x"] + mb["width"] / 2, mb["y"] + mb["height"] / 2
    popup.keyboard.down("Alt")  # free: no snap
    popup.mouse.move(cx, cy)
    popup.mouse.down()
    popup.mouse.move(cx + px, cy, steps=6)
    popup.mouse.up()
    popup.keyboard.up("Alt")
    after = dividers_now()
    moved = [(a, b) for a, b in zip(after, after[1:]) if a > d[i] + 0.05 and abs((b - a) - length) < 2e-3]
    c("transient: dragging a section moves it keeping its length; the space left is a new disabled section",
      int(ds("sections")) == sections + 1 and int(ds("active")) == active and moved and any(abs(t - d[i]) < 1e-3 for t in after)
      and all(abs(t - d[i + 1]) > 1e-3 for t in after), f"{d[i]:.3f}-{d[i + 1]:.3f} -> {moved} {sections}/{active} -> {ds('sections')}/{ds('active')}")
    popup.locator(".tr-undo").click()
    c("transient: undoing the move puts it back", close(dividers_now(), d))

    # over the whole next section, a few px short: snaps onto the bar line, the next section is gone under it
    mb = grab()
    cx, cy = mb["x"] + mb["width"] / 2, mb["y"] + mb["height"] / 2
    popup.mouse.move(cx, cy)
    popup.mouse.down()
    popup.mouse.move(cx + (length / (ve - vs)) * box["width"] - 3, cy, steps=8)
    popup.mouse.up()
    c("transient: the drag snaps to the grid; the section it covers goes away and the one it left is disabled",
      close(dividers_now(), d) and int(ds("active")) == active - 1 and i in json.loads(ds("disabled"))
      and i + 1 not in json.loads(ds("disabled")), f"{ds('active')} {ds('disabled')}")
    popup.locator(".tr-undo").click()

    # grouping: sections selected in a row get a button centered on them that joins them (Ctrl+G does the same)
    d = dividers_now()
    # three whole bars in a row (wide enough to click), none disabled
    j = next(k for k in range(1, len(d) - 3)
             if d[k] >= vs and d[k + 3] <= ve and all(abs(d[k + m + 1] - d[k + m] - 2) < 2e-3 for m in range(3))
             and not {k, k + 1, k + 2} & set(json.loads(ds("disabled"))))

    def shift_click(*indexes):
        popup.keyboard.down("Shift")
        for k in indexes:
            popup.mouse.click(vx((d[k] + d[k + 1]) / 2), y)
        popup.keyboard.up("Shift")
        popup.wait_for_timeout(100)

    def select(*indexes):
        if ds("selected") != "0":
            popup.mouse.click(vx((d[j] + d[j + 1]) / 2), y)  # a plain click clears the selection (and plays)
            popup.wait_for_timeout(400)
            if "is-playing" in (popup.get_attribute(".tr-play", "class") or ""):
                popup.locator(".tr-play").click()
        shift_click(*indexes)

    # Ctrl + click: any section when nothing is selected, then only the one right next to the selection
    select()
    def ctrl_click(k):
        popup.keyboard.down("Control")
        popup.mouse.click(vx((d[k] + d[k + 1]) / 2), y)
        popup.keyboard.up("Control")
        popup.wait_for_timeout(100)
    ctrl_click(j)
    c("transient: Ctrl+click with nothing selected selects any section", ds("selected") == "1", ds("selected"))
    ctrl_click(j + 2)
    c("transient: Ctrl+click on a section not next to the selection does nothing", ds("selected") == "1", ds("selected"))
    ctrl_click(j + 1)
    ctrl_click(j + 2)
    c("transient: Ctrl+click adds the sections right next to the selection", ds("selected") == "3", ds("selected"))
    ctrl_click(j + 1)
    c("transient: Ctrl+click does not take one out of the middle", ds("selected") == "3", ds("selected"))
    ctrl_click(j + 2)
    c("transient: Ctrl+click takes one off an end", ds("selected") == "2", ds("selected"))

    select(j, j + 2)
    c("transient: no group button for sections that are not in a row",
      int(ds("selected")) == 2 and popup.locator(".tr-group").is_hidden(), ds("selected"))
    shift_click(j + 1)
    gb = popup.locator(".tr-group").bounding_box() if popup.locator(".tr-group").is_visible() else None
    mid = (vx(d[j]) + vx(d[j + 3])) / 2
    c("transient: three sections in a row selected: the group button sits in the middle of them",
      gb is not None and abs(gb["x"] + gb["width"] / 2 - mid) < 2, f"{gb} {mid}")
    sections = int(ds("sections"))
    popup.locator(".tr-group").click()
    after = dividers_now()
    c("transient: the group button joins them into one section",
      int(ds("sections")) == sections - 2 and any(abs(t - d[j]) < 1e-3 for t in after)
      and any(abs(t - d[j + 3]) < 1e-3 for t in after) and not any(d[j] + 1e-3 < t < d[j + 3] - 1e-3 for t in after)
      and int(ds("selected")) == 1, str(after[:8]))
    popup.locator(".tr-undo").click()
    select(j, j + 1, j + 2)
    popup.keyboard.press("Control+g")
    c("transient: Ctrl+G groups the selection too", int(ds("sections")) == sections - 2, ds("sections"))
    popup.locator(".tr-undo").click()


def _music(c, ctx, popup, open_popup, ext_id, tab_id_for, items, watch, shot, poll, count, wait_request, pop_state, unhover):
    sc_site = f"http://soundcloud.com:{SITE_PORT}"
    music = watch(ctx.new_page())
    music.goto(sc_site + "/artista-teste/musica-atual")
    music.wait_for_function("() => window.__done === true", timeout=15000)
    sc_tab = tab_id_for(sc_site + "/")
    entries = poll(lambda: items(sc_tab), lambda v: any(e.get("meta") for e in v), timeout=10)
    stream = next((e for e in entries if e["kind"] == "hls"), {})
    c("music: the playing stream is sniffed", bool(stream), str([e["url"] for e in entries]))
    c("music: the stream keeps what the page said was playing (Media Session)",
      (stream.get("meta") or {}).get("title") == "Música Atual" and stream["meta"].get("artist") == "Artista Teste"
      and stream["meta"].get("artwork") == sc_site + "/media/cover.png", str(stream.get("meta")))

    popup.bring_to_front()
    open_popup(f"chrome-extension://{ext_id}/popup/popup.html?tab={sc_tab}")

    def rows():
        return popup.eval_on_selector_all(
            ".media-row",
            "rs => rs.map(r => ({ label: r.querySelector('.chip').textContent, name: r.querySelector('.media-name').textContent,"
            " meta: r.querySelector('.media-meta').textContent, duration: (r.querySelector('.duration') || {}).textContent || '',"
            " listen: r.querySelector('.thumb').classList.contains('is-listenable'), preview: r.querySelector('.thumb').dataset.preview || '',"
            " src: (r.querySelector('.thumb-media') || {}).src || '' }))",
        )

    got = poll(rows, lambda v: len(v) >= 3 and all(r["preview"] for r in v), timeout=15)
    by_name = {r["name"]: r for r in got}
    now = by_name.get("Música Atual", {})
    c("music: the stream row shows title, artist and cover", now.get("label") == "Áudio HLS" and now.get("meta", "").startswith("Artista Teste")
      and now.get("src") == sc_site + "/media/cover.png", str(now))
    one = by_name.get("Faixa Um", {})
    c("music: the page's tracks are listed with artist, duration and cover",
      one.get("label") == "SoundCloud" and one.get("meta", "").startswith("Artista Um") and one.get("duration") == "3:05"
      and one.get("src") == sc_site + "/media/cover.png" and "Faixa Dois" in by_name, str(got))
    c("music: stream and tracks can be played", now.get("listen") and one.get("listen"), str(got))
    c("music: the page card shows the page's cover", popup.locator(".page-head .page-thumb.has-media").count() == 1)
    c("music: the page's own track has the same play button", popup.locator(".page-head .page-thumb.is-listenable").count() == 1)
    popup.click(".page-head .page-thumb")
    own = poll(lambda: popup.eval_on_selector_all("iframe.sc-widget", "fs => fs.map(f => f.src)"), lambda v: len(v) == 1, timeout=4)
    c("player: the page card plays its own track, with the player under it",
      len(own) == 1 and "musica-atual" in own[0] and popup.locator(".page-card .player").count() == 1, str(own))
    shot(popup, "10a-music-main.png")
    popup.click(".page-card .player-btn")  # stop before the list tests

    # The player: play turns into stop, the line marks the position and seeks.
    def row_sel(name):
        return f'.media-row:has(.media-name:text-is("{name}"))'

    def player_state(name):
        return popup.eval_on_selector(
            row_sel(name),
            "r => { const p = r.querySelector('.player'); const s = p && p.querySelector('.seek');"
            " return { line: !!p, playing: !!p && p.classList.contains('is-playing'), tile: r.querySelector('.thumb').classList.contains('is-playing'),"
            " now: s ? Number(s.getAttribute('aria-valuenow')) : -1, max: s ? Number(s.getAttribute('aria-valuemax')) : -1,"
            " time: p ? p.querySelector('.player-time').textContent : '', label: p ? p.querySelector('.player-btn').getAttribute('aria-label') : '' }; }",
        )

    popup.click(row_sel("Música Atual") + " .thumb")
    st = poll(lambda: player_state("Música Atual"), lambda s: s["playing"] and s["now"] >= 1, timeout=10)
    c("player: clicking the cover plays the stream in the row's player", st["line"] and st["playing"] and st["tile"], str(st))
    c("player: play turned into stop", st["label"] == "Parar", str(st))
    c("player: the line marks the position and the duration", st["now"] >= 1 and st["max"] == 20 and " / 0:20" in st["time"], str(st))
    seek = popup.locator(row_sel("Música Atual") + " .seek")
    box = seek.bounding_box()
    popup.mouse.click(box["x"] + box["width"] * 0.75, box["y"] + box["height"] / 2)
    st = poll(lambda: player_state("Música Atual"), lambda s: 14 <= s["now"] <= 18, timeout=4)
    c("player: clicking the line seeks there (75% → ~0:15)", 14 <= st["now"] <= 18, str(st))
    time.sleep(0.4)
    shot(popup, "10-music-player.png")
    popup.click(row_sel("Música Atual") + " .player-btn")
    st = poll(lambda: player_state("Música Atual"), lambda s: not s["playing"], timeout=4)
    kept = st["now"]
    c("player: stop stops and keeps the position", not st["playing"] and st["label"] == "Tocar" and kept >= 14, str(st))
    popup.locator(row_sel("Música Atual") + " .seek").focus()
    popup.keyboard.press("Home")
    st = poll(lambda: player_state("Música Atual"), lambda s: s["now"] == 0, timeout=3)
    c("player: keys move the position (Home = start)", st["now"] == 0, str(st))

    popup.click(row_sel("Faixa Um") + " .thumb")
    widget = poll(lambda: popup.eval_on_selector_all("iframe.sc-widget", "fs => fs.map(f => f.src)"), lambda v: len(v) == 1, timeout=4)
    c("player: a SoundCloud track plays in SoundCloud's own player",
      len(widget) == 1 and widget[0].startswith("https://w.soundcloud.com/player/?") and "faixa-um" in widget[0], str(widget))
    c("player: one sound at a time (the previous row's player closes)",
      not player_state("Música Atual")["line"] and player_state("Faixa Um")["line"], str(player_state("Música Atual")))

    music.evaluate("() => window.__more()")  # the page loads more tracks (scrolling)
    grown = poll(rows, lambda v: any(r["name"] == "Faixa Três" for r in v), timeout=8)
    c("music: tracks that load while the popup is open join the list", any(r["name"] == "Faixa Três" for r in grown), str([r["name"] for r in grown]))

    n = count("/download")
    popup.click(row_sel("Faixa Dois") + " button.btn")
    req = wait_request("/download", n)
    body = req["body"] if req else {}
    c("music: a listed track is sent by its page, as audio, titled artist - title",
      body.get("urls") == [sc_site + "/artista-dois/faixa-dois"] and body.get("mode") == "audio"
      and body.get("title") == "Artista Dois - Faixa Dois", str(body))
    n = count("/download")
    popup.click(row_sel("Música Atual") + " button.btn")
    req = wait_request("/download", n)
    body = req["body"] if req else {}
    c("music: the playing stream is sent as audio with its title", body.get("mode") == "audio"
      and body.get("title") == "Artista Teste - Música Atual" and body.get("urls", [""])[0].endswith("/hls/sc/stream.m3u8"), str(body))
    music.close()

    # Bandcamp: the album's tracks with their own streams.
    bc_site = f"http://artista.bandcamp.com:{SITE_PORT}"
    album = watch(ctx.new_page())
    album.goto(bc_site + "/album/teste")
    album.wait_for_function("() => window.__done === true", timeout=15000)
    bc_tab = tab_id_for(bc_site + "/")
    popup.bring_to_front()
    open_popup(f"chrome-extension://{ext_id}/popup/popup.html?tab={bc_tab}")
    got = poll(rows, lambda v: len(v) == 2, timeout=10)
    by_name = {r["name"]: r for r in got}
    a, b = by_name.get("Faixa A", {}), by_name.get("Faixa B", {})
    c("Bandcamp: the album's tracks are listed with artist and duration",
      a.get("label") == "Bandcamp" and a.get("meta", "").startswith("Banda Teste") and a.get("duration") == "0:06" and b.get("duration") == "3:20", str(got))
    c("Bandcamp: a track with a stream can be played; one without cannot", a.get("listen") and not b.get("listen"), str(got))
    popup.click(row_sel("Faixa A") + " .thumb")
    st = poll(lambda: player_state("Faixa A"), lambda s: s["playing"] and s["now"] >= 1, timeout=10)
    c("Bandcamp: the track's stream plays in the row's player", st["playing"] and st["max"] == 6, str(st))
    popup.click(row_sel("Faixa A") + " .player-btn")
    album.close()


def _clip(c, ctx, popup, open_popup, row_css, count, wait_request, shot, watch, ext_id, tab_id_for, poll, cert):
    """Clip view: pick a piece of a video (preview, timeline, buttons, fields) and download only that."""
    popup.set_viewport_size({"width": 480, "height": 820})
    VIDEO, AUDIO = "Vídeo", "Áudio"
    row = row_css(VIDEO)
    c("clip: a film button on the video rows (not on audio)",
      popup.locator(row + " > .clip-open").count() == 1 and popup.locator(row_css(AUDIO) + " > .clip-open").count() == 0
      and popup.locator(row_css("Vídeo HLS") + " > .clip-open").count() == 1)

    def val(sel):
        return popup.eval_on_selector(sel, "e => e.value")

    def sel_box():
        return popup.evaluate("() => { const t = document.querySelector('.cl-track').getBoundingClientRect();"
                              " const s = document.querySelector('.cl-sel').getBoundingClientRect();"
                              " const p = document.querySelector('.cl-playhead').getBoundingClientRect();"
                              " return { left: (s.left - t.left) / t.width, right: (s.right - t.left) / t.width,"
                              " head: (p.left + p.width / 2 - t.left) / t.width, x: t.left, y: t.top + t.height / 2, w: t.width }; }")

    def click_track(fraction):
        b = sel_box()
        popup.mouse.click(b["x"] + b["w"] * fraction, b["y"])

    def type_field(which, text):
        sel = ".cl-field:nth-child(%d) .cl-input" % (1 if which == "start" else 2)
        popup.fill(sel, text)
        popup.press(sel, "Enter")

    START, END = ".cl-field:nth-child(1) .cl-input", ".cl-field:nth-child(2) .cl-input"

    popup.locator(row + " > .clip-open").click()
    c("clip: the card turns into the clip view and the popup widens", popup.evaluate(
        "() => document.body.classList.contains('has-clip') && document.body.offsetWidth >= 470"
        " && !!document.querySelector('.media-row.is-clip .clip')"))
    popup.wait_for_selector(".clip.is-ready", timeout=15000)
    c("clip: a direct file previews in the popup itself (a playing <video>)",
      popup.eval_on_selector(".cl-stage", "s => { const v = s.querySelector('video.cl-media'); return !!v && v.videoWidth > 0 && s.classList.contains('has-frames'); }"))
    c("clip: starts at the playhead, the whole 4 s clip (shorter than the default length)",
      val(START) == "0:00.0" and val(END) == "0:04.0", f"{val(START)} - {val(END)}")
    shot(popup, "10a-clip-video.png")

    type_field("start", "1")
    type_field("end", "3,5")
    b = sel_box()
    c("clip: typed times move the selection (1 s to 3.5 s of 4 s)",
      val(START) == "0:01.0" and val(END) == "0:03.5" and abs(b["left"] - 0.25) < 0.02 and abs(b["right"] - 0.875) < 0.02,
      f"{val(START)} {val(END)} {b}")
    c("clip: the length is shown", "0:02.5" in popup.locator(".cl-len").inner_text(), popup.locator(".cl-len").inner_text())
    type_field("start", "abc")
    c("clip: a field that is not a time goes back to the selection", val(START) == "0:01.0", val(START))

    click_track(0.5)
    head = poll(sel_box, lambda v: abs(v["head"] - 0.5) < 0.03, timeout=3)
    c("clip: a click on the timeline moves the playhead there", abs(head["head"] - 0.5) < 0.03, str(head))
    popup.click(".cl-mark-out")
    c("clip: 'Fim aqui' ends the clip at the playhead (and the field follows)", val(END) == "0:02.0", val(END))
    popup.click(".cl-mark-in")
    c("clip: 'Início aqui' past the end pushes the end, keeping the length",
      val(START) == "0:02.0" and val(END) == "0:03.0", f"{val(START)} - {val(END)}")

    # dragging the end handle to the far right
    hb = popup.locator(".cl-handle-out").bounding_box()
    b = sel_box()
    popup.mouse.move(hb["x"] + hb["width"] / 2, hb["y"] + hb["height"] / 2)
    popup.mouse.down()
    popup.mouse.move(b["x"] + b["w"] * 0.8, b["y"], steps=4)
    popup.mouse.move(b["x"] + b["w"] + 30, b["y"], steps=4)
    popup.mouse.up()
    c("clip: dragging the end handle resizes the clip (fields follow)", val(END) == "0:04.0" and val(START) == "0:02.0",
      f"{val(START)} - {val(END)}")
    # dragging the selection's middle moves it whole
    b = sel_box()
    mid = b["x"] + b["w"] * (b["left"] + b["right"]) / 2
    popup.mouse.move(mid, b["y"])
    popup.mouse.down()
    popup.mouse.move(mid - b["w"] * 0.25, b["y"], steps=5)
    popup.mouse.up()
    c("clip: dragging the middle moves the whole clip", val(START) == "0:01.0" and val(END) == "0:03.0", f"{val(START)} - {val(END)}")
    popup.focus(".cl-handle-in")
    popup.keyboard.press("ArrowRight")
    popup.keyboard.press("Shift+ArrowRight")
    c("clip: arrows move a focused handle (1 s, Shift 0.1 s)", val(START) == "0:02.1", val(START))
    popup.focus(".clip")
    popup.keyboard.press("Space")
    playing = poll(lambda: popup.eval_on_selector(".cl-play", "b => b.classList.contains('is-playing')"), lambda v: v, timeout=3)
    c("clip: Space plays the preview", playing)
    popup.keyboard.press("Space")
    shot(popup, "10b-clip-edited.png")

    bridge("/__mode", {"features": []})  # an older Cachalot: it would download the whole video
    n = count("/download")
    popup.click(".cl-download")
    note = poll(lambda: popup.locator(".cl-note").inner_text() if popup.locator(".cl-note").is_visible() else "",
                lambda v: bool(v), timeout=5)
    c("clip: an older Cachalot (no 'section' in /ping) gets nothing, and the view says to update it",
      "atualize" in note.lower() and count("/download") == n, note)
    bridge("/__mode", {"features": ["section"]})
    n = count("/download")
    popup.click(".cl-download")
    req = wait_request("/download", n)
    body = (req or {}).get("body") or {}
    c("clip: 'Baixar trecho' sends only the piece (section) of the row's file",
      body.get("urls") == [CDN + "/media/clip.webm"] and body.get("section") == {"start": 2.1, "end": 3} and body.get("mode") == "video",
      str(body))
    popup.mouse.move(5, 5)  # off the button: on hover it says "Cancelar"
    label = poll(lambda: popup.locator(".cl-download").inner_text(), lambda v: "fila" in v.lower() or "%" in v, timeout=4)
    c("clip: the button follows that clip's download", "fila" in label.lower() or "%" in label,
      label + " " + popup.eval_on_selector(".cl-download", "b => b.outerHTML + ' ' + JSON.stringify(b.dataset)"))
    whole = popup.evaluate("() => document.querySelector('.media-row.is-clip > .btn').textContent")
    c("clip: the whole video's own button is untouched", whole.strip() == "Baixar", whole)

    open_popup()
    popup.wait_for_selector(".clip.is-ready", timeout=15000)
    c("clip: reopening the popup brings the view back with its selection",
      val(START) == "0:02.1" and val(END) == "0:03.0" and popup.locator(".media-row.is-clip").count() == 1, f"{val(START)} - {val(END)}")
    popup.click(".cl-close")
    c("clip: × closes the view (the row comes back)",
      popup.locator(".clip").count() == 0 and popup.locator(row + " > .btn").is_visible()
      and not popup.evaluate("() => document.body.classList.contains('has-clip')"))
    open_popup()
    c("clip: closed stays closed", popup.locator(".clip").count() == 0)
    popup.locator(row + " > .clip-open").click()
    popup.locator(row_css(AUDIO) + " > .transient-open").click()
    c("clip: the transient view closes it (one view at a time)",
      popup.locator(".clip").count() == 0 and popup.locator(".transient").count() == 1)
    popup.locator(row + " > .clip-open").click()
    c("clip: and it closes the transient view",
      popup.locator(".transient").count() == 0 and popup.locator(".clip").count() == 1)
    popup.click(".cl-close")

    if not cert:
        return
    yt = watch(ctx.new_page())
    yt_url = f"https://www.youtube.com:{HTTPS_PORT}/watch?v=e2eTestVid1"
    yt.goto(yt_url)
    yt.wait_for_function("() => window.__done === true", timeout=15000)
    yt_tab = tab_id_for(f"https://www.youtube.com:{HTTPS_PORT}/")
    yt.evaluate("() => { const v = document.querySelector('video'); v.pause(); v.currentTime = 0; }")
    popup.bring_to_front()
    open_popup(f"chrome-extension://{ext_id}/popup/popup.html?tab={yt_tab}")
    c("clip (YouTube): the film button sits next to the waveform in the page card",
      popup.eval_on_selector(".actions .clip-open", "b => b.previousElementSibling?.classList.contains('transient-open')"))
    popup.click(".actions .clip-open")
    popup.wait_for_selector(".clip.is-ready", timeout=15000)
    frames = poll(lambda: popup.eval_on_selector(".cl-stage", "s => { const c = s.querySelector('canvas.cl-media');"
                                                 " return !!c && c.width > 0 && s.classList.contains('has-frames'); }"),
                  lambda v: v, timeout=8)
    c("clip (YouTube): the preview mirrors the page's own player (frames over a port)", frames)
    click_track(0.25)
    t = poll(lambda: yt.evaluate("() => document.querySelector('video').currentTime"), lambda v: abs(v - 1) < 0.15, timeout=4)
    c("clip (YouTube): seeking in the popup seeks the page's video", abs(t - 1) < 0.15, str(t))
    popup.click(".cl-play")
    c("clip (YouTube): play drives the page's video",
      poll(lambda: yt.evaluate("() => !document.querySelector('video').paused"), lambda v: v, timeout=4))
    popup.click(".cl-play")
    poll(lambda: yt.evaluate("() => document.querySelector('video').paused"), lambda v: v, timeout=4)
    type_field("start", "0.5")
    type_field("end", "0:02.5")
    shot(popup, "10c-clip-youtube.png")
    n = count("/download")
    popup.click(".cl-download")
    req = wait_request("/download", n)
    body = (req or {}).get("body") or {}
    c("clip (YouTube): the page goes out as video with the section",
      body.get("urls") == [yt_url] and body.get("mode") == "video" and body.get("section") == {"start": 0.5, "end": 2.5}, str(body))
    popup.click(".cl-close")
    yt.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", default=str(pathlib.Path(tempfile.gettempdir()) / "cachalot-ext-e2e"))
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--ext", help="unpacked extension to test (default: this source tree; e.g. an extracted package zip)")
    parser.add_argument("--wait-ports", type=int, default=0, help="seconds to wait for busy test ports to free up")
    parser.add_argument("--only", choices=["transient", "clip"], help="run just this part (paired straight away)")
    parser.add_argument("--bridge-port", type=int, default=47821,
                        help="mock bridge port; outside 47821-47830 (with --only) the test runs beside a running Cachalot")
    args = parser.parse_args()
    sys.exit(run(args))


if __name__ == "__main__":
    main()
