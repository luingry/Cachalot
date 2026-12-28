// Clip view: a video card turned into a small trimmer, to download only a piece
// of the video. A preview, a timeline with the playhead and the selection
// (drag its edges to resize it, its middle to move it, anywhere else to seek),
// "Início aqui" / "Fim aqui" at the playhead, and two fields to type the start
// and the end. Everything stays in sync: the fields follow the handles and the
// buttons, and the handles follow what is typed.
//
// The preview comes from a source (see tabSource / videoSource below):
//   tab:   the page's own <video> (YouTube and streams the popup cannot play),
//          driven through src/content/clipframes.js, frames sent over a port;
//   video: a <video> in the popup itself (a direct file).
// The popup (popup.js) picks the source and sends the download.

import { icon } from "./transient.js";
import {
  defaultSelection,
  formatClock,
  moveSelection,
  parseClock,
  setEnd,
  setStart,
  validSelection,
} from "../src/lib/clip.js";

/** The row button that opens the view: a video frame over a trimmed timeline. */
export const CLIP_ICON = [
  "M5.5 3h13a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Z",
  "m10.5 6.5 3.5 2.5-3.5 2.5Z",
  "M3 20h18",
  "M8 17.5v5",
  "M16 17.5v5",
];

const ICONS = {
  close: ["M6 6l12 12", "M18 6 6 18"],
  play: ["M8 5.5v13l10.5-6.5z"],
  pause: ["M8.5 5.5v13", "M15.5 5.5v13"],
  markIn: ["M10 5H7v14h3", "M15 8v8"],
  markOut: ["M14 5h3v14h-3", "M9 8v8"],
};

const SEEK_STEP_S = 1;
const FINE_STEP_S = 0.1;
const HOLD_MS = 450; // after a seek of ours, the reported position waits for it to land
const SAVE_MS = 250;
const CLICK_PX = 3;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function iconButton(paths, label, className) {
  const b = el("button", `icon-btn icon-btn-sm ${className}`);
  b.type = "button";
  b.title = label;
  b.setAttribute("aria-label", label);
  b.append(icon(paths));
  return b;
}

function textButton(paths, text, title, className, after = false) {
  const b = el("button", `btn btn-secondary btn-sm ${className}`);
  b.type = "button";
  b.title = title;
  const label = el("span", "", text);
  if (after) b.append(label, icon(paths));
  else b.append(icon(paths), label);
  return b;
}

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

/**
 * opts: {
 *   title: what the card shows,
 *   still: a picture of the video while (or instead of) the preview loads ("" for none),
 *   open(): Promise of a source (tabSource / videoSource) or { error: text },
 *   selection: { start, end } to start with (restored), or null,
 *   onChange(selection): the selection changed (saved, and the download button follows it),
 *   onDownload(selection, button): "Baixar trecho",
 *   onClose(): the card goes back to normal,
 * }
 * Returns { node, button, destroy, selection(), notify(text) }.
 */
