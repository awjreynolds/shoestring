"use strict";
const statusView = document.querySelector("#status");
let busy = false, timer;

// Stable labels through a refresh, even when counts or order change.
function key(element) {
  const path = [];
  for (let node = element; node; node = node.parentElement.closest("details")) {
    const title = node.firstElementChild;
    const label = title.querySelector(".numbers > span, span:first-child") || title;
    path.push(label.firstChild.textContent.trim().split(" · ")[0]);
  }
  return JSON.stringify(path);
}

async function refresh() {
  if (busy || document.hidden) return;
  busy = true;
  try {
    const response = await fetch("/status");
    if (!response.ok) throw new Error();
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    const next = page.querySelector("#status");
    if (!next) throw new Error();
    const open = new Set(Array.from(statusView.querySelectorAll("details[open]"), key));
    const focus = document.activeElement.closest("details");
    let restore;
    for (const node of next.querySelectorAll("details")) {
      node.open = open.has(key(node));
      if (focus && key(focus) === key(node)) restore = node.firstElementChild;
    }
    if (!statusView.isEqualNode(next)) {
      statusView.replaceChildren(...next.childNodes);
      restore?.focus({preventScroll:true});
    }
    document.querySelector("#offline")?.remove();
  } catch {
    if (!document.querySelector("#offline")) {
      const warning = document.createElement("p");
      warning.id = "offline";
      warning.textContent = "No connection. These readings are old.";
      statusView.before(warning);
    }
  } finally {
    busy = false;
    clearTimeout(timer);
    timer = setTimeout(refresh, statusView.textContent.includes("Reading…") ? 1500 : 10000);
  }
}
document.addEventListener("visibilitychange", refresh);
timer = setTimeout(refresh, 1000);
