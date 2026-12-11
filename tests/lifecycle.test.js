"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
function apiHarness({ failChrome = false } = {}) {
  const events = [];
  const windows = [];
  const context = {
    ExtensionAPI: class {},
    Services: {
      io: { newURI: (...args) => args[0] },
      scriptloader: { loadSubScript(url, scope) {
        events.push(["module", url]);
        const name = url.includes("bookmarks.js") ? "VitrinaBookmarks" : "VitrinaDownloads";
        scope[name] = { setup: win => {
          events.push(["setup", name, win]);
          return () => events.push(["cleanup", name, win]);
        } };
      } },
      wm: { getEnumerator: () => windows },
      obs: { addObserver: (_fn, topic) => events.push(["add", topic]), removeObserver: () => {}, notifyObservers: () => {} },
    },
    Cc: { "@mozilla.org/addons/addon-manager-startup;1": { getService: () => ({ registerChrome: () => { if (failChrome) throw Error("registration failed"); return { destruct() {} }; } }) } },
    Ci: {}, ChromeUtils: { generateQI: () => () => {} }, URL, console: { error: (...args) => events.push(["error", ...args]) },
  };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../extension/api.js"), "utf8"), context);
  const api = new context.vitrina();
  api.extension = { rootURI: {}, manifest: { version: "1.2.0" } };
  return { api, events, windows, context };
}
test("startup can retry after chrome registration fails", () => {
  const { api } = apiHarness({ failChrome: true });
  assert.throws(() => api.start("ink"), /registration failed/);
  assert.notEqual(api.started, true);
});
test("one broken window does not prevent observing later windows", () => {
  const { api, windows, events } = apiHarness();
  windows.push({ gBrowserInit: { delayedStartupFinished: true } }, { gBrowserInit: { delayedStartupFinished: true } });
  let visited = 0;
  api.setupWindow = () => { visited++; if (visited === 1) throw Error("window not ready"); };
  assert.doesNotThrow(() => api.start("ink"));
  assert.equal(visited, 2);
  assert.ok(events.some(([kind, topic]) => kind === "add" && topic === "browser-delayed-startup-finished"));
});
test("theme sheet URLs change with the installed extension version", () => {
  const { api } = apiHarness();
  assert.equal(api.sheetURL("ink"), "chrome://vitrina/content/ink.css?v=1.2.0");
});
test("repair reloads a lost per-window theme sheet", () => {
  const { api } = apiHarness();
  const calls = [];
  const win = {
    closed: false,
    document: { documentElement: {}, getElementById: () => ({ isConnected: true }), },
    getComputedStyle: () => ({ getPropertyValue: () => "" }),
    windowUtils: { USER_SHEET: 1, removeSheetUsingURIString: url => calls.push(["remove",url]), loadSheetUsingURIString: url => calls.push(["load",url]) },
  };
  api.theme = "ink";
  api.windows = new Map([[win, {sheet:api.sheetURL("ink") }]]);
  api.repairWindow(win);
  assert.deepEqual(calls.map(c => c[0]), ["remove", "load"]);
});
test("repair rebuilds missing menu containers after toolbar customization", () => {
  const { api } = apiHarness();
  let cleaned = false, rebuilt = false;
  const win = {closed:false, document:{documentElement:{}, getElementById:()=>null}, getComputedStyle:()=>({getPropertyValue:()=>"ink"})};
  api.theme = "ink";
  api.windows = new Map([[win, {cleanup:()=>{cleaned=true;}}]]);
  api.setupWindow = () => { rebuilt = true; };
  api.repairWindow(win);
  assert.ok(cleaned && rebuilt);
});
test("production startup loads both companion modules once", () => {
  const { api, events } = apiHarness();
  api.start("ink");
  api.start("ink");
  assert.deepEqual(events.filter(([kind]) => kind === "module").map(([, url]) => url), [
    "chrome://vitrina-modules/content/bookmarks.js",
    "chrome://vitrina-modules/content/downloads.js",
  ]);
});

