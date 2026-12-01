// The transient editor for an audio file of the PC (pages/transient.html?id=<job>). Cachalot showed the Windows file
// picker, analyzed the file and opened this tab (through its bridge's editor page, see src/lib/localtransient.js).

import { createTransientView } from "../popup/transient.js";

async function message(type, extra = {}) {
  try {
    const res = await chrome.runtime.sendMessage({ type, ...extra });
    return res || { ok: false, error: "internal" };
  } catch (err) {
    return { ok: false, error: "internal", message: String(err?.message || err) };
  }
}

async function closeTab() {
  try {
    const tab = await chrome.tabs.getCurrent();
    if (tab?.id != null) return void (await chrome.tabs.remove(tab.id));
  } catch {
    // falls back to window.close
  }
  window.close();
}

function init() {
  const jobId = new URLSearchParams(location.search).get("id") || "";
  const host = document.getElementById("editor");
  const view = createTransientView({
    request: { jobId },
    title: "",
    message,
    onClose: closeTab,
    onRename: (text) => {
      if (text) document.title = `${text} · Cachalot`;
    },
  });
  host.append(view.node);
  // the title comes from Cachalot (the file's name) once the job answers
  const titleEl = view.node.querySelector(".tr-title");
  if (titleEl) {
    new MutationObserver(() => {
      const text = titleEl.textContent.trim();
      if (text) document.title = `${text} · Cachalot`;
    }).observe(titleEl, { childList: true, characterData: true, subtree: true });
  }
  window.addEventListener("pagehide", () => view.destroy());
}

init();