export function createClipView({ title, still = "", open, selection = null, onChange, onDownload, onClose }) {
  const v = {
    alive: true,
    source: null,
    d: 0, // duration (0: not known yet)
    pos: 0, // playhead
    paused: true,
    ad: false,
    sel: null,
    wanted: selection, // restored selection, applied once the duration is known
    holdUntil: 0,
    drag: null,
    saveTimer: 0,
    frames: false,
  };

  // ---- DOM ------------------------------------------------------------------
  const node = el("div", "clip");
  node.tabIndex = -1;
  const head = el("div", "cl-head");
  const badge = el("span", "cl-badge");
  badge.append(icon(CLIP_ICON));
  const titleEl = el("div", "cl-title", title || "");
  titleEl.title = title || "";
  const closeBtn = iconButton(ICONS.close, "Sair da seleção de trecho", "cl-close");
  head.append(badge, titleEl, closeBtn);

  const stage = el("div", "cl-stage");
  const stillImg = el("img", "cl-still");
  stillImg.alt = "";
  stillImg.referrerPolicy = "no-referrer";
  if (still) stillImg.src = still;
  else stillImg.hidden = true;
  const msg = el("div", "cl-msg");
  const msgText = el("span", "cl-msg-text", "Abrindo o vídeo…");
  msg.append(el("span", "spinner"), msgText);
  stage.append(stillImg, msg);

  const timeline = el("div", "cl-timeline");
  const track = el("div", "cl-track");
  const rail = el("div", "cl-rail");
  const selEl = el("div", "cl-sel");
  const handleIn = el("div", "cl-handle cl-handle-in");
  const handleOut = el("div", "cl-handle cl-handle-out");
  for (const [h, label] of [
    [handleIn, "Início do trecho"],
    [handleOut, "Fim do trecho"],
  ]) {
    h.tabIndex = 0;
    h.setAttribute("role", "slider");
    h.setAttribute("aria-label", label);
    h.title = `${label}: arraste (setas movem 1 s, Shift+setas 0,1 s)`;
  }
  selEl.append(handleIn, handleOut);
  selEl.title = "Arraste para mover o trecho inteiro";
  const playhead = el("div", "cl-playhead");
  const hoverTip = el("div", "cl-hover");
  hoverTip.hidden = true;
  track.append(rail, selEl, playhead, hoverTip);
  const scale = el("div", "cl-scale");
  const scaleStart = el("span", "", "0:00");
  const scaleEnd = el("span", "", "");
  scale.append(scaleStart, scaleEnd);
  timeline.append(track, scale);

  const transport = el("div", "cl-transport");
  const playBtn = iconButton(ICONS.play, "Tocar (Espaço)", "cl-play");
  const clock = el("span", "cl-clock", "0:00.0");
  const markIn = textButton(ICONS.markIn, "Início aqui", "Começar o trecho onde o vídeo está (I)", "cl-mark-in");
  const markOut = textButton(ICONS.markOut, "Fim aqui", "Terminar o trecho onde o vídeo está (O)", "cl-mark-out", true);
  transport.append(playBtn, clock, el("span", "cl-spacer"), markIn, markOut);

  const fields = el("div", "cl-fields");
  const startInput = timeField("Início", "Início do trecho (ex.: 1:05, 1:05.5 ou 65)");
  const endInput = timeField("Fim", "Fim do trecho (ex.: 2:30, 2:30.5 ou 150)");
  const lenEl = el("span", "cl-len");
  const downloadBtn = el("button", "btn btn-primary btn-sm cl-download", "Baixar trecho");
  downloadBtn.type = "button";
  downloadBtn.dataset.idle = "Baixar trecho"; // what popup.js's progress painting puts back
  fields.append(startInput.label, endInput.label, lenEl, el("span", "cl-spacer"), downloadBtn);
  const note = el("p", "cl-note msg msg-error");
  note.hidden = true;

  node.append(head, stage, timeline, transport, fields, note);

  function timeField(text, hint) {
    const label = el("label", "cl-field");
    const input = el("input", "input cl-input");
    input.type = "text";
    input.inputMode = "decimal";
    input.spellcheck = false;
    input.autocomplete = "off";
    input.placeholder = "0:00";
    input.title = hint;
    input.setAttribute("aria-label", hint);
    label.append(el("span", "cl-field-name", text), input);
    return { label, input };
  }

  // ---- State -> DOM -----------------------------------------------------------
  const ready = () => v.d > 0 && v.sel && !v.ad;

  function pct(t) {
    return v.d > 0 ? `${(clamp(t, 0, v.d) / v.d) * 100}%` : "0%";
  }

  function render() {
    const has = Boolean(v.sel && v.d > 0);
    selEl.hidden = !has;
    playhead.hidden = !(v.d > 0);
    if (has) {
      selEl.style.left = pct(v.sel.start);
      selEl.style.width = `${((v.sel.end - v.sel.start) / v.d) * 100}%`;
      handleIn.setAttribute("aria-valuetext", formatClock(v.sel.start));
      handleOut.setAttribute("aria-valuetext", formatClock(v.sel.end));
      lenEl.textContent = `Duração ${formatClock(v.sel.end - v.sel.start)}`;
      // the fields follow every other control, but never fight the one being typed in
      if (document.activeElement !== startInput.input) startInput.input.value = formatClock(v.sel.start);
      if (document.activeElement !== endInput.input) endInput.input.value = formatClock(v.sel.end);
    } else {
      lenEl.textContent = "";
    }
    playhead.style.left = pct(v.pos);
    clock.textContent = v.d > 0 ? `${formatClock(v.pos)} / ${formatClock(v.d)}` : formatClock(v.pos);
    scaleEnd.textContent = v.d > 0 ? formatClock(v.d, { tenths: false }) : "";
    const usable = ready();
    for (const b of [markIn, markOut, playBtn]) b.disabled = !usable;
    startInput.input.disabled = endInput.input.disabled = !usable;
    downloadBtn.disabled = !usable || downloadBtn.classList.contains("is-done") || downloadBtn.classList.contains("is-busy");
    node.classList.toggle("is-ready", usable);
    playBtn.classList.toggle("is-playing", !v.paused);
    const label = v.paused ? "Tocar (Espaço)" : "Pausar (Espaço)";
    playBtn.title = label;
    playBtn.setAttribute("aria-label", label);
    playBtn.replaceChildren(icon(v.paused ? ICONS.play : ICONS.pause));
  }

  function showMessage(text, { spinner = false } = {}) {
    msg.hidden = !text;
    msgText.textContent = text || "";
    msg.classList.toggle("has-spinner", spinner);
  }

  function changed() {
    render();
    clearTimeout(v.saveTimer);
    v.saveTimer = setTimeout(() => v.alive && v.sel && onChange?.({ ...v.sel }), SAVE_MS);
  }

  // ---- Source -----------------------------------------------------------------
  function onSource(msgIn) {
    if (!v.alive) return;
    if (msgIn.type === "state") {
      const d = Number(msgIn.d) || 0;
      v.ad = Boolean(msgIn.ad);
      if (!v.ad && d > 0 && Math.abs(d - v.d) > 0.01) {
        v.d = d;
        // the selection to start with, now that the video's length is known
        v.sel = validSelection(v.sel || v.wanted, d) || defaultSelection(msgIn.t, d);
        v.wanted = null;
        changed();
      }
      if (Date.now() >= v.holdUntil && !v.drag) v.pos = Number(msgIn.t) || 0;
      v.paused = Boolean(msgIn.paused);
      if (v.ad) showMessage("Anúncio na página: espere ele acabar");
      else if (!(v.d > 0)) showMessage(d === 0 && msgIn.t > 0 ? "Vídeo ao vivo ou sem duração: não dá para escolher um trecho" : "Carregando o vídeo…", { spinner: true });
      else if (msg.dataset.kind !== "note") showMessage("");
      render();
    } else if (msgIn.type === "frame") {
      if (!v.frames) {
        v.frames = true;
        stage.classList.add("has-frames");
      }
    } else if (msgIn.type === "frames-off") {
      stage.classList.remove("has-frames");
      v.frames = false;
      msg.dataset.kind = "note";
      showMessage("Este site não deixa mostrar a imagem aqui; o vídeo da página acompanha a posição.");
    } else if (msgIn.type === "error") {
      showMessage(msgIn.text || "Não deu para abrir o vídeo.");
      v.d = 0;
      v.sel = null;
      render();
    }
  }

  function seek(t, { hold = true } = {}) {
    if (!(v.d > 0)) return;
    v.pos = clamp(t, 0, v.d);
    if (hold) v.holdUntil = Date.now() + HOLD_MS;
    v.source?.seek(v.pos);
    render();
  }

  function togglePlay() {
    if (!ready() || !v.source) return;
    if (v.paused) v.source.play();
    else v.source.pause();
    v.paused = !v.paused;
    render();
  }

  function pause() {
    if (!v.paused) {
      v.source?.pause();
      v.paused = true;
    }
  }

  // ---- Timeline gestures ---------------------------------------------------------
  function timeAt(clientX) {
    const r = track.getBoundingClientRect();
    return r.width > 0 ? clamp((clientX - r.left) / r.width, 0, 1) * v.d : 0;
  }

  track.addEventListener("pointerdown", (e) => {
    if (!ready() || e.button !== 0) return;
    e.preventDefault();
    const t = timeAt(e.clientX);
    const kind = e.target.closest(".cl-handle-in") ? "in" : e.target.closest(".cl-handle-out") ? "out" : e.target.closest(".cl-sel") ? "move" : "seek";
    v.drag = { kind, x: e.clientX, moved: false, grab: t - v.sel.start, id: e.pointerId };
    track.setPointerCapture(e.pointerId);
    track.classList.add(`is-dragging-${kind}`);
    if (kind === "in" || kind === "out") pause(); // trimming shows the frame under the edge
    if (kind === "seek") seek(t);
  });

  track.addEventListener("pointermove", (e) => {
    if (!(v.d > 0)) return;
    const t = timeAt(e.clientX);
    hoverTip.hidden = false;
    hoverTip.style.left = pct(t);
    hoverTip.textContent = formatClock(t);
    const drag = v.drag;
    if (!drag || e.pointerId !== drag.id) return;
    if (Math.abs(e.clientX - drag.x) > CLICK_PX) drag.moved = true;
    if (!drag.moved && drag.kind === "move") return;
    if (drag.kind === "in") {
      v.sel = setStart(v.sel, t, v.d);
      seek(v.sel.start);
    } else if (drag.kind === "out") {
      v.sel = setEnd(v.sel, t, v.d);
      seek(v.sel.end);
    } else if (drag.kind === "move") {
      v.sel = moveSelection(v.sel, t - drag.grab, v.d);
      seek(v.sel.start);
    } else {
      seek(t);
    }
    if (drag.kind !== "seek") changed();
  });

  function endDrag(e) {
    const drag = v.drag;
    if (!drag || e.pointerId !== drag.id) return;
    v.drag = null;
    track.classList.remove(`is-dragging-${drag.kind}`);
    if (drag.kind === "move" && !drag.moved) seek(timeAt(e.clientX)); // a click on the selection seeks there
    v.holdUntil = Date.now() + HOLD_MS;
  }
  track.addEventListener("pointerup", endDrag);
  track.addEventListener("pointercancel", endDrag);
  track.addEventListener("pointerleave", () => {
    if (!v.drag) hoverTip.hidden = true;
  });

  function nudgeHandle(which, delta) {
    if (!ready()) return;
    v.sel = which === "in" ? setStart(v.sel, v.sel.start + delta, v.d) : setEnd(v.sel, v.sel.end + delta, v.d);
    seek(which === "in" ? v.sel.start : v.sel.end);
    changed();
  }
  for (const [h, which] of [
    [handleIn, "in"],
    [handleOut, "out"],
  ]) {
    h.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault();
      e.stopPropagation();
      const step = e.shiftKey ? FINE_STEP_S : SEEK_STEP_S;
      nudgeHandle(which, e.key === "ArrowLeft" ? -step : step);
    });
  }

  // ---- Buttons and fields ----------------------------------------------------------
  function markAt(which) {
    if (!ready()) return;
    v.sel = which === "in" ? setStart(v.sel, v.pos, v.d) : setEnd(v.sel, v.pos, v.d);
    changed();
  }
  markIn.addEventListener("click", () => markAt("in"));
  markOut.addEventListener("click", () => markAt("out"));
  playBtn.addEventListener("click", togglePlay);
  stage.addEventListener("click", togglePlay);
  closeBtn.addEventListener("click", () => {
    destroy();
    onClose?.();
  });
  downloadBtn.addEventListener("click", () => {
    if (v.sel) onDownload?.({ ...v.sel }, downloadBtn);
  });

  function commitField({ input }, which) {
    if (!ready()) return;
    const t = parseClock(input.value);
    if (t === null) {
      input.classList.add("is-invalid");
      input.value = formatClock(which === "in" ? v.sel.start : v.sel.end);
      setTimeout(() => input.classList.remove("is-invalid"), 1200);
      return;
    }
    v.sel = which === "in" ? setStart(v.sel, t, v.d) : setEnd(v.sel, t, v.d);
    input.value = formatClock(which === "in" ? v.sel.start : v.sel.end);
    seek(which === "in" ? v.sel.start : v.sel.end);
    changed();
  }
  for (const [field, which] of [
    [startInput, "in"],
    [endInput, "out"],
  ]) {
    field.input.addEventListener("keydown", (e) => {
      e.stopPropagation(); // typing never plays or marks
      if (e.key === "Enter") {
        e.preventDefault();
        commitField(field, which);
        field.input.select();
      } else if (e.key === "Escape") {
        e.preventDefault();
        field.input.value = formatClock(which === "in" ? v.sel?.start ?? 0 : v.sel?.end ?? 0);
        field.input.blur();
      }
    });
    field.input.addEventListener("change", () => commitField(field, which));
    field.input.addEventListener("focus", () => field.input.select());
  }

  // Space plays, I / O mark, arrows step the playhead, while the view is open and no field is being typed in.
  function onKey(e) {
    if (!v.alive || e.ctrlKey || e.metaKey || e.altKey) return;
    const target = e.target;
    if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement || target?.isContentEditable) return;
    if (target instanceof HTMLButtonElement && (e.key === " " || e.key === "Enter")) return; // the button's own click
    const key = e.key.toLowerCase();
    if (e.key === " ") togglePlay();
    else if (key === "i") markAt("in");
    else if (key === "o") markAt("out");
    else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      if (!ready()) return;
      const step = e.shiftKey ? FINE_STEP_S : SEEK_STEP_S;
      seek(v.pos + (e.key === "ArrowLeft" ? -step : step));
    } else return;
    e.preventDefault();
  }
  document.addEventListener("keydown", onKey);

  // ---- Open ------------------------------------------------------------------------
  showMessage("Abrindo o vídeo…", { spinner: true });
  render();
  (async () => {
    let source;
    try {
      source = await open();
    } catch (err) {
      source = { error: String(err?.message || err) };
    }
    if (!v.alive) {
      source?.destroy?.();
      return;
    }
    if (!source || source.error) {
      onSource({ type: "error", text: source?.error || "Não deu para abrir o vídeo." });
      return;
    }
    v.source = source;
    source.node.classList.add("cl-media");
    stage.prepend(source.node);
    if (source.kind === "video") stage.classList.add("has-frames"); // a <video> shows itself
    source.listen(onSource);
  })();

  function destroy() {
    if (!v.alive) return;
    v.alive = false;
    clearTimeout(v.saveTimer);
    if (v.sel) onChange?.({ ...v.sel });
    document.removeEventListener("keydown", onKey);
    v.source?.destroy();
    v.source = null;
  }

  /** An error under the fields ("" hides it). */
  function notify(text) {
    note.hidden = !text;
    note.textContent = text || "";
  }

  render();
  return { node, button: downloadBtn, destroy, notify, selection: () => (v.sel ? { ...v.sel } : null) };
}

