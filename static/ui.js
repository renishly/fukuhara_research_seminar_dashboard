// The only hand-written browser code on the site. Everything else is HTML
// attributes (HTMX and Alpine.js).
//   1. Drag to pan the timeline.
//   2. Centring the timeline on today (or on the date kept when zooming).
//   3. Drop zones: dropping files onto upload fields.
//   4. Small parts: tabs, filters, the outputs' legend, labels beside the cursor.
//   5. Your own page: your name turns into "You".
//   6. The Redang callout.
//   7. Opening pages: cards swipe, and what's shown while waiting.
//   8. Signing in.
//   9. Opening outputs and monitors in a pop-up window.
//  10. Monitors: folding a long list, and arranging your own.
// If anything here fails, links, forms and scrolling still work as usual.

const calm = matchMedia("(prefers-reduced-motion: reduce)");
const all = (selector, root = document) => [...root.querySelectorAll(selector)];

// ---------------------------------------------------------------------------
// 1. Drag to pan. Any element with a data-pan attribute can be dragged with
// the mouse. A press that moves less than 6 pixels is a normal click (so
// class boxes still open); a longer movement pans instead, and the
// click that ends it is swallowed. Touch screens already scroll with fingers,
// so only the mouse is handled here.
// ---------------------------------------------------------------------------
(() => {
  const CLICK_DISTANCE = 6;
  let drag = null; // {frame, x, y, left, top, moved}

  document.addEventListener("pointerdown", (event) => {
    const frame = event.target.closest("[data-pan]");
    if (!frame || event.pointerType !== "mouse" || event.button !== 0) return;
    if (event.target.closest("input, textarea, select, button")) return;
    event.preventDefault(); // don't start selecting text (clicks still work)
    drag = { frame, x: event.clientX, y: event.clientY, left: frame.scrollLeft, top: frame.scrollTop, moved: false };
  });

  document.addEventListener("pointermove", (event) => {
    if (!drag) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < CLICK_DISTANCE) return;
    drag.moved = true;
    drag.frame.classList.add("panning");
    drag.frame.scrollLeft = drag.left - dx;
    drag.frame.scrollTop = drag.top - dy;
    event.preventDefault();
  });

  document.addEventListener("pointerup", () => {
    if (!drag) return;
    const wasPan = drag.moved;
    drag.frame.classList.remove("panning");
    drag = null;
    if (wasPan) {
      // Swallow the click that follows a pan, so nothing opens by accident.
      const swallow = (event) => { event.stopPropagation(); event.preventDefault(); };
      document.addEventListener("click", swallow, { capture: true, once: true });
      setTimeout(() => document.removeEventListener("click", swallow, { capture: true }), 0);
    }
  });

  // Stop the browser dragging links and images instead of panning.
  document.addEventListener("dragstart", (event) => {
    if (event.target.closest("[data-pan]")) event.preventDefault();
  });
})();

// ---------------------------------------------------------------------------
// 2. Centring. The server (timeline.py) works out every position in pixels;
// the timeline says which x position belongs in the middle of the screen
// (data-center-x). The "Today" button (data-scroll-to) scrolls back to today.
// ---------------------------------------------------------------------------
function centreTimeline() {
  const frame = document.getElementById("timeline-frame");
  const canvas = frame && frame.querySelector("[data-center-x]");
  if (canvas) frame.scrollLeft = Number(canvas.dataset.centerX) - frame.clientWidth / 2;
}

// The month (as a number with a fraction) now in the middle of the timeline.
// The zoom buttons send it, so zooming keeps the same date in the middle.
function timelineCenter() {
  const frame = document.getElementById("timeline-frame");
  const canvas = frame && frame.querySelector("[data-center-x]");
  if (!canvas) return "";
  const middle = frame.scrollLeft + frame.clientWidth / 2;
  return Number(canvas.dataset.firstMonth) + middle / Number(canvas.dataset.pxPerMonth);
}

document.addEventListener("htmx:afterSettle", (event) => {
  if (event.target.id === "timeline-frame") centreTimeline();
});
document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-scroll-to]");
  const frame = button && document.getElementById(button.dataset.target);
  if (!frame) return;
  const canvas = frame.querySelector("[data-today-x]");
  frame.scrollTo({ left: Number(canvas.dataset.todayX) - frame.clientWidth / 2, behavior: "smooth" });
});

