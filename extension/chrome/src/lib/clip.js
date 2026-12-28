// Clip view (popup/clip.js): the pure part. Times are seconds; a selection is
// { start, end } with start < end inside [0, duration], rounded to 1/100 s.
// Moving one edge past the other pushes it, keeping the clip's length.

import { MIN_SECTION_S } from "./payload.js";

/** Shortest clip: Cachalot refuses anything shorter (it would be a click, not a pick). */
export const MIN_CLIP_S = MIN_SECTION_S;

/** Length of a new selection, from the playhead (YouTube's own "Clip" starts the same way). */
export const DEFAULT_CLIP_S = 30;

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const round = (t) => Math.round(t * 100) / 100;

function fit(start, end, duration) {
  const d = Math.max(0, Number(duration) || 0);
  return { start: round(clamp(start, 0, d)), end: round(clamp(end, 0, d)) };
}

/** A selection that is usable for this duration, or null (too short a video, nonsense values). */
export function validSelection(sel, duration) {
  const d = Number(duration) || 0;
  if (!sel || !(d >= MIN_CLIP_S)) return null;
  const start = Number(sel.start);
  const end = Number(sel.end);
  if (!Number.isFinite(start) || !Number.isFinite(end)) return null;
  const s = fit(start, end, d);
  return s.end - s.start >= MIN_CLIP_S - 1e-9 ? s : null;
}

/** The first selection: DEFAULT_CLIP_S from the playhead (pulled back when it would run past the end). */
export function defaultSelection(position, duration, length = DEFAULT_CLIP_S) {
  const d = Number(duration) || 0;
  if (!(d >= MIN_CLIP_S)) return null;
  const len = clamp(length, MIN_CLIP_S, d);
  const start = clamp(Number(position) || 0, 0, d - len);
  return fit(start, start + len, d);
}

/** Start at t; past the end, the end goes along so the clip keeps its length. */
export function setStart(sel, t, duration) {
  const d = Number(duration) || 0;
  const len = Math.max(MIN_CLIP_S, sel.end - sel.start);
  const start = clamp(t, 0, Math.max(0, d - MIN_CLIP_S));
  let end = sel.end;
  if (end - start < MIN_CLIP_S) end = Math.min(d, start + len);
  return fit(start, end, d);
}

/** End at t; before the start, the start goes along so the clip keeps its length. */
export function setEnd(sel, t, duration) {
  const d = Number(duration) || 0;
  const len = Math.max(MIN_CLIP_S, sel.end - sel.start);
  const end = clamp(t, Math.min(MIN_CLIP_S, d), d);
  let start = sel.start;
  if (end - start < MIN_CLIP_S) start = Math.max(0, end - len);
  return fit(start, end, d);
}

/** The whole selection moved to start at t, same length, kept inside the video. */
export function moveSelection(sel, t, duration) {
  const d = Number(duration) || 0;
  const len = Math.min(sel.end - sel.start, d);
  const start = clamp(t, 0, d - len);
  return fit(start, start + len, d);
}

/** "0:07.5", "12:05.0", "1:02:09.3": what the fields and the clock show (tenths of a second). */
export function formatClock(seconds, { tenths = true } = {}) {
  const total = Math.max(0, Number(seconds) || 0);
  const scaled = Math.round(total * (tenths ? 10 : 1));
  const whole = tenths ? Math.floor(scaled / 10) : scaled;
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  const s = String(whole % 60).padStart(2, "0");
  const frac = tenths ? `.${scaled % 10}` : "";
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}${frac}` : `${m}:${s}${frac}`;
}

/**
 * Seconds from what the user typed: "75", "1:15", "1:15.5", "1:02:03", "1:15,5" (comma decimals) and
 * "1m15s" / "1h2m3s" / "45s"; null when it is not a time.
 */
export function parseClock(text) {
  const raw = String(text ?? "").trim().replace(",", ".");
  if (!raw) return null;
  const units = /^(?:(\d+(?:\.\d+)?)h)?\s*(?:(\d+(?:\.\d+)?)m(?!s))?\s*(?:(\d+(?:\.\d+)?)s?)?$/i.exec(raw);
  if (units && /[hms]/i.test(raw) && (units[1] || units[2] || units[3])) {
    return (Number(units[1]) || 0) * 3600 + (Number(units[2]) || 0) * 60 + (Number(units[3]) || 0);
  }
  const parts = raw.split(":");
  if (parts.length > 3 || parts.some((p) => !/^\d+(\.\d+)?$/.test(p))) return null;
  if (parts.slice(0, -1).some((p) => p.includes("."))) return null; // only the seconds may have a fraction
  return parts.reduce((acc, p) => acc * 60 + Number(p), 0);
}