// ---- Sources -----------------------------------------------------------------------
// Both answer { kind, node, play(), pause(), seek(t), listen(fn), destroy() }; fn gets
// { type: "state", t, d, paused, ad } · { type: "frame" } · { type: "frames-off" } · { type: "error", text }.

/**
 * The page's own video, in one frame of the tab (index: its place among the frame's "video, audio"
 * elements in the popup's scan; src: what it played then, to check it is still the same one).
 */
export async function tabSource({ tabId, frameId = 0, index = 0, src = "" }) {
  await chrome.scripting.executeScript({ target: { tabId, frameIds: [frameId] }, files: ["src/content/clipframes.js"] });
  const port = chrome.tabs.connect(tabId, { name: "cachalot-clip", frameId });
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d");
  let listener = () => {};
  let closed = false;
  let drawing = 0; // newest frame wins: a slow decode never paints over a newer one

  port.onMessage.addListener((msg) => {
    if (msg?.type === "frame" && typeof msg.url === "string") {
      const n = ++drawing;
      const img = new Image();
      img.onload = () => {
        if (closed || n !== drawing) return;
        if (canvas.width !== img.naturalWidth || canvas.height !== img.naturalHeight) {
          canvas.width = img.naturalWidth;
          canvas.height = img.naturalHeight;
        }
        ctx.drawImage(img, 0, 0);
        listener({ type: "frame" });
      };
      img.src = msg.url;
    } else if (msg?.type === "error") {
      listener({ type: "error", text: msg.reason === "no-video" ? "Nenhum vídeo na página agora. Dê play no vídeo e abra de novo." : "Não deu para abrir o vídeo." });
    } else if (msg?.type) {
      listener(msg);
    }
  });
  port.onDisconnect.addListener(() => {
    if (closed) return;
    closed = true;
    listener({ type: "error", text: "A página mudou. Feche e abra de novo." });
  });
  port.postMessage({ cmd: "attach", index, src });
  const send = (msg) => {
    if (!closed) port.postMessage(msg);
  };
  return {
    kind: "tab",
    node: canvas,
    play: () => send({ cmd: "play" }),
    pause: () => send({ cmd: "pause" }),
    seek: (t) => send({ cmd: "seek", t }),
    listen(fn) {
      listener = fn;
    },
    destroy() {
      closed = true;
      try {
        port.disconnect();
      } catch {
        // already gone
      }
    },
  };
}

/** A <video> in the popup that already has its source (popup.js loads it). */
export function videoSource(video) {
  let listener = () => {};
  const events = ["timeupdate", "play", "pause", "seeked", "durationchange", "loadedmetadata", "ended"];
  const state = () => {
    const d = Number.isFinite(video.duration) ? video.duration : 0;
    listener({ type: "state", t: video.currentTime || 0, d, paused: video.paused || video.ended, ad: false });
  };
  const failed = () => listener({ type: "error", text: "Não deu para carregar o vídeo aqui." });
  for (const ev of events) video.addEventListener(ev, state);
  video.addEventListener("error", failed);
  video.controls = false;
  video.playsInline = true;
  video.muted = false;
  return {
    kind: "video",
    node: video,
    play: () => video.play().catch(state),
    pause: () => video.pause(),
    seek: (t) => {
      video.currentTime = t;
    },
    listen(fn) {
      listener = fn;
      state();
    },
    destroy() {
      for (const ev of events) video.removeEventListener(ev, state);
      video.removeEventListener("error", failed);
      video.pause();
      video.removeAttribute("src");
      video.load();
    },
  };
}
