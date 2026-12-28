import test from "node:test";
import assert from "node:assert/strict";
import {
  MIN_CLIP_S,
  defaultSelection,
  formatClock,
  moveSelection,
  parseClock,
  setEnd,
  setStart,
  validSelection,
} from "../src/lib/clip.js";
import { buildDownloadPayload, normalizeSection } from "../src/lib/payload.js";
import { clipKey, downloadKey, latestByUrl } from "../src/lib/progress.js";

test("defaultSelection starts at the playhead and stays inside the video", () => {
  assert.deepEqual(defaultSelection(10, 300), { start: 10, end: 40 });
  assert.deepEqual(defaultSelection(290, 300), { start: 270, end: 300 }); // pulled back
  assert.deepEqual(defaultSelection(5, 12), { start: 0, end: 12 }); // shorter than the default length
  assert.equal(defaultSelection(0, 0), null); // no duration (live, not loaded)
});

test("setStart / setEnd push the other edge and keep the length", () => {
  const sel = { start: 10, end: 40 };
  assert.deepEqual(setStart(sel, 25, 300), { start: 25, end: 40 });
  assert.deepEqual(setStart(sel, 50, 300), { start: 50, end: 80 }); // past the end: the end goes along
  assert.deepEqual(setStart(sel, 290, 300), { start: 290, end: 300 }); // ...but not past the video
  assert.deepEqual(setStart(sel, 300, 300), { start: 299.9, end: 300 }); // never a zero-length clip
  assert.deepEqual(setStart(sel, -5, 300), { start: 0, end: 40 });
  assert.deepEqual(setEnd(sel, 35.123, 300), { start: 10, end: 35.12 });
  assert.deepEqual(setEnd(sel, 5, 300), { start: 0, end: 5 }); // before the start: the start goes along
  assert.deepEqual(setEnd(sel, 999, 300), { start: 10, end: 300 });
  assert.deepEqual(setEnd(sel, 0, 300), { start: 0, end: MIN_CLIP_S });
});

test("moveSelection keeps the length inside the video", () => {
  const sel = { start: 10, end: 40 };
  assert.deepEqual(moveSelection(sel, 100, 300), { start: 100, end: 130 });
  assert.deepEqual(moveSelection(sel, 290, 300), { start: 270, end: 300 });
  assert.deepEqual(moveSelection(sel, -3, 300), { start: 0, end: 30 });
});

test("validSelection clamps a restored selection to the video", () => {
  assert.deepEqual(validSelection({ start: 10, end: 400 }, 300), { start: 10, end: 300 });
  assert.equal(validSelection({ start: 350, end: 400 }, 300), null);
  assert.equal(validSelection({ start: "a", end: 4 }, 300), null);
  assert.equal(validSelection({ start: 1, end: 4 }, 0), null);
});

test("formatClock and parseClock", () => {
  assert.equal(formatClock(7.5), "0:07.5");
  assert.equal(formatClock(725), "12:05.0");
  assert.equal(formatClock(3729.29), "1:02:09.3");
  assert.equal(formatClock(59.96), "1:00.0"); // rounding carries into the minute
  assert.equal(formatClock(3725, { tenths: false }), "1:02:05");
  for (const [text, seconds] of [
    ["75", 75],
    ["1:15", 75],
    ["1:15.5", 75.5],
    ["1:15,5", 75.5],
    ["01:02:03", 3723],
    ["1m15s", 75],
    ["1h2m3s", 3723],
    ["45s", 45],
    ["2m", 120],
    [" 0:07.5 ", 7.5],
  ]) {
    assert.equal(parseClock(text), seconds, text);
  }
  for (const bad of ["", "abc", "1:2:3:4", "1.5:20", "-3", "1::2", "ms"]) assert.equal(parseClock(bad), null, bad);
  assert.equal(parseClock(formatClock(3729.3)), 3729.3); // what the field shows reads back
});

test("a clip travels in the payload and is followed under its own key", () => {
  assert.deepEqual(normalizeSection({ start: 12.345, end: 40 }), { start: 12.35, end: 40 });
  assert.equal(normalizeSection({ start: 5, end: 5.05 }), null);
  assert.equal(normalizeSection({ start: "1", end: 4 }), null);
  assert.equal(normalizeSection(null), null);
  const body = buildDownloadPayload({ urls: ["https://www.youtube.com/watch?v=abcdefghijk"], section: { start: 10, end: 25.5 } });
  assert.deepEqual(body.section, { start: 10, end: 25.5 });
  assert.equal(buildDownloadPayload({ urls: ["https://x.com/a.mp4"] }).section, undefined);

  const url = "https://www.youtube.com/watch?v=abcdefghijk";
  const key = clipKey(url, { start: 10, end: 25.5 });
  assert.equal(key, "https://www.youtube.com/watch?v=abcdefghijk [10.00-25.50]");
  assert.equal(downloadKey(key), key); // the popup's sent marks read it back unchanged
  const map = latestByUrl([
    { url, status: "concluido", created: 1 },
    { url, status: "baixando", created: 2, section: { start: 10, end: 25.5 } },
  ]);
  assert.equal(map.get(downloadKey(url)).status, "concluido"); // the whole video's button
  assert.equal(map.get(key).status, "baixando"); // the clip's button
});
