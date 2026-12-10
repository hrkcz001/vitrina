"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

class Element {
  constructor(name = "div", id = "") {
    this.localName = name; this.id = id; this.children = []; this.attrs = new Map();
    this.listeners = new Map(); this.properties = new Map(); this.computed = {};
    this.rect = { left: 0, top: 0, width: 18, height: 18 };
    this.style = {
      setProperty: (k, v) => this.properties.set(k, String(v)),
      getPropertyValue: k => this.properties.get(k) || "",
      removeProperty: k => this.properties.delete(k),
    };
  }
  get parentElement() { return this.parentNode; }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  getAttribute(k) { return this.attrs.get(k) ?? null; }
  hasAttribute(k) { return this.attrs.has(k); }
  removeAttribute(k) { this.attrs.delete(k); }
  appendChild(n) { n.remove(); n.parentNode = this; this.children.push(n); return n; }
  remove() { if (this.parentNode) this.parentNode.children.splice(this.parentNode.children.indexOf(this), 1); this.parentNode = null; }
  getBoundingClientRect() { return this.rect; }
  addEventListener(t, f) { if (!this.listeners.has(t)) this.listeners.set(t, new Set()); this.listeners.get(t).add(f); }
  removeEventListener(t, f) { this.listeners.get(t)?.delete(f); }
  emit(t, e = {}) { for (const f of this.listeners.get(t) || []) f({ target: this, ...e }); }
}
function deferred() { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; }
async function settle() { for (let i = 0; i < 12; ++i) await Promise.resolve(); }
function fixture(options = {}) {
  const root = new Element("html", "main-window");
  const nav = root.appendChild(new Element("toolbar", "nav-bar"));
  const flyout = nav.appendChild(new Element("hbox", "min-right-flyout"));
  const native = flyout.appendChild(new Element("toolbarbutton", "downloads-button"));
  const anchor = native.appendChild(new Element("box", "downloads-indicator-anchor"));
  anchor.rect = { left: 1140, top: 7, width: 18, height: 18 };
  const progress = native.appendChild(new Element("box", "downloads-indicator-progress-inner"));
  const hamburger = nav.appendChild(new Element("toolbarbutton", "PanelUI-menu-button"));
  hamburger.rect = { left: 1180, top: 0, width: 32, height: 32 };
  const browser = root.appendChild(new Element("browser", "selected-browser"));
  browser.rect = { left: 0, top: 60, width: 1200, height: 700 };
  const animations = [], observers = [], timers = new Map(), errors = [];
  let timerId = 0, open = false, topWindow;
  const motion = new Element(); motion.matches = !!options.reduced;
  const doc = { documentElement: root, visibilityState: "visible", getElementById(id) {
    const walk = n => n.id === id ? n : n.children.map(walk).find(Boolean);
    return walk(root) || null;
  }, createElementNS(ns, name) {
    const node = new Element(name);
    node.animate = (frames, timing) => {
      const animation = new Element(); const done = deferred();
      Object.assign(animation, { node, frames, timing, finished: done.promise,
        finish() { done.resolve(); }, cancel() { this.cancelled = true; done.reject(new Error("Cancelled")); } });
      animations.push(animation); return animation;
    }; return node;
  } };
  const win = new Element("window"); Object.assign(win, { document: doc, closed: false,
    gBrowser: { selectedBrowser: browser }, innerWidth: 1200, innerHeight: 800,
    matchMedia: () => motion,
    MutationObserver: class { constructor(cb) { this.cb = cb; observers.push(this); } observe() {} disconnect() { this.disconnected = true; } },
    getComputedStyle: el => ({ display: "block", visibility: "visible", opacity: "1", ...el.computed,
      getPropertyValue: k => el.style.getPropertyValue(k) }),
    setTimeout: (cb, delay) => { timers.set(++timerId, { cb, delay }); return timerId; }, clearTimeout: id => timers.delete(id),
  });
  topWindow = win;
  const entries = [...(options.existing || [])], views = new Set();
  const list = { adds: 0, removes: 0, async getAll() { return options.baseline ? options.baseline.promise : [...entries]; },
    async addView(view) { this.adds++; if (options.registration) await options.registration.promise; views.add(view); entries.forEach(d => view.onDownloadAdded(d)); },
    removeView(view) { this.removes++; views.delete(view); },
    add(download) { entries.push(download); for (const view of views) view.onDownloadAdded(download); },
  };
  const downloads = { PUBLIC: "public", PRIVATE: "private", requested: [], async getList(type) { this.requested.push(type); return options.listPending ? options.listPending.promise : list; } };
  const modules = { Downloads: downloads, PrivateBrowsingUtils: { isWindowPrivate: () => !!options.private },
    BrowserWindowTracker: { getTopWindow: args => { assert.equal(args.private, !!options.private); return topWindow; } } };
  const context = vm.createContext({ Services: {}, console: { error: (...args) => errors.push(args) },
    ChromeUtils: { importESModule: uri => {
      const key = Object.keys(modules).find(k => uri.endsWith(`/${k}.sys.mjs`));
      assert.ok(key, `Known Gecko import: ${uri}`); return { [key]: modules[key] };
    } },
  });
  const file = path.join(__dirname, "../extension/downloads.js");
  if (fs.existsSync(file)) vm.runInContext(fs.readFileSync(file, "utf8"), context);
  function setOpen(value) {
    open = value; root.setAttribute("right-menu-open", String(value));
    flyout.computed.opacity = value ? "1" : "0";
    hamburger.computed.visibility = value ? "hidden" : "visible";
    observers.filter(o => !o.disconnected).forEach(o => o.cb([]));
  }
  setOpen(false);
  return { api: context.VitrinaDownloads, win, doc, root, native, anchor, hamburger, progress, browser,
    flyout, animations, observers, timers, errors, list, downloads, views, motion, setOpen,
    options: { isOpen: () => open }, setTop(value) { topWindow = value; },
    notify() { observers.filter(o => !o.disconnected).forEach(o => o.cb([])); },
  };
}

