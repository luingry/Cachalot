// Transient mode on an audio file of the PC. Cachalot shows the Windows file picker, analyzes the file and opens
// Chrome on its bridge's page http://127.0.0.1:<port>/transient/editor?id=<job> (Chrome only takes web URLs on its
// command line); the extension turns that tab into its own editor page, pages/transient.html?id=<job>.

import { DEFAULT_PORT, LAST_PORT } from "./bridge.js";

export const EDITOR_PAGE = "pages/transient.html";

/** The job id when url is Cachalot's editor page on one of the bridge's ports (or the overridden one); null otherwise. */
export function editorJobFromUrl(url, { port = null } = {}) {
  let u;
  try {
    u = new URL(String(url || ""));
  } catch {
    return null;
  }
  if (u.protocol !== "http:" || u.hostname !== "127.0.0.1" || u.pathname !== "/transient/editor") return null;
  const p = Number(u.port);
  const known = (p >= DEFAULT_PORT && p <= LAST_PORT) || (port != null && p === Number(port));
  if (!known) return null;
  const id = u.searchParams.get("id") || "";
  return /^[0-9a-f]{12}$/.test(id) ? id : null;
}

/** The extension page that edits a job (relative to the extension's root). */
export function editorPagePath(id) {
  return `${EDITOR_PAGE}?id=${encodeURIComponent(id)}`;
}