// ---------------------------------------------------------------------------
// 3. Drop zones (templates/partials/dropzone.html). Files dropped on a
// [data-dropzone] go into its file input (added to the ones already chosen,
// or replacing it for single-file fields), and the chosen files are listed,
// each with a button to take it out. Files dropped anywhere else are ignored,
// so a near miss doesn't open the file in the browser and lose the form.
// Uses event delegation, so pop-ups loaded later by HTMX work too.
// ---------------------------------------------------------------------------
(() => {
  const hasFiles = (event) => event.dataTransfer && Array.from(event.dataTransfer.types).includes("Files");
  const zoneOf = (target) => target instanceof Element ? target.closest("[data-dropzone]") : null;
  const usable = (zone) => zone && !zone.querySelector("input[type=file]").disabled;

  function humanSize(bytes) {
    const units = ["B", "KB", "MB", "GB"];
    let size = bytes, unit = 0;
    while (size >= 1024 && unit < units.length - 1) { size /= 1024; unit += 1; }
    return `${unit ? size.toFixed(1) : size} ${units[unit]}`;
  }

  function setFiles(input, files) {
    const transfer = new DataTransfer();
    files.forEach((file) => transfer.items.add(file));
    input.files = transfer.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function showList(zone) {
    const input = zone.querySelector("input[type=file]");
    const list = zone.querySelector("[data-dropzone-list]");
    list.replaceChildren(...Array.from(input.files).map((file, index) => {
      const item = document.createElement("li");
      const name = document.createElement("span");
      name.className = "name";
      name.textContent = file.name;
      const size = document.createElement("span");
      size.className = "size";
      size.textContent = humanSize(file.size);
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "btn btn-ghost btn-xs";
      remove.textContent = "\u00d7";
      remove.setAttribute("aria-label", `Remove ${file.name}`);
      remove.dataset.dropzoneRemove = index;
      item.append(name, size, remove);
      return item;
    }));
  }

  let over = null; // the zone files are being dragged over
  const highlight = (zone) => {
    if (over === zone) return;
    if (over) over.classList.remove("dragging");
    over = zone;
    if (over) over.classList.add("dragging");
  };

  document.addEventListener("dragover", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault(); // never let the browser open a dropped file
    const zone = zoneOf(event.target);
    event.dataTransfer.dropEffect = usable(zone) ? "copy" : "none";
    highlight(usable(zone) ? zone : null);
  });
  document.addEventListener("dragleave", (event) => {
    if (!event.relatedTarget || !zoneOf(event.relatedTarget)) highlight(null);
  });
  document.addEventListener("drop", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    highlight(null);
    const zone = zoneOf(event.target);
    if (!usable(zone)) return;
    const input = zone.querySelector("input[type=file]");
    const dropped = Array.from(event.dataTransfer.files);
    setFiles(input, input.multiple ? [...Array.from(input.files), ...dropped] : dropped.slice(0, 1));
  });

  // Choosing with the file chooser adds to the files already chosen too
  // (browsers would replace them): remember them when the chooser opens.
  document.addEventListener("change", (event) => {
    const zone = zoneOf(event.target);
    if (!zone || event.target.type !== "file") return;
    const input = event.target;
    if (event.isTrusted && input.multiple && zone.keptFiles && zone.keptFiles.length) {
      const kept = zone.keptFiles;
      zone.keptFiles = null;
      setFiles(input, [...kept, ...Array.from(input.files)]); // comes back here, untrusted
      return;
    }
    showList(zone);
  });
  document.addEventListener("click", (event) => {
    const button = event.target instanceof Element && event.target.closest("[data-dropzone-remove]");
    if (!button) {
      const zone = zoneOf(event.target);
      if (zone) zone.keptFiles = Array.from(zone.querySelector("input[type=file]").files);
      return;
    }
    event.preventDefault(); // don't open the file chooser
    const input = zoneOf(button).querySelector("input[type=file]");
    const keep = Array.from(input.files).filter((_, index) => index !== Number(button.dataset.dropzoneRemove));
    setFiles(input, keep);
  });
  // A form reset empties the inputs: empty the lists too.
  document.addEventListener("reset", (event) => {
    setTimeout(() => event.target.querySelectorAll("[data-dropzone]").forEach(showList), 0);
  });
})();

// ---------------------------------------------------------------------------
// 4. Small parts.
// ---------------------------------------------------------------------------

// The outputs' list ([data-feed]) shows 5; "Show more" opens the rest. Its
// legend: point at a type to shrink the others, click it to show only that.
const FEED_LIMIT = 5;
function showFeed(card, type, open) {
  const feed = card.querySelector("[data-feed]");
  feed.dataset.type = type;
  feed.dataset.open = open ? "1" : "";
  const fits = all("li", feed).filter((row) => {
    const match = !type || row.dataset.type === type;
    row.hidden = !match;
    return match;
  });
  if (!open) fits.slice(FEED_LIMIT).forEach((row) => { row.hidden = true; });
  const more = feed.querySelector("[data-more]");
  more.hidden = fits.length <= FEED_LIMIT;
  const arrow = document.createElement("span");
  arrow.setAttribute("aria-hidden", "true");
  arrow.textContent = open ? "\u25b2" : "\u25bc";
  more.replaceChildren(open ? "Show fewer " : `Show ${fits.length - FEED_LIMIT} more `, arrow);
  all("[data-type-btn]", card).forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.typeBtn === type)));
  hintFeed(card, "");
}
function hintFeed(card, type) {
  const feed = card.querySelector("[data-feed]"), list = feed.querySelector("ul");
  const on = type && !feed.dataset.type;
  // The card keeps its height while the others give up their space.
  if (on && !list.style.minHeight) list.style.minHeight = `${list.offsetHeight}px`;
  if (!on) list.style.minHeight = "";
  all("li", list).forEach((row) => {
    const dim = Boolean(on) && row.dataset.type !== type;
    if (dim) row.style.setProperty("--h", `${row.offsetHeight}px`);
    row.classList.toggle("dim", dim);
  });
}