test("flight stylesheet is fixed, pointer-transparent, and independent of native indicator rules", () => {
  const file = path.join(__dirname, "../extension/themes/downloads.css");
  assert.ok(fs.existsSync(file), "shared downloads stylesheet must be provided");
  const css = fs.readFileSync(file, "utf8");
  assert.match(css, /position:\s*fixed\s*!important/);
  assert.match(css, /pointer-events:\s*none\s*!important/);
  assert.match(css, /prefers-reduced-motion:\s*reduce/);
  assert.doesNotMatch(css, /#downloads-(?:button|indicator)/, "native sprite/progress styling remains Firefox-owned");
});

test("hamburger mirrors native progress and attention only while the icon is hidden", async () => {
  const f = fixture(); const cleanup = f.api.setup(f.win, f.options); await settle();
  f.native.setAttribute("progress", "true"); f.native.setAttribute("attention", "warning");
  f.progress.style.setProperty("--download-progress-pcent", "42%"); f.notify();
  assert.equal(f.hamburger.getAttribute("data-vitrina-download-progress"), "true");
  assert.equal(f.hamburger.getAttribute("data-vitrina-download-attention"), "warning");
  assert.equal(f.hamburger.style.getPropertyValue("--vitrina-download-progress"), "42%");
  f.setOpen(true);
  assert.equal(f.hamburger.hasAttribute("data-vitrina-download-progress"), false);
  assert.equal(f.hamburger.hasAttribute("data-vitrina-download-attention"), false);
  assert.equal(f.native.getAttribute("attention"), "warning", "proxy cannot acknowledge native attention");
  f.setOpen(false); f.native.removeAttribute("progress"); f.native.removeAttribute("attention"); f.notify();
  assert.equal(f.hamburger.hasAttribute("data-vitrina-download-progress"), false);
  assert.equal(f.hamburger.hasAttribute("data-vitrina-download-attention"), false);
  cleanup();
  assert.equal(f.hamburger.style.getPropertyValue("--vitrina-download-progress"), "");
  assert.ok(f.observers.every(o => o.disconnected));
});

test("unload during async view registration removes a late registered view", async () => {
  const registration = deferred(); const f = fixture({ registration });
  const cleanup = f.api.setup(f.win, f.options); await settle();
  assert.equal(f.api.setup(f.win, f.options), cleanup, "setup is idempotent");
  assert.equal(f.list.adds, 1);
  f.win.emit("unload"); cleanup();
  registration.resolve(); await settle();
  assert.equal(f.list.removes, 2, "remove again after pending registration settles");
  assert.equal(f.views.size, 0);
  assert.equal(f.animations.length, 0);
});

test("reduced motion suppresses flights and cancels one already running", async () => {
  const f = fixture({ reduced: true }); const cleanup = f.api.setup(f.win, f.options); await settle();
  f.list.add({ source: { isPrivate: false } });
  assert.equal(f.animations.length, 0);
  f.motion.matches = false; f.motion.emit("change");
  f.list.add({ source: { isPrivate: false } });
  assert.equal(f.animations.length, 1);
  f.motion.matches = true; f.motion.emit("change"); await settle();
  assert.equal(f.animations[0].cancelled, true);
  assert.equal(f.animations[0].node.parentNode, null);
  cleanup();
  assert.equal(f.motion.listeners.get("change")?.size || 0, 0);
});

test("targets the visible native anchor and snapshots its CSS-pixel destination", async () => {
  const f = fixture(); f.api.setup(f.win, f.options); await settle();
  f.setOpen(true);
  f.list.add({ source: { isPrivate: false } });
  const flight = f.animations.at(-1);
  assert.equal(flight.node.getAttribute("data-target"), "downloads-indicator-anchor");
  const startX = parseFloat(flight.node.style.getPropertyValue("left"));
  const startY = parseFloat(flight.node.style.getPropertyValue("top"));
  assert.ok(startY > f.browser.rect.top && startY < f.browser.rect.top + f.browser.rect.height / 2);
  const dx = f.anchor.rect.left + f.anchor.rect.width / 2 - startX;
  const dy = f.anchor.rect.top + f.anchor.rect.height / 2 - startY;
  assert.ok(flight.frames.at(-1).transform.includes(`translate(${dx}px, ${dy}px)`));
  const snapshot = JSON.stringify(flight.frames);
  f.setOpen(false); f.anchor.rect.left = 900;
  assert.equal(JSON.stringify(flight.frames), snapshot, "menu changes cannot redirect a running flight");
  f.setOpen(true); f.flyout.computed.opacity = "0";
  f.hamburger.computed.visibility = "visible";
  f.list.add({ source: { isPrivate: false } });
  assert.equal(f.animations.at(-1).node.getAttribute("data-target"), "PanelUI-menu-button", "invisible flyout cannot receive the arrow");
});

test("routes a download only to the latest browser window of the matching privacy class", async () => {
  for (const isPrivate of [false, true]) {
    const f = fixture({ private: isPrivate });
    const cleanup = f.api.setup(f.win, f.options); await settle();
    assert.deepEqual(f.downloads.requested, [isPrivate ? "private" : "public"]);
    f.list.add({ source: { isPrivate: !isPrivate } });
    assert.equal(f.animations.length, 0, "opposite privacy state never leaks into this window");
    f.setTop({});
    f.list.add({ source: { isPrivate } });
    assert.equal(f.animations.length, 0, "background window does not duplicate foreground flight");
    f.setTop(f.win);
    f.list.add({ source: { isPrivate } });
    assert.equal(f.animations.length, 1);
    cleanup(); await settle();
  }
});

test("new list entries fly to the hamburger without replaying existing downloads", async () => {
  const old = { source: { isPrivate: false } };
  const f = fixture({ existing: [old] });
  assert.equal(typeof f.api?.setup, "function", "VitrinaDownloads.setup must be provided");
  const native = f.native, cleanup = f.api.setup(f.win, f.options);
  assert.equal(typeof cleanup, "function");
  await settle();
  assert.deepEqual(f.downloads.requested, ["public"]);
  assert.equal(f.animations.length, 0, "existing downloads are only a baseline");
  f.list.add({ source: { isPrivate: false } });
  assert.equal(f.animations.length, 1);
  assert.equal(f.animations[0].node.parentNode, f.root, "root sibling escapes flyout/toolbox clipping");
  assert.equal(f.animations[0].node.getAttribute("data-target"), "PanelUI-menu-button");
  assert.equal(f.animations[0].node.getAttribute("aria-hidden"), "true");
  assert.equal(f.doc.getElementById("downloads-button"), native, "native widget is never replaced");
  f.animations[0].finish(); await settle();
  assert.equal(f.animations[0].node.parentNode, null, "finished flight is removed");
  cleanup();
});
