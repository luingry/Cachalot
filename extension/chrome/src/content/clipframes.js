// Clip view (popup/clip.js), source "tab": the popup cannot play YouTube (or a
// stream the page plays through MSE) itself, so it drives the page's own
// <video> and shows its frames. Injected on demand into one frame of the tab
// (chrome.scripting.executeScript, files); the popup connects a port named
// "cachalot-clip" to it.
//
// popup → page: { cmd: "attach", index, src } (index among the frame's
//               "video, audio" elements, as the popup's scan saw them)
//               { cmd: "play" } · { cmd: "pause" } · { cmd: "seek", t }
// page → popup: { type: "state", t, d, paused, ad, w, h }
//               { type: "frame", url } (JPEG data URL, ~10 per second while
//               playing, one after each seek)
//               { type: "error", reason: "no-video" } · { type: "frames-off" }
//               (the video cannot be read: cross-origin without CORS, DRM)
//
// Nothing stays behind: listeners go away when the port closes, and the video
// keeps playing or paused as the user left it.

(() => {
  if (globalThis.__cachalotClip) return;
  globalThis.__cachalotClip = true;

  const FRAME_MS = 100;
  const MAX_W = 640;
  const MAX_H = 360;

  /** The element the popup meant: by index when it still matches, else the biggest video of the frame. */
  function findVideo(index, src) {
    const all = [...document.querySelectorAll("video, audio")];
    const byIndex = all[index];
    if (byIndex && byIndex.tagName === "VIDEO" && (!src || (byIndex.currentSrc || byIndex.src || "") === src || !src.startsWith("http"))) {
      return byIndex;
    }
    if (src) {
      const bySrc = all.find((el) => el.tagName === "VIDEO" && (el.currentSrc || el.src) === src);
      if (bySrc) return bySrc;
    }
    let best = null;
    let bestScore = -1;
    for (const el of all) {
      if (el.tagName !== "VIDEO") continue;
      const r = el.getBoundingClientRect();
      const score = (!el.paused ? 4 : 0) + (el.currentTime > 0 ? 2 : 0) + r.width * r.height / 1e7;
      if (score > bestScore) {
        best = el;
        bestScore = score;
      }
    }
    return best;
  }

  /** YouTube shows its ads in the same <video>: the popup waits instead of clipping the ad. */
  function adShowing() {
    return Boolean(document.querySelector(".html5-video-player.ad-showing, .html5-video-player.ad-interrupting"));
  }

  chrome.runtime.onConnect.addListener((port) => {
    if (port.name !== "cachalot-clip") return;
    let video = null;
    let canvas = null;
    let ctx = null;
    let framesOk = true;
    let timer = 0;
    let pendingSeek = null;
    let seekingSince = 0; // a seek on its way (a seek to where it already is may never say "seeked")
    let needFrame = true;
    let alive = true;
    const events = ["timeupdate", "play", "pause", "seeked", "durationchange", "loadedmetadata", "ended", "emptied"];

    const post = (msg) => {
      if (!alive) return;
      try {
        port.postMessage(msg);
      } catch {
        stop();
      }
    };

    function state() {
      if (!video) return;
      const d = Number.isFinite(video.duration) ? video.duration : 0;
      post({ type: "state", t: video.currentTime || 0, d, paused: video.paused || video.ended, ad: adShowing(), w: video.videoWidth, h: video.videoHeight });
    }

    function frame() {
      if (!video || !framesOk || video.readyState < 2 || !video.videoWidth) return;
      needFrame = false;
      const scale = Math.min(1, MAX_W / video.videoWidth, MAX_H / video.videoHeight);
      const w = Math.max(2, Math.round(video.videoWidth * scale));
      const h = Math.max(2, Math.round(video.videoHeight * scale));
      if (!canvas) {
        canvas = document.createElement("canvas");
        ctx = canvas.getContext("2d");
      }
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
      }
      try {
        ctx.drawImage(video, 0, 0, w, h);
        post({ type: "frame", url: canvas.toDataURL("image/jpeg", 0.72) });
      } catch {
        framesOk = false; // tainted: the popup shows a still instead
        post({ type: "frames-off" });
      }
    }

    function tick() {
      state();
      if (video && (!video.paused || needFrame)) frame();
      if (pendingSeek !== null && Date.now() - seekingSince > 1000) {
        const t = pendingSeek;
        pendingSeek = null;
        seekNow(t);
      }
    }

    function onEvent(e) {
      if (e.type === "seeked") {
        seekingSince = 0;
        if (pendingSeek !== null) {
          const t = pendingSeek;
          pendingSeek = null;
          seekNow(t);
          return;
        }
        frame();
      }
      if (e.type === "loadedmetadata" || e.type === "pause") frame();
      state();
    }

    // While the user drags, only the newest position waits for the current seek to land.
    function seekNow(t) {
      seekingSince = Date.now();
      needFrame = true;
      video.currentTime = Math.max(0, t);
      state();
    }

    function stop() {
      alive = false;
      clearInterval(timer);
      if (video) for (const ev of events) video.removeEventListener(ev, onEvent);
      video = null;
    }

    port.onDisconnect.addListener(stop);
    port.onMessage.addListener((msg) => {
      if (!msg || typeof msg !== "object") return;
      if (msg.cmd === "attach") {
        video = findVideo(Number(msg.index), String(msg.src || ""));
        if (!video) return post({ type: "error", reason: "no-video" });
        for (const ev of events) video.addEventListener(ev, onEvent);
        timer = setInterval(tick, FRAME_MS);
        state();
        frame();
        return;
      }
      if (!video) return;
      if (msg.cmd === "play") video.play().catch(() => state());
      else if (msg.cmd === "pause") video.pause();
      else if (msg.cmd === "seek" && Number.isFinite(msg.t)) {
        if (seekingSince && Date.now() - seekingSince < 1000) pendingSeek = msg.t;
        else seekNow(msg.t);
      }
    });
  });
})();