// A person's tabs (person.html): the whole page is already here, so they only
// show and hide its parts, and put ?show= in the address.
function showTab(main, key) {
  all("[data-show]", main).forEach((tab) => {
    const on = tab.dataset.show === key;
    tab.classList.toggle("btn-primary", on);
    if (on) tab.setAttribute("aria-current", "page"); else tab.removeAttribute("aria-current");
  });
  all("[data-sec]", main).forEach((part) => {
    part.hidden = !(part.dataset.sec === key || (key === "all" && "all" in part.dataset));
  });
  all("[data-not]", main).forEach((part) => { part.hidden = part.dataset.not === key; });
}

document.addEventListener("click", (event) => {
  const on = (selector) => event.target.closest(selector);
  let button;
  if ((button = on("[data-show]")) && !event.metaKey && !event.ctrlKey && !event.shiftKey) {
    event.preventDefault();
    const main = button.closest("main"), tabs = all("[data-show]", main), key = button.dataset.show;
    const from = tabs.findIndex((tab) => tab.classList.contains("btn-primary")), to = tabs.indexOf(button);
    if (from === to) return;
    swipe(Math.sign(to - from), () => showTab(main, key));
    history.replaceState(history.state, "", key === "all" ? location.pathname : `?show=${key}`);
  }
  if ((button = on("[data-type-btn]"))) {
    showFeed(button.closest(".card"), button.getAttribute("aria-pressed") === "true" ? "" : button.dataset.typeBtn, false);
  }
  if ((button = on("[data-more]"))) {
    const feed = button.closest("[data-feed]");
    showFeed(feed.closest(".card"), feed.dataset.type, !feed.dataset.open);
  }
  // Forecasts: the last 4 or 8 weeks.
  if ((button = on("[data-w]"))) {
    all("[data-w]").forEach((b) => b.classList.toggle("btn-primary", b === button));
    all("[data-weeks]").forEach((table) => { table.hidden = table.dataset.weeks !== button.dataset.w; });
  }
  // Coursework: assignments, exams or both.
  if ((button = on("[data-only]"))) {
    all("[data-only]").forEach((b) => b.classList.toggle("btn-primary", b === button));
    all("main [data-kind]").forEach((part) => {
      part.hidden = Boolean(button.dataset.only) && part.dataset.kind !== button.dataset.only;
    });
  }
  // Chat: a suggestion fills the box and sends it.
  if ((button = on("[data-ask]"))) {
    const form = document.getElementById("chat-form");
    form.querySelector("textarea").value = button.textContent.trim();
    form.requestSubmit();
  }
});
for (const [enter, leave] of [["pointerover", "pointerout"], ["focusin", "focusout"]]) {
  document.addEventListener(enter, (event) => {
    const button = event.target.closest?.("[data-type-btn]");
    if (button) hintFeed(button.closest(".card"), button.dataset.typeBtn);
  });
  document.addEventListener(leave, (event) => {
    const button = event.target.closest?.("[data-type-btn]");
    if (button && !button.contains(event.relatedTarget)) hintFeed(button.closest(".card"), "");
  });
}

function chatBottom() {
  const log = document.getElementById("chat-log");
  if (log) log.scrollTop = log.scrollHeight;
}
document.addEventListener("htmx:afterSettle", chatBottom);

// The label beside the cursor: [data-tip] is its text; [data-rich] has it in a <template>.
(() => {
  const tip = document.getElementById("tip");
  const fill = (part) => {
    if ("rich" in part.dataset) tip.replaceChildren(part.querySelector("template").content.cloneNode(true));
    else tip.textContent = part.dataset.tip;
    tip.hidden = false;
  };
  const place = (x, y) => {
    tip.style.left = `${Math.max(8, Math.min(x + 12, innerWidth - tip.offsetWidth - 8))}px`;
    tip.style.top = `${Math.max(8, y - tip.offsetHeight - 10)}px`;
  };
  document.addEventListener("pointerover", (event) => {
    const part = event.target.closest("[data-tip],[data-rich]");
    if (part) { fill(part); place(event.clientX, event.clientY); } else tip.hidden = true;
  });
  document.addEventListener("pointermove", (event) => { if (!tip.hidden) place(event.clientX, event.clientY); });
  document.addEventListener("focusin", (event) => {
    const part = event.target.closest("[data-rich]");
    if (!part) return;
    fill(part);
    const box = part.getBoundingClientRect();
    place(box.left, box.top);
  });
  document.addEventListener("focusout", () => { tip.hidden = true; });
  document.addEventListener("click", () => { tip.hidden = true; });
})();