function browserWindow(events) {
  const listeners = new Map();
  return {
    gBrowserInit: { delayedStartupFinished: true },
    gBrowser: { tabContainer: { addEventListener() {}, removeEventListener() {} }, addProgressListener() {}, removeProgressListener() {} },
    document: { documentElement: { style: { removeProperty() {} } } },
    addEventListener(type, fn) { listeners.set(type, fn); },
    removeEventListener(type) { listeners.delete(type); },
    unload() { listeners.get("unload")?.(); },
    windowUtils: { USER_SHEET: 1,
      loadSheetUsingURIString: url => events.push(["load", url]),
      removeSheetUsingURIString: url => events.push(["remove", url]),
    },
  };
}
test("production windows initialize and clean both companions with shared sheets", () => {
  const { api, events, windows } = apiHarness();
  api.ensureWidgets = () => {};
  api.setupMenus = () => ({ cleanup: () => events.push(["menus-cleanup"]), updateMenuOptions() {} });
  api.refresh = () => {};
  const first = browserWindow(events);
  windows.push(first);
  api.start("ink");
  const second = browserWindow(events);
  api.windowObserver(second);
  assert.equal(events.filter(([kind]) => kind === "setup").length, 4);
  for (const file of ["bookmarks", "downloads"]) {
    const expected = `chrome://vitrina/content/${file}.css?v=1.2.0`;
    assert.equal(events.filter(([kind, url]) => kind === "load" && url === expected).length, 2);
  }
  api.applyTheme("gloss");
  assert.equal(events.filter(([kind]) => kind === "setup").length, 4, "theme changes must not duplicate listeners");
  first.unload();
  assert.equal(events.filter(([kind]) => kind === "cleanup").length, 2);
  api.onShutdown(false);
  assert.equal(events.filter(([kind]) => kind === "cleanup").length, 4);
  assert.equal(events.filter(([kind, url]) => kind === "remove" && /(?:bookmarks|downloads)\.css/.test(url)).length, 4);
});

function menuWindow() {
  class Element {
    constructor(id = "") {
      this.id = id; this.children = []; this.parentNode = null;
      this.attrs = new Map();
      this.listeners = new Map();
      this.style = { setProperty() {}, removeProperty() {} };
      this.classList = { add() {}, remove() {}, contains: () => false };
    }
    get firstChild() { return this.children[0] || null; }
    get nextSibling() { return this.parentNode?.children[this.parentNode.children.indexOf(this) + 1] || null; }
    get isConnected() { return this === root || !!this.parentNode?.isConnected; }
    appendChild(el) { return this.insertBefore(el, null); }
    insertBefore(el, next) {
      assert.ok(!next || next.parentNode === this, "reference is not a child of this parent");
      if (el === next) return el;
      el.remove();
      const index = next ? this.children.indexOf(next) : this.children.length;
      assert.ok(index >= 0);
      this.children.splice(index, 0, el); el.parentNode = this; return el;
    }
    remove() { if (this.parentNode) this.parentNode.children.splice(this.parentNode.children.indexOf(this), 1); this.parentNode = null; }
    setAttribute(key, value) { this.attrs.set(key, value); }
    getAttribute(key) { return this.attrs.get(key) ?? null; }
    removeAttribute(key) { this.attrs.delete(key); }
    addEventListener(type, fn) { this.listeners.set(type, fn); }
    removeEventListener(type) { this.listeners.delete(type); }
    click() { this.listeners.get("click")?.({ preventDefault() {}, stopPropagation() {} }); }
    querySelectorAll() { return this.children.filter(el => el.id.endsWith("-browser-action")); }
  }
  const root = new Element("root");
  const nav = root.appendChild(new Element("nav-bar"));
  const target = nav.appendChild(new Element("nav-bar-customization-target"));
  const widget = target.appendChild(new Element("fixture-browser-action"));
  nav.appendChild(new Element("PanelUI-button"));
  nav.appendChild(new Element("PanelUI-menu-button"));
  const timers = new Map(), observers = [];
  let nextId = 0;
  const lookup = (el, id) => el.id === id ? el : el.children.map(child => lookup(child, id)).find(Boolean);
  const doc = { documentElement: root, getElementById: id => lookup(root, id), querySelector: () => null,
    createXULElement: () => new Element(), addEventListener() {}, removeEventListener() {} };
  const win = { document: doc, PanelUI: { show() { this.shown = (this.shown || 0) + 1; } },
    setTimeout(fn) { timers.set(++nextId, fn); return nextId; },
    clearTimeout: id => timers.delete(id),
    MutationObserver: class { constructor(fn) { this.callback = fn; observers.push(this); } observe() {} disconnect() {} } };
  return { win, root, target, widget, timers, observers };
}

test("menu cleanup cancels the pending pinned-widget update", () => {
  const { api } = apiHarness();
  const f = menuWindow();
  const menus = api.setupMenus(f.win);
  assert.equal(f.timers.size, 1);
  const queuedTimer = [...f.timers.values()][0];
  menus.cleanup();
  queuedTimer();
  f.observers[0].callback();
  menus.updateMenuOptions(true, true);
  menus.cleanup();
  for (const fn of f.timers.values()) fn();
  assert.equal(f.widget.parentNode, f.target, "late updates must not move native buttons into a detached deck");
  assert.equal(f.widget.isConnected, true);
  assert.equal(f.timers.size, 0, "cleanup must cancel the pending timeout");
  assert.equal(f.root.attrs.has("has-pinned-extensions"), false);
});

