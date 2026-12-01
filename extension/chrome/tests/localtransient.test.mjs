import { test } from "node:test";
import assert from "node:assert/strict";
import { editorJobFromUrl, editorPagePath } from "../src/lib/localtransient.js";

test("Cachalot's editor page on a bridge port gives its job id", () => {
  assert.equal(editorJobFromUrl("http://127.0.0.1:47821/transient/editor?id=0123456789ab"), "0123456789ab");
  assert.equal(editorJobFromUrl("http://127.0.0.1:47830/transient/editor?id=abcdefabcdef&x=1"), "abcdefabcdef");
  assert.equal(editorJobFromUrl("http://127.0.0.1:5000/transient/editor?id=0123456789ab", { port: 5000 }), "0123456789ab");
});

test("anything else is not the editor page", () => {
  for (const url of [
    "http://127.0.0.1:5000/transient/editor?id=0123456789ab", // not a bridge port
    "http://localhost:47821/transient/editor?id=0123456789ab",
    "https://127.0.0.1:47821/transient/editor?id=0123456789ab",
    "http://127.0.0.1:47821/transient/editorx?id=0123456789ab",
    "http://127.0.0.1:47821/transient/editor?id=../../etc",
    "http://127.0.0.1:47821/transient/editor",
    "https://example.com/transient/editor?id=0123456789ab",
    "not a url",
    null,
  ]) {
    assert.equal(editorJobFromUrl(url), null, String(url));
  }
});

test("the extension page for a job", () => {
  assert.equal(editorPagePath("0123456789ab"), "pages/transient.html?id=0123456789ab");
});