// ---------------------------------------------------------------------------
// 5. Your own page ([data-me]): your name is deleted letter by letter and
// "You" typed instead, every time you open it.
// ---------------------------------------------------------------------------
let typing;
function meetYou(main, animate) {
  clearTimeout(typing);
  const heading = main.querySelector("[data-me]");
  if (!heading) return;
  const marker = heading.closest(".who").querySelector(".pm"), name = [...heading.textContent.trim()], you = "You";
  if (calm.matches || !animate) {
    heading.textContent = you;
    marker.classList.add("pm-me");
    return;
  }
  let typed = 0;
  const step = () => {
    if (name.length) {
      name.pop();
      heading.textContent = name.join("") || "\u200b"; // keeps the line's height
      typing = setTimeout(step, 55);
    } else if (typed < you.length) {
      typed += 1;
      heading.textContent = you.slice(0, typed);
      if (typed === you.length) marker.classList.add("pm-me");
      else typing = setTimeout(step, 130);
    }
  };
  typing = setTimeout(step, 650);
}

// ---------------------------------------------------------------------------
// 6. The Redang callout beside Composition. It grows when the cursor comes
// near or after 5 seconds in view, then grows more and disappears, and its
// space closes. Once per sign-in, across all pages (data-login on <body>).
// ---------------------------------------------------------------------------
const callout = (() => {
  const NEAR = 130, STAY = 5000, HOLD = 3000, HOLD_NEAR = 1500, LEAVE = 600, SEEN = 1000;
  const KEY = "redang-callout";
  const mark = document.body.dataset.login || "";
  let used = false;
  try { used = localStorage.getItem(KEY) === mark; } catch (error) {}
  let now = null; // {jump, spot, timer, since, watcher}

  const popped = () => now && now.jump.classList.contains("pop");
  const after = (work, ms) => { clearTimeout(now.timer); now.timer = setTimeout(work, ms); };
  function useUp(atOnce) {
    used = true;
    try { localStorage.setItem(KEY, mark); } catch (error) {}
    const { jump } = now;
    jump.classList.remove("pop");
    jump.classList.add("gone");
    setTimeout(() => jump.parentElement?.classList.remove("has-jump"), atOnce ? 0 : 260);
  }
  function leave() {
    if (used || !popped()) return;
    if (now.jump.matches(":hover, :focus-visible")) after(leave, LEAVE); // stays while in use
    else useUp(false);
  }
  function pop(hold) {
    if (used || popped()) return;
    now.jump.classList.add("pop");
    after(leave, hold);
  }
  document.addEventListener("pointermove", (event) => {
    if (used || !now || event.pointerType === "touch" || popped() || !now.jump.offsetParent) return;
    const box = now.spot.getBoundingClientRect();
    const dx = Math.max(box.left - event.clientX, 0, event.clientX - box.right);
    const dy = Math.max(box.top - event.clientY, 0, event.clientY - box.bottom);
    if (Math.hypot(dx, dy) < NEAR) pop(HOLD_NEAR);
  }, { passive: true });
  // Several linked agents: show which slices open a Redang page.
  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-light]");
    const pie = button && button.parentElement.querySelector(".pie");
    if (!pie) return;
    pie.classList.add("lit");
    pie.scrollIntoView({ block: "nearest", behavior: calm.matches ? "auto" : "smooth" });
    setTimeout(() => pie.classList.remove("lit"), 4000);
  });

  return (main) => { // called for every page shown
    if (now) { clearTimeout(now.timer); now.watcher.disconnect(); now = null; }
    const jump = main.querySelector(".jump");
    if (!jump) return;
    if (used) { jump.parentElement.classList.remove("has-jump"); return; }
    now = { jump, spot: jump.parentElement.querySelector(".jump-spot"), timer: 0, since: 0 };
    now.watcher = new IntersectionObserver((entries) => {
      if (used) return;
      clearTimeout(now.timer);
      jump.classList.remove("pop");
      if (entries[entries.length - 1].isIntersecting) {
        now.since = performance.now();
        after(() => pop(HOLD), STAY);
      } else if (now.since) {
        if (performance.now() - now.since > SEEN) useUp(true); // seen, then scrolled away
        now.since = 0;
      }
    }, { threshold: 0.9 });
    now.watcher.observe(now.spot);
  };
})();

// ---------------------------------------------------------------------------
// 7. Opening pages. A link to another page of the site is fetched here, and
// only the top bar and <main> are replaced. The cards swipe sideways (by
// data-order: which page is further right); headings stay put. If it takes a
// while, the space for the cards says what is happening (partials/loading.html).
// ---------------------------------------------------------------------------
const CARDS = ".card, .gen-frame";
function cardsOf(main) {
  return all(CARDS, main).filter((card) => card.offsetParent && !card.parentElement.closest(CARDS));
}
function swipe(direction, change) {
  const moving = direction && !calm.matches;
  const leaving = !moving ? [] : cardsOf(document.querySelector("main")).map((card) => [card, card.getBoundingClientRect()])
    .filter(([, box]) => box.bottom > 0 && box.top < innerHeight);
  all(".ghosts").forEach((old) => old.remove());
  const ghosts = document.createElement("div");
  ghosts.className = "ghosts";
  ghosts.inert = true;
  ghosts.setAttribute("aria-hidden", "true");
  leaving.forEach(([card, box]) => {
    const copy = card.cloneNode(true);
    all("iframe", copy).forEach((frame) => frame.remove());
    [copy, ...all("*", copy)].forEach((part) => { // only a picture: nothing in it may run
      for (const { name } of [...part.attributes]) if (/^(id|name|x-|hx-|@|:)/.test(name)) part.removeAttribute(name);
    });
    copy.style.cssText += `;position:absolute;margin:0;left:${box.left}px;top:${box.top}px;width:${box.width}px;height:${box.height}px`;
    ghosts.append(copy);
  });
  change();
  if (!moving) return;
  const far = document.documentElement.clientWidth, how = { duration: 380, easing: "cubic-bezier(.3,.7,.2,1)" };
  document.body.append(ghosts);
  [...ghosts.children].forEach((copy) => copy.animate(
    [{ transform: "none", opacity: 1 }, { transform: `translateX(${-direction * far}px)`, opacity: 0.2 }], { ...how, fill: "forwards" }));
  setTimeout(() => ghosts.remove(), 400);
  cardsOf(document.querySelector("main")).forEach((card) => card.animate(
    [{ transform: `translateX(${direction * far}px)`, opacity: 0.2 }, { transform: "none", opacity: 1 }], how));
}