test("menu cleanup cancels a queued app-menu open and clears its anchor", () => {
  const { api } = apiHarness();
  const f = menuWindow();
  const menus = api.setupMenus(f.win);
  f.win.document.getElementById("min-settings-btn").click();
  const callbacks = [...f.timers.values()];
  assert.equal(callbacks.length, 2, "pinned update and app-menu open are both queued");
  assert.equal(f.root.attrs.get("panelui-anchor"), "true");
  menus.cleanup();
  assert.equal(f.root.attrs.has("panelui-anchor"), false);
  for (const callback of callbacks) callback();
  assert.equal(f.win.PanelUI.shown || 0, 0, "stale callback must not open the native menu");
  assert.equal(f.root.attrs.has("panelui-anchor"), false);
  assert.equal(f.timers.size, 0);
});

test("native widgets restore even when their former next sibling moved away", () => {
  const { context } = apiHarness();
  const inserted = [];
  const parent = { insertBefore(el,next) { assert.ok(!next || next.parentNode === this); inserted.push(el.id); el.parentNode=this; } };
  const a = {id:"back",removeAttribute(){}}, b={id:"forward",removeAttribute(){}};
  context.restoreMovedWidgets([{el:a,parent,next:b},{el:b,parent,next:null}]);
  assert.deepEqual(inserted,["forward","back"]);
});

test("startup preserves native buttons abandoned by a failed legacy cleanup", () => {
  const { api } = apiHarness();
  const f = menuWindow(), doc = f.win.document;
  const create = id => { const el = doc.createXULElement("hbox"); el.id = id; return el; };
  const nav = doc.getElementById("nav-bar");
  const control = nav.appendChild(create("min-control-box"));
  const left = control.appendChild(create("min-nav-flyout"));
  const right = nav.appendChild(create("min-right-flyout"));
  const deck = nav.appendChild(create("min-pinned-deck"));
  const back = left.appendChild(create("back-button"));
  const forward = left.appendChild(create("forward-button"));
  const extensions = right.appendChild(create("unified-extensions-button"));
  for (const el of [back, forward, extensions, f.widget]) el.setAttribute("data-vitrina-moved", "1");
  deck.appendChild(f.widget);
  // 1.1.11 restored Back before Forward. insertBefore throws without detaching
  // Back, aborting cleanup and leaving all three native nodes in stale menus.
  assert.throws(() => f.target.insertBefore(back, forward), /reference is not a child/);
  assert.equal(back.parentNode, left);
  const menus = api.setupMenus(f.win);
  for (const [el, parent] of [[back,"min-nav-flyout"], [forward,"min-nav-flyout"], [extensions,"min-right-flyout"]]) {
    assert.equal(doc.getElementById(el.id), el, `${el.id} must retain its native identity`);
    assert.equal(el.parentNode, doc.getElementById(parent));
    assert.equal(el.isConnected, true);
  }
  menus.updateMenuOptions(true, true);
  assert.equal(f.widget.parentNode, doc.getElementById("min-pinned-deck"));
  assert.equal(nav.children.filter(el => el.id === "min-pinned-deck").length, 1);
  menus.cleanup();
  for (const el of [back, forward, extensions, f.widget]) assert.equal(el.parentNode, f.target);
  const again = api.setupMenus(f.win);
  assert.equal(doc.getElementById("back-button"), back);
  assert.equal(doc.getElementById("unified-extensions-button"), extensions);
  again.cleanup();
});

test("legacy recovery preserves an unmarked pinned action after failed restoration", () => {
  const { api } = apiHarness();
  const f = menuWindow(), doc = f.win.document;
  const create = id => { const el = doc.createXULElement("toolbaritem"); el.id = id; return el; };
  const deck = doc.getElementById("nav-bar").appendChild(create("min-pinned-deck"));
  const next = f.target.appendChild(create("second-browser-action"));
  for (const el of [f.widget, next]) {
    el.setAttribute("data-vitrina-moved", "1");
    deck.appendChild(el);
  }
  // Legacy cleanup removes the marker before attempting the invalid insertion.
  f.widget.removeAttribute("data-vitrina-moved");
  assert.throws(() => f.target.insertBefore(f.widget, next), /reference is not a child/);
  assert.equal(f.widget.parentNode, deck);
  const menus = api.setupMenus(f.win);
  menus.updateMenuOptions(true, true);
  for (const el of [f.widget, next]) {
    assert.equal(doc.getElementById(el.id), el, "native action identity must survive recovery");
    assert.equal(el.parentNode, doc.getElementById("min-pinned-deck"));
    assert.equal(el.isConnected, true);
  }
  menus.cleanup();
  for (const el of [f.widget, next]) assert.equal(el.parentNode, f.target);
});