// Everything a page needs once it's on the screen.
function settle(main, animate) {
  all("[data-feed]", main).forEach((feed) => showFeed(feed.closest(".card"), "", false));
  all("[data-mons]", main).forEach((box) => foldMonitors(box, false));
  meetYou(main, animate);
  callout(main);
  centreTimeline();
  chatBottom();
  // "+ Add agent output" on a class page leads here, and opens the form.
  const add = new URLSearchParams(location.search).get("add"), button = main.querySelector("[data-add]");
  if (add) {
    history.replaceState(history.state, "", location.pathname);
    if (button) htmx.ajax("GET", `${button.getAttribute("hx-get")}?pick=${encodeURIComponent(add)}`, { target: "#modal" });
  }
}

// ---------------------------------------------------------------------------
// 9. An output or a monitor opens in a pop-up over the page (partials/look.html).
// Its link still works as a link: with Ctrl/Cmd, in a new tab, or if this fails.
// (Before part 7's click handler, which would open the link as a page.)
// ---------------------------------------------------------------------------
document.addEventListener("click", async (event) => {
  const from = event.target.closest('[data-popup], a[href^="/agent-outputs/"]:not([data-full])');
  if (!from || event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  const modal = document.getElementById("modal"), wait = document.createElement("div");
  wait.className = "modal modal-open";
  wait.innerHTML = '<div class="modal-box max-w-xs" role="status">Opening&hellip;</div>';
  wait.addEventListener("click", () => wait.remove()); // changed your mind
  modal.replaceChildren(wait);
  try {
    const reply = await fetch(from.dataset.popup || `${from.getAttribute("href")}/popup`);
    const text = await reply.text();
    if (!wait.isConnected) return;
    if (!reply.ok || reply.redirected) throw new Error(reply.status);
    modal.innerHTML = text;
    htmx.process(modal);
    modal.querySelector("h3").focus({ preventScroll: true });
    // Closed: back to the link it was opened from.
    new MutationObserver((_, watch) => {
      if (modal.children.length) return;
      watch.disconnect();
      if (from.isConnected) from.focus({ preventScroll: true });
    }).observe(modal, { childList: true });
  } catch (error) {
    if (!wait.isConnected) return;
    wait.remove();
    if (from.href) location.assign(from.href);
  }
});

const opening = (() => {
  const SHOW = 300, SLOW = 6000, GIVE_UP = 60000, REFRESH_AFTER = 30000;
  let current = null; // the page being fetched: {url, control, timers}
  let lastText = "";

  function stop() {
    if (!current) return;
    current.control.abort();
    current.timers.forEach(clearTimeout);
    clearInterval(current.tick);
    current = null;
  }
  // Put a state where the cards are: the heading and the menus stay.
  function say(key) {
    const main = document.querySelector("main");
    let stage = main.querySelector(":scope > [data-stage]");
    if (!stage) {
      [...main.children].forEach((part) => {
        if (part.tagName !== "HEADER" && !("stay" in part.dataset)) part.hidden = true;
      });
      stage = document.createElement("div");
      stage.className = "stage";
      stage.dataset.stage = "";
      main.append(stage);
      scrollTo(0, 0);
    }
    stage.replaceChildren(document.getElementById(`ld-${key}`).content.cloneNode(true));
    clearInterval(current?.tick);
    if (key === "slow") {
      const began = Date.now() - SLOW, seconds = stage.querySelector("[data-secs]");
      current.tick = setInterval(() => { seconds.textContent = Math.round((Date.now() - began) / 1000); }, 1000);
    }
  }

  function put(text, page, direction, animate) {
    const main = page.querySelector("main"), old = document.querySelector("main");
    const change = () => {
      old.replaceWith(main);
      const bar = document.querySelector(".top-bar"), nextBar = page.querySelector(".top-bar");
      if (bar && nextBar) { bar.replaceWith(nextBar); htmx.process(nextBar); }
      document.title = page.title;
      document.body.dataset.order = page.body.dataset.order;
      htmx.process(main);
      lastText = text;
    };
    if (animate) swipe(direction, change); else change();
  }

  // options.push: add it to the history (not for Back and Forward). options.y: where to scroll.
  async function open(url, options = {}) {
    stop();
    const mine = { url, options, control: new AbortController(), timers: [] };
    current = mine;
    if (options.push) {
      history.replaceState({ ...history.state, y: scrollY }, "");
      history.pushState({}, "", url);
    }
    document.getElementById("modal").replaceChildren();
    if (!navigator.onLine) return say("offline");
    const later = (work, ms) => mine.timers.push(setTimeout(() => current === mine && work(), ms));
    later(() => say("loading"), SHOW);
    later(() => say("slow"), SLOW);
    later(() => { mine.gaveUp = true; mine.control.abort(); }, GIVE_UP);
    try {
      const reply = await fetch(url, { signal: mine.control.signal, headers: { Accept: "text/html" } });
      const text = (reply.headers.get("content-type") || "").includes("text/html") ? await reply.text() : "";
      if (current !== mine) return;
      const page = new DOMParser().parseFromString(text, "text/html");
      // Signed out meanwhile, or not a page of the site: let the browser open it.
      if (new URL(reply.url).pathname === "/login" || (reply.status < 500 && !page.querySelector("main"))) {
        return location.assign(reply.url);
      }
      mine.timers.forEach(clearTimeout);
      if (reply.status >= 500) return say("crash");
      clearInterval(mine.tick);
      current = null;
      if (reply.redirected) history.replaceState(history.state, "", reply.url + new URL(url, location.href).hash);
      const direction = Math.sign(Number(page.body.dataset.order) - Number(document.body.dataset.order));
      put(text, page, direction, true);
      settle(document.querySelector("main"), true);
      const target = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1)));
      if (target) target.scrollIntoView(); else scrollTo(0, options.y || 0);
      const heading = document.querySelector("main h1");
      if (heading) { heading.tabIndex = -1; heading.style.outline = "none"; heading.focus({ preventScroll: true }); }
    } catch (error) {
      if (current !== mine) return; // another page was opened instead
      mine.timers.forEach(clearTimeout);
      say(mine.gaveUp || navigator.onLine ? "none" : "offline");
    }
  }

  // The same page again, quietly, if it changed: there's no polling; pages
  // refresh when you come back to the tab instead.
  async function refresh() {
    const main = document.querySelector("main");
    const busy = () => current || document.querySelector("#modal > *, main .arranging, main iframe, main form [required]:focus")
      || main !== document.querySelector("main");
    if (!main || !("refresh" in main.dataset) || busy()) return;
    try {
      const reply = await fetch(location.href, { headers: { Accept: "text/html" } });
      const text = await reply.text();
      if (!reply.ok || reply.redirected || text === lastText || busy()) return;
      const page = new DOMParser().parseFromString(text, "text/html"), y = scrollY;
      const type = main.querySelector("[data-feed]")?.dataset;
      all("[data-keep]", main).forEach((part) => page.getElementById(part.id)?.replaceWith(part)); // the timeline, as it was moved
      const left = document.getElementById("timeline-frame")?.scrollLeft;
      const unfolded = Boolean(main.querySelector("[data-mons]")?.dataset.open), offOpen = Boolean(main.querySelector(".mons-off")?.open);
      put(text, page, 0, false);
      const fresh = document.querySelector("main");
      all("[data-feed]", fresh).forEach((feed) => showFeed(feed.closest(".card"), type?.type || "", Boolean(type?.open)));
      all("[data-mons]", fresh).forEach((box) => foldMonitors(box, unfolded));
      all(".mons-off", fresh).forEach((part) => { part.open = offOpen; });
      meetYou(fresh, false);
      callout(fresh);
      if (left !== undefined) document.getElementById("timeline-frame").scrollLeft = left;
      scrollTo(0, y);
    } catch (error) {} // it will try again next time
  }

  let hiddenAt = 0;
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) hiddenAt = Date.now();
    else if (hiddenAt && Date.now() - hiddenAt > REFRESH_AFTER) refresh();
  });

  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-again]")) {
      event.preventDefault();
      if (current) open(current.url, { y: current.options.y }); else location.reload();
      return;
    }
    const link = event.target.closest("a[href]");
    if (!link || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const url = new URL(link.href, location.href);
    if (link.target || link.hasAttribute("download") || url.origin !== location.origin || !document.body.dataset.login) return;
    if (/^\/(files|static|login|register|dashboard_connector)/.test(url.pathname)) return;
    if (url.hash && url.pathname === location.pathname && url.search === location.search) return; // a place on this page
    event.preventDefault();
    open(url.href, { push: true });
  });
  history.scrollRestoration = "manual";
  addEventListener("popstate", (event) => open(location.href, { y: event.state?.y }));
  addEventListener("pagehide", () => history.replaceState({ ...history.state, y: scrollY }, ""));
  addEventListener("online", () => { if (current) open(current.url, { y: current.options.y }); });
  return { open, refresh };
})();

document.addEventListener("DOMContentLoaded", () => {
  const main = document.querySelector("main");
  if (!main) return;
  settle(main, true);
  if (history.state?.y && !location.hash) scrollTo(0, history.state.y);
});

// ---------------------------------------------------------------------------
// 8. Signing in ([data-signin]): says what is happening while it waits, and
// tells a wrong password apart from a problem with the site.
// ---------------------------------------------------------------------------
document.addEventListener("submit", async (event) => {
  const form = event.target.closest("[data-signin]");
  if (!form) return;
  event.preventDefault();
  const button = form.querySelector("button[type=submit]"), place = document.getElementById("login-msg");
  const say = (strong, text) => {
    place.replaceChildren();
    if (!strong) return;
    const note = document.createElement("div"), bold = document.createElement("strong");
    note.className = "ld-note";
    note.setAttribute("role", "alert");
    bold.textContent = strong;
    note.append(bold, ` ${text}`);
    place.append(note);
  };
  const label = button.textContent, control = new AbortController();
  const end = () => { button.disabled = false; button.textContent = label; };
  say("");
  if (!navigator.onLine) return say("You are offline.", "Check your connection, then sign in again.");
  button.disabled = true;
  button.innerHTML = '<svg class="ld-mini" viewBox="0 0 64 64" aria-hidden="true"><path class="go" d="M10 46L22 34L32 40L44 22L56 14"/></svg>Signing in';
  const slow = setTimeout(() => say("Still signing in.", "The server may be waking up. This can take up to a minute."), 6000);
  const giveUp = setTimeout(() => control.abort(), 60000);
  try {
    const reply = await fetch(form.action, { method: "POST", body: new URLSearchParams(new FormData(form)),
      headers: { Accept: "application/json" }, signal: control.signal });
    const answer = reply.status < 500 ? await reply.json() : null;
    if (reply.ok) return location.assign(answer.next);
    end();
    if (answer) say(answer.error, reply.status === 401 ? "The site is working." : "");
    else say("The server had a problem.", "Your password was not checked. Try again in a minute.");
  } catch (error) {
    end();
    if (!navigator.onLine) say("You are offline.", "Check your connection, then sign in again.");
    else say("No answer from the server.", "Your password was not checked. Try again in a minute.");
  } finally {
    clearTimeout(slow);
    clearTimeout(giveUp);
  }
});

// ---------------------------------------------------------------------------
// 10. Monitors ([data-mons], person.html). A long list is folded. On your own
// page, the cog lets you drag the cards, move them with their arrows and hide
// them; every change is saved at once.
// ---------------------------------------------------------------------------
const MONITOR_LIMIT = 8;
function foldMonitors(box, open) {
  const cards = [...box.querySelector("[data-shown]").children], more = box.querySelector("[data-more-mons]");
  const arranging = Boolean(box.closest(".arranging")), folds = cards.length > MONITOR_LIMIT;
  box.dataset.open = open ? "1" : "";
  cards.forEach((card, index) => { card.hidden = folds && !open && !arranging && index >= MONITOR_LIMIT; });
  more.hidden = !folds || arranging;
  more.setAttribute("aria-expanded", String(open));
  const arrow = document.createElement("span");
  arrow.setAttribute("aria-hidden", "true");
  arrow.textContent = open ? "\u25b2" : "\u25bc";
  more.replaceChildren(open ? "Show fewer " : `Show ${cards.length - MONITOR_LIMIT} more `, arrow);
}

(() => {
  const HELP = "Drag, or use the arrows";
  const say = (box, text) => { box.closest(".card").querySelector("[data-mon-note]").textContent = text; };
  const ids = (box, part) => all(`[data-${part}] > [data-mon]`, box).map((card) => card.dataset.mon);

  // One request at a time, always with the newest state, so the last change wins.
  let saving = false, waiting = null;
  async function save(box) {
    if (saving) { waiting = box; return; }
    saving = true;
    const body = new URLSearchParams();
    ["shown", "hidden"].forEach((part) => ids(box, part).forEach((id) => body.append(part, id)));
    let ok = false;
    try {
      const token = JSON.parse(document.body.getAttribute("hx-headers"));
      ok = (await fetch(box.dataset.mons, { method: "POST", body, headers: token, keepalive: true })).ok;
    } catch (error) {} // offline: said below
    saving = false;
    if (waiting) { const next = waiting; waiting = null; return save(next); }
    say(box, ok ? "Saved" : "Not saved. Check your connection, then try again or reload the page.");
  }

  // Do a change to the list, and let the cards glide to their new places.
  function glide(box, change) {
    const cards = all("[data-shown] > .mon", box), before = new Map(cards.map((card) => [card, card.getBoundingClientRect()]));
    change();
    if (calm.matches) return;
    cards.forEach((card) => {
      if (!card.isConnected || card.classList.contains("held")) return;
      const from = before.get(card), to = card.getBoundingClientRect();
      if (from.left !== to.left || from.top !== to.top) {
        card.animate([{ transform: `translate(${from.left - to.left}px, ${from.top - to.top}px)` }, { transform: "none" }],
          { duration: 160, easing: "ease-out" });
      }
    });
  }

  // After hiding or unhiding: the numbers on the tabs, the empty note, the hidden part.
  function recount(box, by) {
    const shown = ids(box, "shown").length, off = ids(box, "hidden").length;
    all('[data-show="monitors"],[data-show="all"]').forEach((tab) => {
      tab.textContent = tab.textContent.replace(/\d+$/, (n) => Number(n) + by);
    });
    const none = box.querySelector("[data-none]");
    none.hidden = shown > 0;
    none.textContent = "All your monitors are hidden.";
    box.querySelector("[data-off-count]").textContent = off;
    box.querySelector(".mons-off").hidden = !off;
    const section = box.closest("[data-sec]");
    if (shown) section.dataset.all = ""; else delete section.dataset.all;
    foldMonitors(box, Boolean(box.dataset.open));
    save(box);
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-arrange],[data-more-mons],[data-move],[data-hide],[data-unhide]");
    if (!button) return;
    const box = button.closest(".card").querySelector("[data-mons]"), list = box.querySelector("[data-shown]");
    const card = button.closest("[data-mon]");
    if ("arrange" in button.dataset) {
      const on = box.closest(".card").classList.toggle("arranging");
      button.setAttribute("aria-pressed", String(on));
      foldMonitors(box, Boolean(box.dataset.open));
      say(box, on ? HELP : "Always the newest value");
    } else if ("moreMons" in button.dataset) {
      foldMonitors(box, !box.dataset.open);
    } else if ("move" in button.dataset) {
      const up = button.dataset.move === "-1", other = up ? card.previousElementSibling : card.nextElementSibling;
      if (!other) return;
      glide(box, () => (up ? other.before(card) : other.after(card)));
      button.focus({ preventScroll: true });
      card.scrollIntoView({ block: "nearest" });
      save(box);
    } else if ("hide" in button.dataset) {
      const next = (card.nextElementSibling || card.previousElementSibling)?.querySelector("[data-hide]");
      glide(box, () => box.querySelector("[data-hidden]").append(card));
      card.hidden = false;
      recount(box, -1);
      (next || box.closest(".card").querySelector("[data-arrange]")).focus({ preventScroll: true });
    } else {
      list.append(card);
      recount(box, 1);
      if (card.hidden) foldMonitors(box, true); // show where it went
      box.closest(".card").querySelector("[data-arrange]").focus({ preventScroll: true });
    }
  });

  // Dragging: a mouse can take a card anywhere, a finger by its grip (so the
  // page still scrolls). The card moves into the place it's held over.
  let held = null; // {card, box, id, x, y, order, over, rest}
  function follow() {
    if (!held) return;
    const edge = 70;
    if (held.y < edge) scrollBy(0, -12); else if (held.y > innerHeight - edge) scrollBy(0, 12);
    settleIn();
    requestAnimationFrame(follow);
  }
  function settleIn() {
    const { card, box } = held;
    const over = document.elementFromPoint(held.x, held.y)?.closest(".mon");
    if (over !== held.over && performance.now() > held.rest) {
      held.over = over;
      if (over && over !== card && over.parentElement === card.parentElement) {
        const later = card.compareDocumentPosition(over) & Node.DOCUMENT_POSITION_FOLLOWING;
        glide(box, () => (later ? over.after(card) : over.before(card)));
        held.rest = performance.now() + 180; // until the others are in place
      }
    }
  }
  function drop(cancelled) {
    if (!held) return;
    if (!cancelled) { // where it was let go counts, even right after another move
      all("[data-shown] > .mon", held.box).forEach((one) => one.getAnimations().forEach((move) => move.finish()));
      held.rest = 0;
      settleIn();
    }
    const { card, box, order } = held, list = card.parentElement;
    card.classList.remove("held");
    held = null;
    if (cancelled) order.forEach((one) => list.append(one));
    else if (order.some((one, index) => one !== list.children[index])) save(box);
  }
  document.addEventListener("pointerdown", (event) => {
    const card = event.target.closest?.(".arranging [data-shown] > .mon");
    if (!card || event.button || event.target.closest("button")) return;
    if (event.pointerType !== "mouse" && !event.target.closest(".grip")) return;
    event.preventDefault();
    held = { card, box: card.closest("[data-mons]"), id: event.pointerId, x: event.clientX, y: event.clientY,
      order: [...card.parentElement.children], over: card, rest: 0 };
    card.classList.add("held");
    requestAnimationFrame(follow);
  });
  document.addEventListener("pointermove", (event) => {
    if (held && event.pointerId === held.id) { held.x = event.clientX; held.y = event.clientY; }
  });
  document.addEventListener("pointerup", (event) => { if (held?.id === event.pointerId) drop(false); });
  document.addEventListener("pointercancel", (event) => { if (held?.id === event.pointerId) drop(true); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") drop(true); });
  // A file's link in a card isn't dragged or opened while arranging.
  ["dragstart", "click"].forEach((kind) => document.addEventListener(kind, (event) => {
    if (event.target.closest?.(".arranging [data-shown] > .mon a")) { event.preventDefault(); event.stopPropagation(); }
  }, true));
})();
