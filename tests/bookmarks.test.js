"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

const PREF = "extensions.vitrina.bookmarks.rows";
const A = "bookmarkA___", B = "bookmarkB___", C = "bookmarkC___";
class Element {
  constructor(name = "hbox", id = "") {
    this.localName = name; this.id = id; this.children = []; this.attrs = new Map();
    this.listeners = new Map(); this.properties = new Map();
    this.style = {
      setProperty: (k, v, priority = "") => this.properties.set(k, [String(v), priority]),
      getPropertyValue: k => this.properties.get(k)?.[0] || "",
      getPropertyPriority: k => this.properties.get(k)?.[1] || "",
      removeProperty: k => this.properties.delete(k),
    };
    this.rect = { left: 0, top: 0, right: 320, bottom: 56, width: 320, height: 56 };
  }
  setAttribute(k,v) { this.attrs.set(k, String(v)); }
  getAttribute(k) { return this.attrs.get(k) ?? null; }
  hasAttribute(k) { return this.attrs.has(k); }
  removeAttribute(k) { this.attrs.delete(k); }
  appendChild(n) { return this.insertBefore(n, null); }
  insertBefore(n, before) {
    n.remove(); n.parentNode = this;
    const i = before ? this.children.indexOf(before) : -1;
    this.children.splice(i < 0 ? this.children.length : i, 0, n); return n;
  }
  remove() { if (this.parentNode) this.parentNode.children.splice(this.parentNode.children.indexOf(this), 1); this.parentNode = null; }
  contains(n) { return n === this || this.children.some(c => c.contains(n)); }
  getBoundingClientRect() { return this.rect; }
  addEventListener(t, fn) { if (!this.listeners.has(t)) this.listeners.set(t, new Set()); this.listeners.get(t).add(fn); }
  removeEventListener(t, fn) { this.listeners.get(t)?.delete(fn); }
  emit(t, props = {}) {
    const e = { target: this, originalTarget: props.target || this, clientX: 5, clientY: 5,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() { this.stopped = true; }, stopImmediatePropagation() { this.stopped = true; this.immediateStopped = true; }, ...props };
    for (const fn of this.listeners.get(t) || []) { fn(e); if (e.immediateStopped) break; }
    return e;
  }
}
function fixture(raw = "", guids = [A, B], shared = null) {
  const root = new Element("window", "main-window");
  const toolbar = root.appendChild(new Element("toolbar", "PersonalToolbar"));
  const personal = toolbar.appendChild(new Element("toolbaritem", "personal-bookmarks"));
  const places = personal.appendChild(new Element("hbox", "PlacesToolbar"));
  const items = places.appendChild(new Element("scrollbox", "PlacesToolbarItems"));
  const nodes = guids.map((bookmarkGuid, index) => ({ bookmarkGuid, title: bookmarkGuid, icon: "icon", itemId: index + 1, parent: null }));
  const result = { bookmarkGuid: "toolbar_____", childCount: nodes.length, getChild: i => nodes[i] };
  nodes.forEach(n => n.parent = result);
  const view = { _resultNode: result, _rootElt: items,
    _insertNewItem(n, parent, before) { const e = new Element("toolbarbutton"); e._placesNode = n; e.setAttribute("label", n.title); parent.insertBefore(e, before); return e; },
    promiseRebuilt: () => Promise.resolve(),
    _cleanupDragDetails() {},
  };
  nodes.forEach(n => view._insertNewItem(n, items)); places._placesView = view; personal._placesView = view;
  const doc = Object.assign(new Element("document"), { documentElement: root, getElementById: id => {
    const walk = e => e.id === id ? e : e.children.map(walk).find(Boolean);
    return walk(root) || null;
  }, createXULElement: name => new Element(name), createElement: name => new Element(name),
    createElementNS: (_namespace, name) => new Element(name) });
  const observers = shared?.observers || [], mutations = [], timers = new Map(); let nextTimer = 0;
  const prefs = shared?.prefs || { value: raw, writes: 0,
    getStringPref: () => prefs.value, setStringPref(k, v) { assert.equal(k, PREF); prefs.value = v; prefs.writes++; for (const o of observers) o.observe(null, "nsPref:changed", k); },
    addObserver: (k, fn) => observers.push(fn), removeObserver: (k, fn) => observers.splice(observers.indexOf(fn), 1),
  };
  const win = new Element("window"); Object.assign(win, { document: doc, closed: false, URL,
    MutationObserver: class { constructor(cb) { this.cb = cb; mutations.push(this); } observe() {} disconnect() { this.disconnected = true; } },
    setTimeout: cb => { timers.set(++nextTimer, cb); return nextTimer; }, clearTimeout: id => timers.delete(id),
    requestAnimationFrame: cb => { timers.set(++nextTimer, cb); return nextTimer; }, cancelAnimationFrame: id => timers.delete(id),
    getComputedStyle: () => ({ direction: "ltr", getPropertyValue: k => ({ "--vitrina-bookmark-row-height": "28px", "--vitrina-bookmark-cell-width": "32px" })[k] || "" }),
    PlacesUtils: { instanceId: "current-session", bookmarks: { toolbarGuid: "toolbar_____" }, getConcreteItemGuid: n => n.bookmarkGuid,
      nodeIsFolderOrShortcut: n => !!n.folder, nodeIsTagQuery: () => false,
    }, PlacesUIUtils: { isFolderReadOnly: () => false },
    PlacesInsertionPoint: function(options) { Object.assign(this, { index: -1 }, options); },
    PlacesControllerDragHelper: { canDrop: () => true, async onDrop() {} },
  });
  const errors = [];
  const context = vm.createContext({ Services: { prefs }, console: { error: (...e) => errors.push(e) }, ChromeUtils: {}, Ci: { nsITreeView: { DROP_BEFORE: -1 } } });
  const file = path.join(__dirname, "../extension/bookmarks.js");
  if (fs.existsSync(file)) vm.runInContext(fs.readFileSync(file, "utf8"), context);
  const api = shared?.api || context.VitrinaBookmarks;
  function flush() { for (let i = 0; timers.size && i < 20; ++i) { const batch = [...timers.values()]; timers.clear(); batch.forEach(fn => fn()); } assert.equal(timers.size, 0, "render loop terminates"); }
  return { api, win, doc, toolbar, personal, places, items, prefs, observers, mutations, timers, view, nodes, errors, flush };
}

test("keeps native bookmark nodes in Places order with two explicit default rows", () => {
  const f = fixture();
  assert.equal(typeof f.api?.setup, "function", "VitrinaBookmarks.setup must be provided");
  const native = [...f.items.children];
  const cleanup = f.api.setup(f.win); f.flush();
  assert.equal(typeof cleanup, "function");
  assert.equal(f.items.style.getPropertyValue("--vitrina-bookmark-rows"), "2");
  assert.deepEqual(f.items.children, native);
  assert.equal(native[0].style.getPropertyValue("grid-row"), "1");
  assert.equal(native[1].style.getPropertyValue("grid-column"), "2");
  assert.equal(f.api.getState(f.win).rowCount, 2);
  cleanup();
});

test("edge plus proximity reveals only the nearby side and leaves native hits untouched", () => {
  const f=fixture();
  f.toolbar.rect={left:0,top:32,right:1366,bottom:88,width:1366,height:56};
  const original=f.win.getComputedStyle;
  f.win.getComputedStyle=e=>e===f.toolbar ? {getPropertyValue:k=>k==="--vitrina-bookmark-reveal-distance" ? "6px" : ""} : original(e);
  const cleanup=f.api.setup(f.win);f.flush();
  const left=f.doc.getElementById("vitrina-bookmarks-add-page"),right=f.doc.getElementById("vitrina-bookmarks-add-row");
  assert.equal(left.parentNode.parentNode,f.toolbar,"page action must use the same outer toolbar anchor as proximity");
  assert.equal(right.parentNode,f.toolbar,"row action must not follow empty Places centering");
  const event=f.toolbar.emit("mousemove",{clientX:4,clientY:74});
  assert.equal(left.hasAttribute("data-near"),true);
  assert.equal(right.hasAttribute("data-near"),false);
  assert.equal(!!event.defaultPrevented,false,"proximity is observation, not an input overlay");
  f.toolbar.emit("mousemove",{clientX:15,clientY:46});
  assert.equal(left.hasAttribute("data-near"),false,"selector centers must not reveal an overlay over themselves");
  f.toolbar.emit("mousemove",{clientX:1362,clientY:74});
  assert.equal(left.hasAttribute("data-near"),false);
  assert.equal(right.hasAttribute("data-near"),true);
  f.toolbar.emit("mouseleave");
  assert.equal(right.hasAttribute("data-near"),false);
  cleanup();
  assert.equal(f.toolbar.listeners.get("mousemove").size,0);
  assert.equal(f.toolbar.listeners.get("mouseleave").size,0);
});

test("add row is a small separate control and persists an empty usable row", () => {
  const f = fixture(JSON.stringify({ version: 1, rowCount: 2, rows: { [B]: 1 } }));
  const cleanup = f.api.setup(f.win); f.flush();
  assert.equal(f.items.children[1].style.getPropertyValue("grid-row"), "2");
  const plus = f.doc.getElementById("vitrina-bookmarks-add-row");
  assert.ok(plus, "toolbar has add-row control");
  assert.equal(f.items.contains(plus), false, "control is not a bookmark or grid cell");
  plus.emit("command"); f.flush();
  assert.equal(f.api.getState(f.win).rowCount, 3);
  assert.equal(JSON.parse(f.prefs.value).rows[B], 1);
  assert.equal(JSON.parse(f.prefs.value).rowCount, 3);
  cleanup();
  assert.equal(f.doc.getElementById("vitrina-bookmarks-add-row"), null);
  f.api.setup(f.win); f.flush();
  assert.equal(f.api.getState(f.win).rowCount, 3);
});

const minusAt = (f, row) => f.doc.getElementById(`vitrina-bookmarks-remove-row-${row}`);
const pageAt = (f, page) => f.doc.getElementById(`vitrina-bookmarks-page-${page}`);
function openPageMenu(f, page = f.api.getState(f.win).activePage) {
  const menu=f.doc.getElementById("vitrina-bookmarks-page-menu");
  menu.triggerNode=pageAt(f,page);
  menu.emit("popupshowing");
  return f.doc.getElementById("vitrina-bookmarks-remove-page");
}

test("new bookmark pages start empty and switching restores the exact legacy layout", () => {
  const raw = JSON.stringify({version:1,rowCount:3,rows:{[A]:2,[B]:1},columns:{[A]:8,[B]:4}});
  const f = fixture(raw), native = [...f.items.children];
  const cleanup = f.api.setup(f.win); f.flush();
  assert.equal(f.prefs.value, raw, "setup never rewrites the user's saved sort");
  const plus = f.doc.getElementById("vitrina-bookmarks-add-page");
  assert.ok(plus, "pages have a separate plus on the left");
  assert.equal(pageAt(f, 0).getAttribute("label"), "I", "bookmark page labels use Roman numerals");
  assert.equal(pageAt(f, 0).getAttribute("tooltiptext"), "Bookmark page I");
  assert.equal(f.doc.getElementById("vitrina-bookmarks-page-tabs").contains(pageAt(f, 0)), true);
  assert.equal(f.doc.getElementById("vitrina-bookmarks-page-actions").contains(plus), true,
    "page plus remains outside the native indexed bookmark children");
  plus.emit("command"); f.flush();
  const state = f.api.getState(f.win);
  assert.equal(state.version, 2);
  assert.equal(state.pageCount, 2);
  assert.equal(state.activePage, 1);
  assert.equal(pageAt(f, 1).getAttribute("label"), "II", "new page labels continue in Roman numerals");
  assert.ok(native.every(e => e.style.getPropertyValue("display") === "none"), "a new page contains no existing bookmarks");
  assert.deepEqual(f.items.children, native, "native indexed children stay in Places order");
  assert.deepEqual({...state.rows}, {[A]:2,[B]:1});
  assert.deepEqual({...state.columns}, {[A]:8,[B]:4});
  pageAt(f,0).emit("command"); f.flush();
  assert.equal(native[0].style.getPropertyValue("display"), "flex");
  assert.equal(native[0].style.getPropertyValue("grid-row"), "3");
  assert.equal(native[0].style.getPropertyValue("grid-column"), "9");
  cleanup();
  assert.equal(f.doc.getElementById("vitrina-bookmarks-pages"), null);
  assert.equal(native[0].style.getPropertyValue("display"), "");
  f.api.setup(f.win); f.flush();
  assert.equal(f.api.getState(f.win).pageCount, 2);
});

test("twelve bookmark page labels use the requested compact IIX spelling", () => {
  const f = fixture(JSON.stringify({version:2,rowCount:2,pageCount:12,activePage:0}));
  const cleanup = f.api.setup(f.win); f.flush();
  const expected = ["I","II","III","IV","V","VI","VII","IIX","IX","X","XI","XII"];
  assert.deepEqual(expected.map((_, page) => pageAt(f,page).getAttribute("label")), expected);
  assert.equal(pageAt(f,7).getAttribute("aria-label"), "Bookmark page IIX");
  cleanup();
});

test("bookmark pages stop at twelve without rewriting or dropping native bookmarks", () => {
  const raw = JSON.stringify({version:2,rowCount:2,pageCount:99,activePage:98,
    pages:{[A]:0,[B]:63},rows:{[A]:1,[B]:0},columns:{[A]:8,[B]:4}});
  const f = fixture(raw), native = [...f.items.children];
  const cleanup = f.api.setup(f.win); f.flush();
  const state = f.api.getState(f.win);
  assert.equal(state.pageCount, 12, "saved page count is bounded like rows");
  assert.equal(state.activePage, 11);
  assert.deepEqual({...state.pages}, {[A]:0,[B]:11}, "overflow pages stay reachable on the last page");
  assert.deepEqual({...state.rows}, {[A]:1,[B]:0});
  assert.deepEqual({...state.columns}, {[A]:8,[B]:4});
  assert.deepEqual(f.items.children, native, "no native identity or order changes");
  assert.equal(native[1].style.getPropertyValue("display"), "flex");
  assert.equal(f.prefs.value, raw, "setup does not migrate persisted bytes eagerly");
  const plus = f.doc.getElementById("vitrina-bookmarks-add-page");
  assert.equal(plus.disabled, true);
  plus.emit("command"); f.flush();
  assert.equal(f.api.getState(f.win).pageCount, 12);
  assert.equal(f.prefs.writes, 0, "stale plus cannot create a thirteenth page");
  assert.equal(pageAt(f, 12), null);
  cleanup();
});

test("legacy overflow is backed up exactly before any explicit layout write", async () => {
  const key = PREF + ".beforePageLimit12";
  for (const action of ["select", "addRow", "removeRow", "drop"]) {
    const raw = JSON.stringify({version:2,rowCount:3,pageCount:64,activePage:63,
      pages:{[A]:12,[B]:63},rows:{[A]:0,[B]:0},columns:{[A]:4,[B]:4}},null,2) + "\n";
    const f = fixture(raw); nativeTransfer(f);
    const backups = new Map(), writes = [], read = f.prefs.getStringPref, save = f.prefs.setStringPref.bind(f.prefs);
    f.prefs.prefHasUserValue = name => backups.has(name);
    f.prefs.getStringPref = (name, fallback) => name === PREF ? read() : backups.get(name) ?? fallback;
    f.prefs.setStringPref = (name, value) => {
      writes.push(name);
      if (name === PREF) save(name,value); else backups.set(name,value);
    };
    const cleanup = f.api.setup(f.win); f.flush();
    assert.equal(f.prefs.value,raw);
    assert.equal(backups.size,0,"setup must not write a backup or migrate the preference");
    if (action === "select") pageAt(f,0).emit("command");
    if (action === "addRow") f.doc.getElementById("vitrina-bookmarks-add-row").emit("command");
    if (action === "removeRow") minusAt(f,1).emit("command");
    if (action === "drop") f.toolbar.emit("drop",{target:f.items,clientX:176,clientY:42,dataTransfer:transfer([{itemGuid:A}])});
    await settle(f);
    assert.equal(backups.get(key),raw,action+": preserve original page separation and exact colliding cells");
    assert.equal(writes[0],key,"recovery snapshot must precede the clamped state write");
    assert.equal(JSON.parse(f.prefs.value).pageCount,12);
    pageAt(f,1).emit("command"); f.flush();
    assert.equal(backups.get(key),raw,"later commands must not overwrite the recovery snapshot");
    cleanup();
    f.api.setup(f.win); f.flush();
    assert.equal(backups.get(key),raw,"recovery snapshot survives module reinitialization");
  }
});

test("a failed overflow recovery write leaves the original preference intact", () => {
  const raw = JSON.stringify({version:2,rowCount:2,pageCount:64,activePage:63,pages:{[A]:63}});
  const f = fixture(raw), save = f.prefs.setStringPref.bind(f.prefs);
  f.prefs.prefHasUserValue = () => false;
  f.prefs.setStringPref = (name,value) => {
    if (name === PREF + ".beforePageLimit12") throw Error("recovery preference locked");
    save(name,value);
  };
  const cleanup = f.api.setup(f.win); f.flush();
  assert.throws(() => pageAt(f,0).emit("command"), /recovery preference locked/);
  assert.equal(f.prefs.value,raw);
  assert.equal(f.prefs.writes,0);
  cleanup();
});

test("long bookmark measurement reads text width without mutating observed label styles", () => {
  const f = fixture();
  const text = new Element("label");
  text.scrollWidth = 480;
  let writes = 0, removals = 0;
  const setProperty = text.style.setProperty, removeProperty = text.style.removeProperty;
  text.style.setProperty = (...args) => { writes++; return setProperty(...args); };
  text.style.removeProperty = (...args) => { removals++; return removeProperty(...args); };
  f.items.children[0].querySelector = selector => selector === ".toolbarbutton-text" ? text : null;
  const cleanup = f.api.setup(f.win); f.flush();
  assert.equal(f.items.children[0].style.getPropertyValue("--vitrina-bookmark-label-reserve"), "480px",
    "scroll extent must count the full title even when the themed hover label is capped");
  assert.equal(writes, 0, "measurement must not create style mutations under the observed Places tree");
  assert.equal(removals, 0, "measurement must not restore styles after writing them");
  cleanup();
});

test("a separate horizontal range mirrors native scroll extent without moving Places children", () => {
  const f = fixture();
  f.items.clientWidth = 320; f.items.scrollWidth = 960; f.items.scrollLeft = 0;
  const native = [...f.items.children];
  const cleanup = f.api.setup(f.win); f.flush();
  const range = f.doc.getElementById("vitrina-bookmarks-scroll");
  assert.ok(range, "overflow has a separate inspectable range control");
  assert.equal(range.localName, "input");
  assert.equal(range.type, "range");
  assert.equal(range.parentNode, f.places);
  assert.deepEqual(f.items.children, native, "indexed Places children are never reparented");
  assert.equal(range.getAttribute("aria-label"), "Scroll bookmarks horizontally");
  assert.equal(range.getAttribute("aria-controls"), "PlacesToolbarItems");
  assert.equal(range.hidden, false);
  assert.equal(Number(range.max), 640);
  range.value = "270"; range.emit("input");
  assert.equal(f.items.scrollLeft, 270, "range input scrolls the existing host");
  f.items.scrollLeft = 150; f.items.emit("scroll");
  assert.equal(Number(range.value), 150, "native scrolling updates the range");
  f.items.clientWidth = 960;
  f.mutations[0].cb([]);
  assert.equal(range.hidden, true, "range disappears when the current page fits");
  cleanup();
  assert.equal(f.doc.getElementById("vitrina-bookmarks-scroll"), null);
  assert.equal(f.items.listeners.get("scroll").size, 0);
  assert.equal(range.listeners.get("input").size, 0);
});

test("rows are shared across pages and an occupied remote row has a disabled explained minus", () => {
  const f=fixture(JSON.stringify({version:2,rowCount:4,pageCount:2,activePage:1,pages:{[B]:1},rows:{[A]:2,[B]:3},columns:{[A]:7,[B]:4}}));
  const cleanup=f.api.setup(f.win); f.flush();
  assert.equal(minusAt(f,2).hidden,false,"row empty only on this page still explains why it cannot be removed");
  assert.equal(minusAt(f,2).disabled,true);
  assert.match(minusAt(f,2).getAttribute("tooltiptext"),/another bookmark page/i);
  const writes=f.prefs.writes;
  minusAt(f,2).emit("command"); f.flush();
  assert.equal(f.prefs.writes,writes,"disabled commands recheck global occupancy");
  minusAt(f,1).emit("command"); f.flush();
  const state=f.api.getState(f.win);
  assert.equal(state.rowCount,3);
  assert.deepEqual({...state.rows},{[A]:1,[B]:2},"removal compacts rows on every page");
  assert.deepEqual({...state.columns},{[A]:7,[B]:4});
  assert.deepEqual({...state.pages},{[B]:1});
  assert.equal(minusAt(f,2).hidden,true,"occupied active rows have no minus");
  f.view._resultNode=null;
  minusAt(f,0).emit("command");
  assert.equal(f.api.getState(f.win).rowCount,3,"unknown full result fails closed");
  cleanup();
});

test("page removal lives only in the selector context menu and cleans up", () => {
  const f=fixture(JSON.stringify({version:2,rowCount:2,pageCount:3,activePage:1,pages:{[B]:2}}));
  const cleanup=f.api.setup(f.win);f.flush();
  const minus=f.doc.getElementById("vitrina-bookmarks-remove-page");
  assert.equal(minus.localName,"menuitem","no page minus may occupy the bookmark toolbar");
  const menu=minus.parentNode;
  assert.equal(menu.localName,"menupopup");
  assert.equal(f.toolbar.contains(menu),false,"popup must not reserve space inside bookmarks");
  assert.equal(pageAt(f,1).getAttribute("context"),menu.id);
  cleanup();
  assert.equal(f.doc.getElementById(menu.id),null);
  assert.equal(minus.listeners.get("command").size,0);
});

test("selector context menu removes its targeted empty page without activating it", () => {
  const f=fixture(JSON.stringify({version:2,rowCount:2,pageCount:4,activePage:3,pages:{[A]:0,[B]:3},rows:{[B]:1},columns:{[B]:7}}));
  const cleanup=f.api.setup(f.win);f.flush();
  const menu=f.doc.getElementById("vitrina-bookmarks-page-menu");
  const minus=f.doc.getElementById("vitrina-bookmarks-remove-page");
  menu.triggerNode=pageAt(f,1);
  menu.emit("popupshowing");
  assert.equal(minus.hidden,false);
  assert.equal(minus.disabled,false);
  assert.equal(f.api.getState(f.win).activePage,3,"right click does not select another page");
  minus.emit("command");f.flush();
  const state=f.api.getState(f.win);
  assert.equal(state.pageCount,3);
  assert.equal(state.activePage,2,"keep the same logical current page after compaction");
  assert.equal(state.pages[B],2);
  assert.equal(state.rows[B],1);
  assert.equal(state.columns[B],7);
  menu.emit("popuphidden");
  menu.triggerNode=pageAt(f,0);
  menu.emit("popupshowing");
  assert.equal(minus.disabled,true,"occupied page has no destructive action");
  const writes=f.prefs.writes;
  minus.emit("command");f.flush();
  assert.equal(f.prefs.writes,writes,"occupancy is checked again at command time");
  menu.triggerNode=f.items.children[0];
  assert.equal(menu.emit("popupshowing").defaultPrevented,true,"foreign targets cannot open this popup");
  cleanup();
  assert.equal(menu.listeners.get("popupshowing").size,0);
  assert.equal(menu.listeners.get("popuphidden").size,0);
});

test("page-menu target expires on preference changes and cannot fall back to another page", () => {
  const f=fixture(JSON.stringify({version:2,rowCount:2,pageCount:4,activePage:3,pages:{[A]:0,[B]:0}}));
  const cleanup=f.api.setup(f.win);f.flush();
  const menu=f.doc.getElementById("vitrina-bookmarks-page-menu");
  const minus=f.doc.getElementById("vitrina-bookmarks-remove-page");
  let closed=0;
  menu.hidePopup=()=>{closed++;menu.emit("popuphidden");};
  menu.triggerNode=pageAt(f,1);menu.emit("popupshowing");
  f.prefs.setStringPref(PREF,JSON.stringify({version:2,rowCount:2,pageCount:3,activePage:2,pages:{[A]:0,[B]:0}}));
  f.flush();
  assert.ok(closed>0,"another window's layout change dismisses the now-stale menu");
  const writes=f.prefs.writes;
  minus.emit("command");f.flush();
  assert.equal(f.prefs.writes,writes,"an expired command may not remove the active or renumbered page");
  cleanup();
});

test("only empty pages can be removed and later page membership compacts without sorting", () => {
  const f=fixture(JSON.stringify({version:2,rowCount:2,pageCount:3,activePage:1,pages:{[B]:2},rows:{[A]:1,[B]:1},columns:{[A]:8,[B]:5}}));
  const cleanup=f.api.setup(f.win); f.flush();
  const minus=f.doc.getElementById("vitrina-bookmarks-remove-page");
  assert.ok(minus);
  assert.equal(minus.hidden,false);
  const native=[...f.items.children];
  openPageMenu(f).emit("command");f.flush();
  const state=f.api.getState(f.win);
  assert.equal(state.pageCount,2);
  assert.equal(state.activePage,1);
  assert.equal(state.pages[B],1);
  assert.equal(minus.hidden,true,"new current page is occupied");
  assert.deepEqual(f.items.children,native);
  assert.deepEqual({...state.rows},{[A]:1,[B]:1});
  assert.deepEqual({...state.columns},{[A]:8,[B]:5});
  const writes=f.prefs.writes;minus.emit("command");
  assert.equal(f.prefs.writes,writes);
  cleanup();
  assert.equal(minus.listeners.get("command").size,0);
});

test("each empty row has a separate reserved minus and commands remove only that row", () => {
  const f = fixture(JSON.stringify({version:1,rowCount:5,rows:{[A]:0,[B]:3}}));
  const cleanup = f.api.setup(f.win); f.flush();
  for (let row=0; row<5; row++) {
    const minus=minusAt(f,row);
    assert.ok(minus, `row ${row} has a reserved control`);
    assert.equal(minus.hidden, [0,3].includes(row));
    assert.equal(minus.style.getPropertyValue("grid-row"), String(row+1));
    assert.equal(f.items.contains(minus),false);
  }
  minusAt(f,1).emit("command"); f.flush();
  assert.equal(f.api.getState(f.win).rowCount,4);
  assert.equal(f.api.getState(f.win).rows[B],2,"later occupied row compacts once");
  const writes=f.prefs.writes;
  minusAt(f,2).emit("command"); f.flush();
  assert.equal(f.prefs.writes,writes,"an occupied row cannot be removed");
  cleanup();
  assert.equal(f.doc.getElementById("vitrina-bookmarks-row-controls"),null);
});

test("minus removes an empty row down to one, persists it and cleans up", () => {
  const f = fixture();
  const cleanup = f.api.setup(f.win); f.flush();
  const minus = minusAt(f, 1);
  assert.ok(minus, "toolbar has remove-empty-row control");
  assert.equal(f.items.contains(minus), false);
  assert.equal(minus.hidden, false, "default second row is empty");
  minus.emit("command"); f.flush();
  assert.equal(f.api.getState(f.win).rowCount, 1);
  assert.equal(JSON.parse(f.prefs.value).rowCount, 1);
  assert.equal(minus.hidden, true, "keep at least one row");
  const writes = f.prefs.writes;
  minus.emit("command"); f.flush();
  assert.equal(f.prefs.writes, writes, "a stale command cannot remove the final row");
  cleanup();
  assert.equal(minusAt(f, 1), null);
  assert.equal(minus.listeners.get("command").size, 0);
  f.api.setup(f.win); f.flush();
  assert.equal(f.api.getState(f.win).rowCount, 1, "one-row state survives setup");
});

test("minus compacts an interior empty row using the full Places result and preserves occupied rows", () => {
  const f = fixture(JSON.stringify({ version: 1, rowCount: 3, rows: { [B]: 2, [C]: 1 } }));
  f.items.children[1].remove(); // Occupied row two has not been materialized yet.
  const cleanup = f.api.setup(f.win); f.flush();
  const minus = minusAt(f, 1);
  assert.equal(minus.hidden, false, "a stale GUID does not occupy a row");
  minus.emit("command"); f.flush();
  const state = f.api.getState(f.win);
  assert.equal(state.rowCount, 2);
  assert.equal(state.rows[B], 1, "occupied higher row shifts up without losing its identity");
  assert.equal(state.rows[C], undefined);
  assert.equal(minus.hidden, true, "both remaining rows are occupied even before lazy construction");
  const writes = f.prefs.writes;
  minus.emit("command");
  assert.equal(f.prefs.writes, writes, "hidden command cannot remove an occupied row");
  cleanup();
});

test("minus refuses to remove rows while the native result is unavailable", () => {
  const f = fixture(); f.view._resultNode = null;
  f.api.setup(f.win);
  const minus = minusAt(f, 1);
  assert.equal(minus.hidden, true);
  minus.emit("command");
  assert.equal(f.prefs.writes, 0);
});

test("malformed preference data is bounded and only bookmark GUID row keys survive", () => {
  for (const raw of ["null", "[]", "{", JSON.stringify({ version: 9, rowCount: 3 })]) {
    const f = fixture(raw); f.api.setup(f.win); f.flush();
    assert.equal(f.api.getState(f.win).rowCount, 2);
  }
  const low = fixture(JSON.stringify({ version: 1, rowCount: -999, rows: null }));
  low.api.setup(low.win);
  assert.equal(low.api.getState(low.win).rowCount, 1);
  const f = fixture(JSON.stringify({ version: 1, rowCount: 99999,
    rows: { [A]: 99999, [B]: -1, [C]: 3, invalid: 2, "__proto__": 1 } }));
  f.api.setup(f.win); f.flush();
  const state = f.api.getState(f.win);
  assert.equal(state.rowCount, 12);
  assert.equal(state.rows[A], 11);
  assert.equal(state.rows[B], 0);
  assert.equal(state.rows[C], 3);
  assert.equal(Object.hasOwn(state.rows, "invalid"), false);
  f.doc.getElementById("vitrina-bookmarks-add-row").emit("command");
  assert.equal(f.api.getState(f.win).rowCount, 12);
  state.rows[A] = 2;
  assert.equal(f.api.getState(f.win).rows[A], 11, "snapshot cannot mutate live mapping");
});

test("suppresses native toolbar bookmark URL tooltip without affecting menus and restores it on cleanup", () => {
  const f = fixture();
  const tooltip = new Element("tooltip", "bhTooltip");
  tooltip.triggerNode = f.items.children[0];
  const cleanup = f.api.setup(f.win);
  assert.equal(f.doc.emit("popupshowing", { target: tooltip }).defaultPrevented, true);
  const popup = f.items.children[0].appendChild(new Element("menupopup"));
  tooltip.triggerNode = popup.appendChild(new Element("menuitem"));
  assert.equal(f.doc.emit("popupshowing", { target: tooltip }).defaultPrevented, undefined, "folder menu tooltip remains native");
  tooltip.triggerNode = f.doc.getElementById("vitrina-bookmarks-add-row");
  assert.equal(f.doc.emit("popupshowing", { target: tooltip }).defaultPrevented, undefined);
  cleanup();
  tooltip.triggerNode = f.items.children[0];
  assert.equal(f.doc.emit("popupshowing", { target: tooltip }).defaultPrevented, undefined);
  assert.equal(f.doc.listeners.get("popupshowing").size, 0);
});

test("rebuilds and native overflow visibility do not lose GUID rows or icons", () => {
  const f = fixture(JSON.stringify({ version: 1, rowCount: 2, rows: { [B]: 1 } }));
  f.items.children[0].style.setProperty("grid-row", "7", "important");
  const cleanup = f.api.setup(f.win); f.flush();
  assert.equal(f.api.setup(f.win), cleanup, "setup is idempotent");
  f.items.children[1].remove();
  const rebuilt = f.view._insertNewItem(f.nodes[1], f.items);
  rebuilt.style.setProperty("visibility", "hidden"); rebuilt.removeAttribute("image");
  f.mutations.forEach(o => o.cb([])); f.flush();
  assert.equal(rebuilt.style.getPropertyValue("grid-row"), "2");
  assert.equal(rebuilt.getAttribute("image"), "icon");
  assert.equal(rebuilt.style.getPropertyValue("visibility"), "visible");
  f.prefs.setStringPref(PREF, JSON.stringify({ version: 1, rowCount: 4, rows: { [B]: 3 } })); f.flush();
  assert.equal(rebuilt.style.getPropertyValue("grid-row"), "4", "profile prefs synchronize windows");
  cleanup(); cleanup(); f.flush();
  assert.equal(f.items.children[0].style.getPropertyValue("grid-row"), "7", "restores preexisting inline values");
  assert.equal(f.observers.length, 0);
  assert.ok(f.mutations.every(o => o.disconnected));
  assert.equal(f.api.getState(f.win), null);
});

test("native rebuild and overflow mutations are positioned before yielding to the next paint", () => {
  const f = fixture(JSON.stringify({version:1,rowCount:2,rows:{[B]:1},columns:{[A]:5,[B]:3}}));
  const cleanup=f.api.setup(f.win); f.flush();
  f.items.children[1].remove();
  const rebuilt = f.view._insertNewItem(f.nodes[1], f.items);
  rebuilt.style.setProperty("visibility", "hidden");
  rebuilt.removeAttribute("image");
  f.mutations.forEach(o => o.cb([{type:"childList",target:f.items,addedNodes:[rebuilt]}]));
  assert.equal(rebuilt.style.getPropertyValue("grid-row"), "2", "a mutation checkpoint cannot expose an auto-placed native button");
  assert.equal(rebuilt.style.getPropertyValue("grid-column"), "4");
  assert.equal(rebuilt.getAttribute("image"), "icon", "native overflow cannot strip the painted icon for a frame");
  assert.equal(rebuilt.style.getPropertyValue("visibility"), "visible");
  f.flush();
  cleanup();
  const restored=[...rebuilt.properties];
  f.mutations.forEach(o=>o.cb([{type:"attributes",target:rebuilt,attributeName:"style"}]));
  assert.deepEqual([...rebuilt.properties],restored,"disposed observer callbacks cannot reapply layout");
  assert.ok(f.mutations.every(o=>o.disconnected));
});

function folderButton(f) {
  const folder=f.items.children[0];
  folder._placesNode.folder=true; folder.setAttribute("type","menu"); folder.open=false;
  folder.menupopup=folder.appendChild(new Element("menupopup"));
  folder.menupopup.hidePopup=()=>{folder.open=false;};
  return folder;
}

test("plain folder presses defer native opening until a completed click and cleanup restores defaults", () => {
  const f=fixture(), folder=folderButton(f), cleanup=f.api.setup(f.win);
  const press={target:folder,originalTarget:folder,button:0};
  assert.equal(f.toolbar.emit("mousedown",press).defaultPrevented,undefined,"native drag tracking must see an uncancelled press");
  assert.equal(f.doc.emit("popupshowing",{target:folder.menupopup,originalTarget:folder.menupopup}).defaultPrevented,true,"defer only the popup, never the native press");
  assert.equal(folder.open,false,"press must not hand pointer capture to the popup");
  f.doc.emit("click",press);
  assert.equal(folder.open,true,"completed click opens the same native folder");
  f.toolbar.emit("mousedown",press); f.doc.emit("click",press);
  assert.equal(folder.open,false,"next completed click closes it");
  cleanup();
  assert.equal(f.toolbar.emit("mousedown",press).defaultPrevented,undefined);
  f.doc.emit("click",press); assert.equal(folder.open,false);
});

test("deferred folder popup cannot reach native Places bookkeeping", () => {
  const f=fixture(),folder=folderButton(f),cleanup=f.api.setup(f.win);
  f.toolbar.emit("mousedown",{target:folder,originalTarget:folder,button:0});
  const event=f.doc.emit("popupshowing",{target:folder.menupopup,originalTarget:undefined});
  assert.equal(event.defaultPrevented,true,"defer the source popup when originalTarget is unavailable");
  assert.equal(event.stopped,true,"capture must stop the cancelled popup before native Places records an opened menu");
  const nullOriginalTarget=f.doc.emit("popupshowing",{target:folder.menupopup,originalTarget:null});
  assert.equal(nullOriginalTarget.defaultPrevented,true,"a null originalTarget still falls back to the source popup");
  assert.equal(nullOriginalTarget.stopped,true);
  cleanup();
});

test("deferred folder popup identity uses originalTarget without blocking other native popups", () => {
  const f=fixture(),folder=folderButton(f),cleanup=f.api.setup(f.win);
  const press={target:folder,originalTarget:folder,button:0};
  f.toolbar.emit("mousedown",press);
  const event=f.doc.emit("popupshowing",{target:folder,originalTarget:folder.menupopup});
  assert.equal(event.defaultPrevented,true,"retargeting cannot hide the exact source popup");
  assert.equal(event.stopped,true);
  const nested=folder.menupopup.appendChild(new Element("menupopup"));
  const destination=f.items.children[1].appendChild(new Element("menupopup"));
  for (const popup of [nested,destination]) {
    const other=f.doc.emit("popupshowing",{target:folder.menupopup,originalTarget:popup});
    assert.equal(other.defaultPrevented,undefined,"a retargeted nested or destination popup remains native");
    assert.equal(other.stopped,undefined);
  }
  f.doc.emit("keydown",{key:"ArrowDown"});
  const keyboard=f.doc.emit("popupshowing",{target:folder,originalTarget:folder.menupopup});
  assert.equal(keyboard.defaultPrevented,undefined);
  assert.equal(keyboard.stopped,undefined,"keyboard opening still reaches Places");
  f.toolbar.emit("mousedown",press);
  f.toolbar.emit("dragstart",press);
  f.flush(); // The mousedown's queued popup has expired before a later hover.
  const drag=f.doc.emit("popupshowing",{target:folder,originalTarget:folder.menupopup});
  assert.equal(drag.defaultPrevented,undefined);
  assert.equal(drag.stopped,undefined,"drag destinations still reach Places after the press is cleared");
  cleanup();
});

test("folder drags use the native controller without menu-direction interception or a trailing click", () => {
  const f=fixture(),folder=folderButton(f); let transferred=null;
  f.items.focus=()=>{};
  f.view._controller={setDataTransfer:e=>{transferred=e;}};
  const cleanup=f.api.setup(f.win),press={target:folder,originalTarget:folder,button:0};
  f.toolbar.emit("mousedown",press);
  const drag=f.toolbar.emit("dragstart",{...press,clientX:16,clientY:42,dataTransfer:{}});
  assert.equal(transferred,drag,"native Places serialization still supplies all drag flavors");
  assert.equal(drag.defaultPrevented,undefined,"folder motion must not become a cancelled drag");
  assert.equal(drag.stopped,true,"skip the native directional open-instead-of-drag branch");
  assert.equal(f.view._draggedElt,folder._placesNode);
  f.doc.emit("click",press); assert.equal(folder.open,false,"drag cannot activate a delayed click");
  cleanup();
  assert.equal(f.toolbar.listeners.get("dragstart").size,0);
});

test("aborted folder presses cannot suppress later keyboard opening or reopen after release outside", () => {
  const f=fixture(),folder=folderButton(f),cleanup=f.api.setup(f.win);
  const press={target:folder,originalTarget:folder,button:0};
  f.toolbar.emit("mousedown",press); f.doc.emit("keydown",{key:"ArrowDown"});
  assert.equal(f.doc.emit("popupshowing",{target:folder.menupopup}).defaultPrevented,undefined,"keyboard keeps native popup behavior");
  f.toolbar.emit("mousedown",press); f.doc.emit("mouseup",{target:f.items,button:0});
  f.doc.emit("click",press); assert.equal(folder.open,false,"release elsewhere cancels delayed opening");
  f.toolbar.emit("mousedown",press); f.win.emit("blur");
  f.flush(); // Later openings, after the queued native press has expired.
  assert.equal(f.doc.emit("popupshowing",{target:folder.menupopup}).defaultPrevented,undefined);
  cleanup();
  assert.equal(f.doc.listeners.get("keydown").size,0);
  assert.equal(f.doc.listeners.get("mouseup").size,0);
  assert.equal(f.win.listeners.get("blur").size,0);
});

test("cancelled folder gestures reject the queued native mousedown popup before the next task", () => {
  for (const cancel of [f=>f.doc.emit("mouseup",{target:f.items,button:0}),f=>f.toolbar.emit("dragstart",{target:f.items.children[0]})]) {
    const f=fixture(),folder=folderButton(f),cleanup=f.api.setup(f.win);
    f.toolbar.emit("mousedown",{target:folder,button:0});
    cancel(f);
    const delayed=f.doc.emit("popupshowing",{target:folder.menupopup,originalTarget:folder.menupopup});
    assert.equal(delayed.defaultPrevented,true,"native AsyncOpenMenu queued by the press cannot reopen after cancellation");
    assert.equal(delayed.stopped,true,"cancelled async opening cannot leak native menu state");
    f.flush();
    assert.equal(f.doc.emit("popupshowing",{target:folder.menupopup,originalTarget:folder.menupopup}).defaultPrevented,undefined,"later drag-hover and programmatic openings remain native");
    cleanup();
  }
});

test("folder drag bypasses native bubbling without suppressing peer capture listeners", () => {
  const f=fixture(),folder=folderButton(f),cleanup=f.api.setup(f.win);
  f.items.focus=()=>{}; f.view._controller={setDataTransfer(){}};
  let peerCalled=false;
  const peer=()=>{peerCalled=true;};
  f.toolbar.addEventListener("dragstart",peer,true);
  const event=f.toolbar.emit("dragstart",{target:folder,originalTarget:folder,dataTransfer:{}});
  assert.equal(event.stopped,true,"the native bubble handler must not apply its direction heuristic");
  assert.equal(peerCalled,true,"unrelated capture listeners on the same toolbar still observe the drag");
  f.toolbar.removeEventListener("dragstart",peer,true); cleanup();
});

test("pointer cancellation and drag end discard the delayed folder click and detach on cleanup", () => {
  for (const type of ["pointercancel","lostpointercapture","dragend"]) {
    const f=fixture(),folder=folderButton(f),cleanup=f.api.setup(f.win);
    const press={target:folder,originalTarget:folder,button:0};
    f.toolbar.emit("mousedown",press);
    f.doc.emit(type,press);
    f.doc.emit("click",press);
    assert.equal(folder.open,false,`${type} cancels replay of the pressed folder`);
    f.flush();
    const popup=f.doc.emit("popupshowing",{target:folder.menupopup,originalTarget:folder.menupopup});
    assert.equal(popup.defaultPrevented,undefined,"cancelled gesture cannot suppress later openings");
    cleanup();
    assert.equal(f.doc.listeners.get(type)?.size,0,"cancellation listener is removed");
    assert.equal(f.timers.size,0,"queued popup expiry is cancelled on teardown");
  }
});

function transfer(nodes, dropEffect = "move", flavor = "text/x-moz-place") {
  const payload = nodes.map(node => flavor.startsWith("text/x-moz-place") ? { instanceId: "current-session", ...node } : node);
  return { dropEffect, mozItemCount: 1, mozTypesAt: () => [flavor], mozGetDataAt: () => JSON.stringify(payload) };
}
function nativeTransfer(f) {
  f.win.PlacesControllerDragHelper.getMostRelevantFlavor = types => types[0];
  f.win.PlacesUtils.unwrapNodes = data => ({ validNodes: JSON.parse(data) });
  f.win.PlacesUtils.TYPE_X_MOZ_URL = "text/x-moz-url";
  f.win.PlacesUtils.TYPE_PLAINTEXT = "text/unicode";
}
const settle = async f => { for (let i=0;i<5;i++) await Promise.resolve(); f.flush(); };

test("pending native transfers block structural deletion across windows until captured mapping completes", async () => {
  const f=fixture(JSON.stringify({version:2,rowCount:3,pageCount:3,activePage:2,rows:{[A]:2,[B]:2},columns:{[A]:8,[B]:4}}));nativeTransfer(f);
  const other=fixture("",[A,B],f);nativeTransfer(other);
  const cleanup=f.api.setup(f.win),cleanupOther=f.api.setup(other.win);f.flush();other.flush();
  const finishes=[];
  f.win.PlacesUIUtils.handleTransferItems=()=>new Promise(resolve=>finishes.push(resolve));
  f.win.PlacesControllerDragHelper.onDrop=(_ip,_dt,view)=>new Promise(resolve=>finishes.push(()=>{view.selectItems([C]);resolve();}));
  const drop=uri=>f.toolbar.emit("drop",{clientX:50,clientY:42,dataTransfer:transfer([{uri}],"copy","text/x-moz-url")});
  drop("https://example.test/");drop("javascript:alert(1)");
  pageAt(other,1).emit("command");other.flush();f.flush();
  other.doc.getElementById("vitrina-bookmarks-add-page").emit("command");
  other.doc.getElementById("vitrina-bookmarks-add-row").emit("command");other.flush();
  assert.equal(other.api.getState(other.win).pageCount,4,"adding pages remains available during transfers");
  assert.equal(other.api.getState(other.win).rowCount,4,"adding rows remains available during transfers");
  const blocked=()=>{const writes=f.prefs.writes;openPageMenu(other).emit("command");minusAt(other,0).emit("command");assert.equal(f.prefs.writes,writes,"unresolved transfers must not allow index renumbering");};
  blocked();
  finishes[0]([C]);await settle(f);blocked();
  finishes[1]();await settle(f);await settle(other);
  const state=f.api.getState(f.win);
  assert.equal(state.pages[C],2,"completion uses original captured page");assert.equal(state.rows[C],1);
  assert.equal(state.columns[A],8);assert.equal(state.columns[B],4);
  openPageMenu(other).emit("command");minusAt(other,0).emit("command");other.flush();
  assert.equal(other.api.getState(other.win).pageCount,3);assert.equal(other.api.getState(other.win).rowCount,3);
  cleanup();cleanupOther();
});

test("transfer rejection, synchronous failure and teardown release the shared deletion guard", async () => {
  const raw=JSON.stringify({version:2,rowCount:3,pageCount:3,activePage:2,rows:{[A]:2,[B]:2}});
  const f=fixture(raw),other=fixture("",[A,B],f);nativeTransfer(f);nativeTransfer(other);
  const cleanup=f.api.setup(f.win),cleanupOther=other.api.setup(other.win);f.flush();other.flush();
  const removeEmptyPage=()=>{openPageMenu(other).emit("command");return JSON.parse(f.prefs.value).pageCount;};
  f.win.PlacesUIUtils.handleTransferItems=()=>Promise.reject(Error("expected rejection"));
  f.toolbar.emit("drop",{clientX:50,clientY:42,dataTransfer:transfer([{uri:"https://example.test/"}],"copy","text/x-moz-url")});
  await settle(f);assert.equal(removeEmptyPage(),2,"rejected promise releases the guard");
  f.prefs.setStringPref(PREF,raw);f.flush();other.flush();
  f.win.PlacesControllerDragHelper.onDrop=()=>{throw Error("expected sync failure");};
  f.toolbar.emit("drop",{clientX:50,clientY:42,dataTransfer:transfer([{uri:"javascript:alert(1)"}],"copy","text/x-moz-url")});
  assert.equal(removeEmptyPage(),2,"synchronous native failure releases the guard");
  f.prefs.setStringPref(PREF,raw);f.flush();other.flush();
  let finish;f.win.PlacesUIUtils.handleTransferItems=()=>new Promise(resolve=>finish=resolve);
  f.api.setup(f.win);
  f.toolbar.emit("drop",{clientX:50,clientY:42,dataTransfer:transfer([{uri:"https://example.test/"}],"copy","text/x-moz-url")});
  cleanup();
  const writes=f.prefs.writes;assert.equal(removeEmptyPage(),3,"teardown cannot release an unresolved transaction early");assert.equal(f.prefs.writes,writes);
  finish([]);await settle(f);assert.equal(removeEmptyPage(),2,"completion after teardown releases the guard");
  cleanupOther();
});

test("native transfer guard remains held through completion mapping", async () => {
  const raw=JSON.stringify({version:2,rowCount:2,pageCount:3,activePage:1,pages:{[A]:2,[B]:2}});
  const f=fixture(raw);nativeTransfer(f);
  f.win.PlacesUIUtils.handleTransferItems=async()=>[C];
  const cleanup=f.api.setup(f.win);f.flush();
  const write=f.prefs.setStringPref.bind(f.prefs);let removedDuringMapping=false;
  f.prefs.setStringPref=function(key,value) {
    if (key===PREF && JSON.parse(value).pages?.[C]===1) {
      const before=this.writes;
      openPageMenu(f).emit("command");
      removedDuringMapping=this.writes!==before;
    }
    return write(key,value);
  };
  f.toolbar.emit("drop",{clientX:50,clientY:42,dataTransfer:transfer([{uri:"https://example.test/"}],"copy","text/x-moz-url")});
  await settle(f);
  assert.equal(removedDuringMapping,false,"structural removal stays blocked until mapping persistence completes");
  assert.equal(f.api.getState(f.win).pages[C],1);
  assert.equal(f.api.getState(f.win).pageCount,3);
  cleanup();
});

test("drag-hover switches bookmark pages only for valid transfers and cancels on leave or cleanup", () => {
  const f=fixture(JSON.stringify({version:2,rowCount:2,pageCount:2,activePage:0}));nativeTransfer(f);
  const cleanup=f.api.setup(f.win);f.flush();
  const dt=transfer([{itemGuid:A}]);
  const over=()=>f.toolbar.emit("dragover",{target:pageAt(f,1),dataTransfer:dt,clientX:-5});
  f.win.PlacesControllerDragHelper.canDrop=()=>false;over();f.flush();
  assert.equal(f.api.getState(f.win).activePage,0,"invalid drag cannot select a page");
  f.win.PlacesControllerDragHelper.canDrop=()=>true;
  assert.equal(over().defaultPrevented,true);const first=[...f.timers.keys()];
  over();assert.deepEqual([...f.timers.keys()],first,"repeated dragover must not postpone switching indefinitely");
  assert.equal(f.api.getState(f.win).activePage,0,"hover switching is delayed");
  f.toolbar.emit("dragleave",{target:pageAt(f,1),relatedTarget:null});f.flush();
  assert.equal(f.api.getState(f.win).activePage,0);
  over();f.flush();assert.equal(f.api.getState(f.win).activePage,1);
  pageAt(f,0).emit("command");f.flush();over();cleanup();
  assert.equal(f.timers.size,0,"pending page switch is cancelled at teardown");
});

test("page-hover timer is cancelled by document dragend, outside drop and window blur", () => {
  for (const cancel of [f=>f.doc.emit("dragend"),f=>f.doc.emit("drop"),f=>f.win.emit("blur")]) {
    const f=fixture(JSON.stringify({version:2,rowCount:2,pageCount:2,activePage:0}));nativeTransfer(f);
    const cleanup=f.api.setup(f.win);f.flush();
    f.toolbar.emit("dragover",{target:pageAt(f,1),dataTransfer:transfer([{itemGuid:A}]),clientX:-5});
    assert.ok(f.timers.size,"valid page hover schedules a switch");
    cancel(f);f.flush();
    assert.equal(f.timers.size,0,"interaction exit cancels pending page switching");
    assert.equal(f.api.getState(f.win).activePage,0);
    cleanup();
    assert.equal(f.doc.listeners.get("dragend")?.size||0,0);
    assert.equal(f.doc.listeners.get("drop")?.size||0,0);
  }
});

test("vertical wheel on the bookmark bar selects adjacent pages without wrapping", () => {
  const f = fixture(JSON.stringify({version:2,rowCount:2,pageCount:3,activePage:1}));
  const cleanup = f.api.setup(f.win); f.flush();
  const wheel = (deltaY, deltaX = 0) => f.toolbar.emit("wheel", {
    target: f.items, deltaY, deltaX,
  });
  assert.equal(wheel(100).defaultPrevented, true);
  assert.equal(f.api.getState(f.win).activePage, 2);
  const endWrites = f.prefs.writes;
  wheel(100);
  assert.equal(f.prefs.writes, endWrites, "last-page wheel never persists a no-op");
  assert.equal(f.api.getState(f.win).activePage, 2, "downward wheel stops at the last page");
  wheel(-100);
  assert.equal(f.api.getState(f.win).activePage, 1);
  wheel(-100);
  assert.equal(f.api.getState(f.win).activePage, 0);
  const firstWrites = f.prefs.writes;
  wheel(-100);
  assert.equal(f.prefs.writes, firstWrites, "first-page wheel never persists a no-op");
  assert.equal(f.api.getState(f.win).activePage, 0, "upward wheel stops at the first page");
  for (const [dy, dx] of [[0, 100], [40, 100], [100, 100]]) {
    const horizontal = wheel(dy, dx);
    assert.equal(horizontal.defaultPrevented, undefined, "predominantly horizontal overflow stays native");
    assert.equal(f.api.getState(f.win).activePage, 0);
  }
  assert.equal(f.prefs.writes, firstWrites);
  cleanup();
  assert.equal(f.toolbar.listeners.get("wheel").size, 0, "wheel handler is detached on cleanup");
  assert.equal(wheel(100).defaultPrevented, undefined);
  assert.equal(f.prefs.writes, firstWrites);
});

test("wheel selects the drop page without ending the held bookmark or folder drag", async () => {
  for (const folder of [false, true]) {
    const f = fixture(JSON.stringify({version:2,rowCount:2,pageCount:3,activePage:0,
      rows:{[A]:0,[B]:1},columns:{[A]:0,[B]:4}}));
    nativeTransfer(f);
    const source = f.items.children[0], native = [...f.items.children];
    if (folder) source._placesNode.folder = true;
    const dt = transfer([{itemGuid:A}]);
    const session = {sourceNode:source,dataTransfer:dt};
    let ended = 0;
    session.endDragSession = () => ended++;
    f.win.windowUtils = {dragSession:session};
    f.view._draggedElt = source;
    const cleanup = f.api.setup(f.win); f.flush();
    for (const [deltaY,page] of [[120,1],[-120,0],[120,1]]) {
      f.toolbar.emit("dragover",{target:f.items,clientX:176,clientY:14,dataTransfer:dt});
      const event = f.toolbar.emit("wheel",{target:f.items,deltaY,deltaX:0,buttons:1});
      f.flush();
      assert.equal(event.defaultPrevented,true);
      assert.equal(f.api.getState(f.win).activePage,page);
      assert.equal(f.win.windowUtils.dragSession,session);
      assert.equal(f.view._draggedElt,source);
      assert.equal(dt.dropEffect,"move");
      assert.equal(ended,0);
    }
    f.toolbar.emit("drop",{target:f.items,clientX:176,clientY:14,dataTransfer:dt});
    await settle(f);
    const state = f.api.getState(f.win);
    assert.equal(state.pages[A],1);
    assert.equal(state.columns[A],5);
    assert.equal(state.rows[A],0);
    assert.equal(state.columns[B],4);
    assert.equal(state.rows[B],1);
    assert.deepEqual(f.items.children,native);
    cleanup();
  }
});

test("one bookmark page leaves vertical wheel handling native without writing preferences", () => {
  const f = fixture();
  const cleanup = f.api.setup(f.win); f.flush();
  const writes = f.prefs.writes;
  for (const deltaY of [-100, 100]) {
    const event = f.toolbar.emit("wheel", {target: f.items, deltaY, deltaX: 0});
    assert.equal(event.defaultPrevented, undefined);
    assert.equal(event.stopped, undefined);
    assert.equal(f.api.getState(f.win).activePage, 0);
    assert.equal(f.prefs.writes, writes);
  }
  cleanup();
});

test("wheel inside native folder popups leaves scrolling and page selection untouched", () => {
  const f = fixture(JSON.stringify({version:2,rowCount:2,pageCount:3,activePage:1}));
  const cleanup = f.api.setup(f.win); f.flush();
  const folder = f.items.children[0];
  const popup = folder.appendChild(new Element("menupopup"));
  const menuitem = popup.appendChild(new Element("menuitem"));
  const label = menuitem.appendChild(new Element("label"));
  let closes = 0;
  folder.open = true;
  folder.menupopup = popup;
  popup.hidePopup = () => { closes++; folder.open = false; };
  f.view._openedMenuButton = folder;
  const writes = f.prefs.writes;
  for (const target of [popup, menuitem, label]) {
    for (const retargeted of [false, true]) {
      const event = f.toolbar.emit("wheel", {
        target: retargeted ? folder : target, originalTarget: target, deltaY: 100, deltaX: 0,
      });
      assert.equal(f.api.getState(f.win).activePage, 1, "popup wheel never changes bookmark pages");
      assert.equal(event.defaultPrevented, undefined, "popup scrolling remains native");
      assert.equal(event.stopped, undefined, "popup wheel reaches native listeners");
      assert.equal(f.prefs.writes, writes, "popup scrolling never writes page preferences");
      assert.equal(closes, 0, "popup remains open");
    }
  }
  cleanup();
});

test("page selection clears native folder hover visuals and repairs focus only from hidden toolbar items", () => {
  const f=fixture(JSON.stringify({version:2,rowCount:2,pageCount:2,activePage:0}));nativeTransfer(f);
  let clears=0, focused=null;
  f.view._clearOverFolder=()=>clears++;
  f.view._dropIndicator={collapsed:false};
  f.win.ToolbarKeyboardNavigator={_focusButton:button=>{focused=button;f.doc.activeElement=button;}};
  const cleanup=f.api.setup(f.win);f.flush();
  f.doc.activeElement=f.items.children[0];
  pageAt(f,1).emit("command");f.flush();
  assert.equal(clears,1,"page switching cancels the native folder-hover timer");
  assert.equal(f.view._dropIndicator.collapsed,true,"stale native drop indicator is hidden");
  assert.equal(focused,pageAt(f,1),"keyboard navigator focuses the selected page control");
  focused=null;f.doc.activeElement=f.items.children[0];pageAt(f,0).emit("command");
  f.doc.activeElement=f.items.children[0];
  f.doc.getElementById("vitrina-bookmarks-pages").emit("click",{target:pageAt(f,1)});
  pageAt(f,1).emit("command");
  assert.equal(focused,null,"pointer page commands do not route keyboard focus");
  f.doc.activeElement={localName:"textbox"};focused=null;
  pageAt(f,0).emit("command");
  assert.equal(focused,null,"selection does not steal focus from page/content controls");
  const pages=f.doc.getElementById("vitrina-bookmarks-pages");
  cleanup();
  assert.equal(pages.listeners.get("click").size,0,"page pointer handler is detached on cleanup");
});

test("cross-page moves preserve every other page's sparse cells without native sorting", async () => {
  const f=fixture(JSON.stringify({version:2,rowCount:2,pageCount:2,activePage:1,pages:{[B]:1},rows:{[A]:0,[B]:1},columns:{[A]:8,[B]:4}}));nativeTransfer(f);
  let transactions=0;f.win.PlacesUIUtils.handleTransferItems=async()=>{transactions++;return [A];};
  const cleanup=f.api.setup(f.win);f.flush();const native=[...f.items.children];
  f.toolbar.emit("drop",{target:f.items,clientX:50,clientY:5,dataTransfer:transfer([{itemGuid:A}])});
  await settle(f);
  const state=f.api.getState(f.win);
  assert.equal(transactions,0,"same-row cross-page local moves never reorder Places");
  assert.equal(state.pages[A],1);
  assert.equal(state.columns[A],1);
  assert.equal(state.columns[B],4);
  assert.deepEqual(f.items.children,native);
  pageAt(f,0).emit("command");f.flush();
  assert.equal(native[0].style.getPropertyValue("display"),"none");
  assert.equal(f.doc.getElementById("vitrina-bookmarks-remove-page").hidden,false,"source page is now empty");
  cleanup();
});

test("incoming completion belongs to the drop page even when a different page is selected", async () => {
  const f=fixture(JSON.stringify({version:2,rowCount:2,pageCount:2,activePage:1,pages:{[B]:1},rows:{[A]:1,[B]:1},columns:{[A]:8,[B]:4}}));nativeTransfer(f);
  let complete;f.win.PlacesUIUtils.handleTransferItems=()=>new Promise(resolve=>complete=resolve);
  f.api.setup(f.win);f.flush();
  f.toolbar.emit("drop",{target:f.items,clientX:50,clientY:5,dataTransfer:transfer([{uri:"https://example.test/"}],"copy","text/x-moz-url")});
  pageAt(f,0).emit("command");f.flush();complete([C]);await settle(f);
  const state=f.api.getState(f.win);
  assert.equal(state.activePage,0);
  assert.equal(state.pages[C],1,"async completion uses the captured target page");
  assert.equal(state.columns[A],8,"painting another page cannot erase the user's prior layout");
  assert.equal(state.columns[B],4);
  assert.equal(state.columns[C],1);
});

test("legacy cross-page moves preserve resolved source-page columns and the source hole", () => {
  const f=fixture(JSON.stringify({version:1,rowCount:2,rows:{}}),[A,B,C]);nativeTransfer(f);
  const cleanup=f.api.setup(f.win);f.flush();
  f.doc.getElementById("vitrina-bookmarks-add-page").emit("command");f.flush();
  f.toolbar.emit("drop",{target:f.items,clientX:16,clientY:14,dataTransfer:transfer([{itemGuid:A}],"move")});f.flush();
  const state=f.api.getState(f.win);
  assert.equal(state.pages[A],1);
  assert.deepEqual({...state.columns},{[A]:0,[B]:1,[C]:2},"legacy source slots are materialized before its membership changes");
  assert.equal(f.items.children[1].style.getPropertyValue("grid-column"),"2");
  assert.equal(f.items.children[2].style.getPropertyValue("grid-column"),"3");
  cleanup();
});

test("incoming transfers never persist temporary page-zero packing on an unrelated page", async () => {
  for (const flavor of ["text/x-moz-url", "text/x-moz-place"]) {
    const X = "bookmarkX___";
    const f = fixture(JSON.stringify({version:2,rowCount:2,pageCount:2,activePage:1,
      rows:{},pages:{[B]:1},columns:{[A]:0,[B]:0}}), [A,B,C]);
    nativeTransfer(f);
    const cleanup = f.api.setup(f.win); f.flush();
    f.win.PlacesUIUtils.handleTransferItems = async () => {
      const node = {bookmarkGuid:X,icon:"icon",parent:f.view._resultNode};
      f.nodes.splice(1,0,node); f.view._resultNode.childCount++;
      f.view._insertNewItem(node,f.items,f.items.children[1]);
      f.mutations.forEach(o=>o.cb([]));
      return [X];
    };
    f.toolbar.emit("drop",{clientX:5,clientY:14,
      dataTransfer:transfer([{uri:"https://example.test/",itemGuid:A}],"copy",flavor)});
    await settle(f);
    pageAt(f,0).emit("command"); f.flush();
    assert.equal(f.items.children.find(e=>e._placesNode.bookmarkGuid===C).style.getPropertyValue("grid-column"),"2",
      flavor+" must retain implicit page-zero neighbor at column one");
    assert.equal(f.api.getState(f.win).pages[X],1);
    assert.equal(f.api.getState(f.win).columns[X],0);
    cleanup();
  }
});

test("cross-row drop uses coordinates and persistent GUID mapping without rewriting Places order", async () => {
  const f = fixture(); nativeTransfer(f);
  let transactions = 0;
  f.win.PlacesUIUtils.handleTransferItems = async () => { transactions++; return [A]; };
  const cleanup = f.api.setup(f.win); f.flush();
  const native = [...f.items.children];
  const dt = transfer([{ itemGuid: A, parentGuid: "toolbar_____", type: "text/x-moz-place" }]);
  const over = f.toolbar.emit("dragover", { target: f.items, dataTransfer: dt, clientX: 10, clientY: 42 });
  assert.equal(over.defaultPrevented, true);
  const drop = f.toolbar.emit("drop", { target: f.items, dataTransfer: dt, clientX: 10, clientY: 42 });
  assert.equal(drop.defaultPrevented, true);
  await settle(f);
  assert.equal(f.api.getState(f.win).rows[A], 1);
  assert.equal(JSON.parse(f.prefs.value).rows[A], 1);
  assert.equal(f.items.children[0].style.getPropertyValue("grid-row"), "2");
  assert.deepEqual(f.items.children, native);
  assert.equal(transactions, 0, "cross-row presentation changes preserve actual Places order");
  cleanup();
});

test("exact drop columns survive rerender and restart without changing native identity", async () => {
  const f = fixture(); nativeTransfer(f);
  f.api.setup(f.win); f.flush();
  const native = [...f.items.children];
  const dt = transfer([{ itemGuid: A }]);
  f.toolbar.emit("drop", { target: f.items, clientX: 145, clientY: 42, dataTransfer: dt });
  await settle(f);
  assert.equal(native[0].style.getPropertyValue("grid-column"), "5", "drop selects the fifth cell, not the next packed position");
  assert.equal(JSON.parse(f.prefs.value).columns[A], 4);
  f.mutations.forEach(o => o.cb([])); f.flush();
  assert.deepEqual(f.items.children, native);
  const next = fixture(f.prefs.value); next.api.setup(next.win); next.flush();
  assert.equal(next.items.children[0].style.getPropertyValue("grid-column"), "5");
  assert.equal(next.items.children[0].style.getPropertyValue("grid-row"), "2");
});

test("incoming URLs, files and copies assign only GUIDs returned by native Places transactions", async () => {
  for (const flavor of ["text/x-moz-url", "application/x-moz-file", "text/x-moz-place"]) {
    const f = fixture(); nativeTransfer(f);
    let received;
    f.win.PlacesUIUtils.handleTransferItems = async (...args) => { received = args; return [C]; };
    f.api.setup(f.win); f.flush();
    const dt = transfer([{ uri: "https://example.test/", itemGuid: A, title: "Example", type: flavor }], "copy", flavor);
    f.toolbar.emit("drop", { target: f.items, clientX: 50, clientY: 42, dataTransfer: dt });
    await settle(f);
    assert.ok(received, flavor + " uses native transactions");
    assert.equal(received[1].parentGuid, "toolbar_____");
    assert.equal(received[2], true);
    assert.equal(received[3], f.view);
    assert.equal(f.api.getState(f.win).rows[C], 1);
    assert.equal(f.api.getState(f.win).rows[A], undefined, "copy never reassigns the original GUID");
  }
});

test("incoming cross-row transfer preserves legacy cells in unaffected rows", async () => {
  const f = fixture(); nativeTransfer(f);
  f.win.PlacesUIUtils.handleTransferItems = async () => {
    const node = { bookmarkGuid: C, icon: "icon", parent: f.view._resultNode };
    f.nodes.unshift(node); f.view._resultNode.childCount++;
    f.view._insertNewItem(node, f.items, f.items.children[0]);
    return [C];
  };
  f.api.setup(f.win);
  f.toolbar.emit("drop", { clientX: 145, clientY: 42, dataTransfer: transfer([{ uri: "https://example.test/" }], "copy", "text/x-moz-url") });
  await settle(f);
  assert.equal(f.items.children.find(e => e._placesNode.bookmarkGuid === A).style.getPropertyValue("grid-column"), "1");
  assert.equal(f.items.children.find(e => e._placesNode.bookmarkGuid === B).style.getPropertyValue("grid-column"), "2");
  assert.equal(f.api.getState(f.win).columns[C], 4);
});

test("drag feedback identifies one scrolled cell and clears both coordinates", () => {
  for (const direction of ["ltr", "rtl"]) {
    const f = fixture(); nativeTransfer(f);
    const computed = f.win.getComputedStyle();
    f.win.getComputedStyle = () => ({ ...computed, direction });
    f.items.scrollLeft = direction === "ltr" ? 64 : -64;
    const cleanup = f.api.setup(f.win);
    const clientX = direction === "ltr" ? 49 : 271;
    f.toolbar.emit("dragover", { clientX, clientY: 42, dataTransfer: transfer([{ itemGuid: A }]) });
    assert.equal(f.items.getAttribute("data-vitrina-drop-row"), "1");
    assert.equal(f.items.getAttribute("data-vitrina-drop-column"), "3");
    assert.equal(f.items.style.getPropertyValue("--vitrina-bookmark-drop-column"), "3");
    f.toolbar.emit("dragend");
    assert.equal(f.items.hasAttribute("data-vitrina-drop-row"), false);
    assert.equal(f.items.hasAttribute("data-vitrina-drop-column"), false);
    cleanup();
    assert.equal(f.items.style.getPropertyValue("--vitrina-bookmark-drop-column"), "");
  }
});

test("external javascript drops retain Firefox native speedbump and multi-URL rejection", async () => {
  const f = fixture(); nativeTransfer(f);
  let transactions = 0, nativeDrops = 0;
  f.win.PlacesUIUtils.handleTransferItems = async () => { transactions++; return [C]; };
  f.win.PlacesControllerDragHelper.onDrop = async (ip, dt, view) => { nativeDrops++; view.selectItems([C], false); };
  f.api.setup(f.win); f.flush();
  const payload = [{ uri: "javascript:alert(1)", type: "text/x-moz-url" }];
  f.toolbar.emit("drop", { target: f.items, clientY: 42, dataTransfer: transfer(payload, "copy", "text/x-moz-url") });
  await settle(f);
  assert.equal(nativeDrops, 1, "native onDrop owns single-bookmark confirmation dialog");
  assert.equal(transactions, 0);
  assert.equal(f.api.getState(f.win).rows[C], 1);
  payload.push({ uri: "https://example.test/" });
  f.toolbar.emit("drop", { target: f.items, clientY: 42, dataTransfer: transfer(payload, "copy", "text/x-moz-url") });
  await settle(f);
  assert.equal(transactions, 0, "mixed javascript batch must never reach transaction layer");
  assert.equal(nativeDrops, 1);
});

test("bookmarklet classification uses the native URL parser, including embedded scheme whitespace", async () => {
  const f = fixture(); nativeTransfer(f); f.win.URL = URL;
  let transactions = 0, nativeDrops = 0;
  f.win.PlacesUIUtils.handleTransferItems = async () => { transactions++; return [C]; };
  f.win.PlacesControllerDragHelper.onDrop = async () => { nativeDrops++; };
  f.api.setup(f.win);
  f.toolbar.emit("drop", { target: f.items, clientY: 42,
    dataTransfer: transfer([{ uri: "java\tscript:alert(1)", type: "text/x-moz-url" }], "copy", "text/x-moz-url") });
  await settle(f);
  assert.equal(nativeDrops, 1);
  assert.equal(transactions, 0);
});

test("native browser tabs and split views are unwrapped safely, duplicate URL flavors are ignored", async () => {
  const f = fixture(); nativeTransfer(f);
  let received;
  f.win.PlacesUIUtils.handleTransferItems = async nodes => { received = nodes; return [C]; };
  f.win.XULElement = { isInstance: value => value instanceof Element };
  f.api.setup(f.win); f.flush();
  const tab = new Element("tab");
  tab.documentGlobal = { isChromeWindow: true }; tab.label = "Page";
  tab.linkedBrowser = { currentURI: { spec: "https://example.test/" } };
  const dt = { dropEffect: "copy", mozItemCount: 1, mozTypesAt: () => ["application/x-moz-tabbrowser-tab"], mozGetDataAt: () => tab };
  f.toolbar.emit("drop", { target: f.items, clientY: 42, dataTransfer: dt }); await settle(f);
  assert.equal(received?.[0]?.uri, "https://example.test/");
  const split = new Element("tab-split-view-wrapper"); split.documentGlobal = { isChromeWindow: true }; split.tabs = [tab, tab];
  dt.mozGetDataAt = () => split;
  f.toolbar.emit("drop", { target: f.items, clientY: 42, dataTransfer: dt }); await settle(f);
  assert.equal(received.length, 2);
  const payload = transfer([{ uri: "https://example.test/" }], "copy", "text/x-moz-url"); payload.mozItemCount = 2;
  f.toolbar.emit("drop", { target: f.items, clientY: 42, dataTransfer: payload }); await settle(f);
  assert.equal(received.length, 1, "same native URL data is not bookmarked twice");
});

test("same-row rearrangement uses native insertion index but never changes a different row", async () => {
  const f = fixture(); nativeTransfer(f);
  f.items.children.forEach((e, i) => e.rect = { left: i * 32, right: i * 32 + 32, top: 0, bottom: 28, width: 32, height: 28 });
  let point;
  f.win.PlacesUIUtils.handleTransferItems = async (nodes, ip) => { point = ip; return [A]; };
  f.api.setup(f.win); f.flush();
  f.toolbar.emit("drop", { target: f.items, clientY: 14, clientX: 60,
    dataTransfer: transfer([{ itemGuid: A, type: "text/x-moz-place" }]) });
  await settle(f);
  assert.equal(point?.index, 2, "native insertion point is after last item in target row");
  assert.equal(f.api.getState(f.win).rows[A], 0);
});

test("sparse visual order determines the native insertion point, not DOM order", async () => {
  const f = fixture(JSON.stringify({ version: 1, rowCount: 2, rows: {}, columns: { [A]: 4, [B]: 0, [C]: 2 } }), [A, B, C]);
  nativeTransfer(f);
  f.items.children.forEach((e, i) => {
    const column = [4, 0, 2][i];
    e.rect = { left: column * 32, right: column * 32 + 32, top: 0, bottom: 28, width: 32, height: 28 };
  });
  let point;
  f.win.PlacesUIUtils.handleTransferItems = async (_nodes, ip) => { point = ip; return [B]; };
  f.api.setup(f.win);
  f.toolbar.emit("drop", { clientX: 48, clientY: 14, dataTransfer: transfer([{ itemGuid: B }]) });
  await settle(f);
  assert.equal(point.index, 2, "cell one inserts before C in native Places order");
  assert.equal(f.api.getState(f.win).columns[B], 1);
});

function positionCells(f, columns, rows = {}, direction = "ltr") {
  const computed = f.win.getComputedStyle();
  f.win.getComputedStyle = () => ({ ...computed, direction });
  f.items.children.forEach(e => {
    const guid = e._placesNode.bookmarkGuid, column = columns[guid], row = rows[guid] || 0;
    const left = direction === "rtl" ? 320 - (column + 1) * 32 : column * 32;
    e.rect = { left, right: left + 32, top: row * 28, bottom: (row + 1) * 28, width: 32, height: 28 };
  });
}

test("occupied cells highlight insertion boundaries on both halves rather than replacement slots", () => {
  for (const direction of ["ltr", "rtl"]) {
    const f = fixture("", [A, B, C]); nativeTransfer(f);
    positionCells(f, { [A]: 0, [B]: 1, [C]: 2 }, {}, direction);
    const cleanup = f.api.setup(f.win);
    for (const [inline, boundary] of [[40, 1], [56, 2]]) {
      const clientX = direction === "ltr" ? inline : 320 - inline;
      f.toolbar.emit("dragover", { clientX, clientY: 14, dataTransfer: transfer([{ itemGuid: A }]) });
      assert.equal(f.items.getAttribute("data-vitrina-drop-mode"), "insert");
      assert.equal(f.items.getAttribute("data-vitrina-drop-column"), String(boundary));
    }
    f.toolbar.emit("dragleave");
    assert.equal(f.items.hasAttribute("data-vitrina-drop-mode"), false);
    cleanup();
  }
});

test("same-row occupied drops insert in visual order without swapping neighbors and persist", async () => {
  for (const [moving, x, expected] of [
    [A, 56, { [B]: 0, [A]: 1, [C]: 2 }],
    [C, 40, { [A]: 0, [C]: 1, [B]: 2 }],
    [A, 40, { [A]: 0, [B]: 1, [C]: 2 }],
  ]) {
    const f = fixture("", [A, B, C]); nativeTransfer(f);
    positionCells(f, { [A]: 0, [B]: 1, [C]: 2 });
    let transactions = 0;
    f.win.PlacesUIUtils.handleTransferItems = async () => { transactions++; return [moving]; };
    f.api.setup(f.win);
    f.toolbar.emit("drop", { clientX: x, clientY: 14, dataTransfer: transfer([{ itemGuid: moving }]) });
    await settle(f);
    const state = f.api.getState(f.win);
    assert.deepEqual({ ...state.columns }, expected);
    assert.equal(new Set(Object.values(state.columns)).size, 3);
    assert.equal(transactions, 1, "same-row moves still use the native transaction layer");
    const next = fixture(f.prefs.value, [A, B, C]); next.api.setup(next.win);
    assert.deepEqual({ ...next.api.getState(next.win).columns }, expected);
  }
});

test("cross-row boundary insertion shifts the occupied chain in order and leaves later sparse icons intact", async () => {
  const D = "bookmarkD___", E = "bookmarkE___";
  const columns = { [A]: 4, [B]: 0, [C]: 1, [D]: 2, [E]: 6 }, rows = { [A]: 1 };
  const f = fixture(JSON.stringify({version:1,rowCount:2,rows,columns}), [A,B,C,D,E]); nativeTransfer(f);
  positionCells(f, columns, rows);
  let transactions = 0;
  f.win.PlacesUIUtils.handleTransferItems = async () => { transactions++; return [A]; };
  f.api.setup(f.win);
  f.toolbar.emit("drop", { clientX: 40, clientY: 14, dataTransfer: transfer([{itemGuid:A}]) });
  await settle(f);
  assert.deepEqual({ ...f.api.getState(f.win).columns }, { [A]:1, [B]:0, [C]:2, [D]:3, [E]:6 });
  assert.equal(f.api.getState(f.win).rows[A], 0);
  assert.equal(transactions, 0, "cross-row presentation move never rewrites Places");
});

test("copying after an occupied cell never compacts the temporary native insertion slot", async () => {
  const D = "bookmarkD___", f = fixture("", [A,B,C]); nativeTransfer(f);
  positionCells(f, {[A]:0,[B]:1,[C]:2});
  f.win.PlacesUIUtils.handleTransferItems = async () => {
    const node = {bookmarkGuid:D, icon:"icon", parent:f.view._resultNode};
    f.nodes.splice(2,0,node); f.view._resultNode.childCount++;
    f.view._insertNewItem(node,f.items,f.items.children[2]);
    return [D];
  };
  f.api.setup(f.win);
  f.toolbar.emit("drop", {clientX:56,clientY:14,dataTransfer:transfer([{itemGuid:A}],"copy")});
  await settle(f);
  assert.deepEqual({...f.api.getState(f.win).columns},{[A]:0,[B]:1,[D]:2,[C]:3});
});

test("sparse copies do not treat a new native row-zero slot as a same-row move source", async () => {
  const D="bookmarkD___", columns={[A]:4,[B]:0,[C]:2};
  const f=fixture(JSON.stringify({version:1,rowCount:2,rows:{},columns}),[A,B,C]); nativeTransfer(f);
  positionCells(f,columns);
  f.win.PlacesUIUtils.handleTransferItems=async()=>{
    const node={bookmarkGuid:D,icon:"icon",parent:f.view._resultNode};
    f.nodes.push(node); f.view._resultNode.childCount++;
    f.view._insertNewItem(node,f.items);
    return [D];
  };
  f.api.setup(f.win);
  f.toolbar.emit("drop",{clientX:88,clientY:14,dataTransfer:transfer([{itemGuid:A}],"copy")});
  await settle(f);
  assert.deepEqual({...f.api.getState(f.win).columns},{[A]:4,[B]:0,[C]:2,[D]:3});
});

test("same-row moves to an empty slot preserve exact sparse placement rather than repacking neighbors", async () => {
  const f=fixture("",[A,B,C]); nativeTransfer(f);
  positionCells(f,{[A]:0,[B]:1,[C]:2});
  f.win.PlacesUIUtils.handleTransferItems=async()=>[A];
  f.api.setup(f.win);
  f.toolbar.emit("drop",{clientX:168,clientY:14,dataTransfer:transfer([{itemGuid:A}])});
  await settle(f);
  assert.deepEqual({...f.api.getState(f.win).columns},{[B]:1,[C]:2,[A]:5});
});

test("sparse occupied insertion anchors to the boundary without refilling unrelated slots", async () => {
  const columns = { [A]:4, [B]:0, [C]:2 };
  const f = fixture(JSON.stringify({version:1,rowCount:2,rows:{},columns}), [A,B,C]); nativeTransfer(f);
  positionCells(f, columns);
  f.win.PlacesUIUtils.handleTransferItems = async () => [B];
  f.api.setup(f.win);
  f.toolbar.emit("drop", { clientX:72, clientY:14, dataTransfer:transfer([{itemGuid:B}]) });
  await settle(f);
  assert.deepEqual({ ...f.api.getState(f.win).columns }, { [A]:4, [B]:2, [C]:3 });
});

test("native lazy toolbar suffix is materialized only after rebuild without replacing existing buttons", async () => {
  const f = fixture(JSON.stringify({ version: 1, rowCount: 3, rows: { [C]: 2 } }), [A, B, C]);
  const first = f.items.children[0];
  f.items.children[2].remove(); f.items.children[1].remove();
  let finish;
  const rebuilt = new Promise(resolve => finish = resolve);
  f.view.promiseRebuilt = () => rebuilt;
  f.api.setup(f.win); f.flush();
  assert.equal(f.items.children.length, 1, "does not race native asynchronous rebuild");
  finish(); await settle(f);
  assert.equal(f.items.children.length, 3, "all real toolbar children exist despite native prefix cap");
  assert.equal(f.items.children[0], first);
  assert.deepEqual(f.items.children.map(n => n._placesNode.bookmarkGuid), [A, B, C]);
  assert.equal(f.items.children[2].style.getPropertyValue("grid-row"), "3");
  assert.equal(f.errors.length, 0);
});

test("row feedback clears over native folder centers, popups and out-of-bounds coordinates", () => {
  const f = fixture(); nativeTransfer(f);
  const folder = f.items.children[0]; folder._placesNode.folder = true;
  folder.rect = { left: 0, right: 32, top: 0, bottom: 28, width: 32, height: 28 };
  let clears = 0; f.view._clearOverFolder = () => clears++;
  f.api.setup(f.win);
  const dataTransfer = transfer([{ itemGuid: B }]);
  f.toolbar.emit("dragover", { target: f.items, clientY: 42, dataTransfer });
  assert.equal(f.items.getAttribute("data-vitrina-drop-row"), "1");
  assert.equal(clears, 1, "switching to an explicit row cancels native folder hover timer");
  const center = f.toolbar.emit("dragover", { target: folder, originalTarget: folder, clientX: 16, clientY: 14, dataTransfer });
  assert.equal(center.stopped, undefined, "native folder center owns its auto-open behavior");
  assert.equal(f.items.hasAttribute("data-vitrina-drop-row"), false);
  const popup = folder.appendChild(new Element("menupopup"));
  const popupDrop = f.toolbar.emit("drop", { originalTarget: popup, clientX: 16, clientY: 42, dataTransfer });
  assert.equal(popupDrop.stopped, undefined, "native popup owns its drop even when overlapping rows");
  f.toolbar.emit("dragover", { target: f.items, clientY: 42, dataTransfer });
  f.toolbar.emit("dragover", { target: f.items, clientX: 400, dataTransfer });
  assert.equal(f.items.hasAttribute("data-vitrina-drop-row"), false);
});

test("cleanup hands overflow back to native Places and cancels late transaction mapping", async () => {
  const f = fixture(); nativeTransfer(f);
  let visibilityUpdates = 0, finish;
  f.view.updateNodesVisibility = () => visibilityUpdates++;
  f.win.PlacesUIUtils.handleTransferItems = () => new Promise(resolve => { finish = resolve; });
  const cleanup = f.api.setup(f.win);
  f.toolbar.emit("drop", { clientY: 42, dataTransfer: transfer([{ uri: "https://example.test/" }], "copy", "text/x-moz-url") });
  cleanup(); cleanup();
  assert.equal(visibilityUpdates, 1, "native overflow is recomputed once after removing row styles");
  finish([C]); await settle(f);
  assert.equal(f.prefs.writes, 0, "a completed native transaction cannot modify disposed row state");
  assert.equal(f.api.getState(f.win), null);
  assert.equal(f.toolbar.listeners.get("drop").size, 0);
});

test("toolbar suffix beyond ten thousand items receives cells and retains local cross-row identity after restart", async () => {
  const guids = Array.from({length:10001}, (_, i) => "large" + String(i).padStart(7, "0"));
  const last = guids.at(-1), f = fixture("", guids); nativeTransfer(f);
  let transactions = 0;
  f.win.PlacesUIUtils.handleTransferItems = async () => { transactions++; return [last]; };
  const cleanup = f.api.setup(f.win);
  assert.equal(f.items.children.at(-1).style.getPropertyValue("grid-column"), "10001");
  f.toolbar.emit("drop", {clientX:16,clientY:42,dataTransfer:transfer([{itemGuid:last}])});
  await settle(f);
  assert.equal(transactions, 0);
  assert.equal(f.api.getState(f.win).rows[last], 1);
  assert.equal(f.api.getState(f.win).columns[last], 0);
  const saved = f.prefs.value;
  cleanup();
  const next = fixture(saved, guids); next.api.setup(next.win);
  assert.equal(next.api.getState(next.win).rows[last], 1);
  assert.equal(next.items.children.at(-1).style.getPropertyValue("grid-column"), "1");
});

test("a foreign Firefox session with a matching synced GUID uses native transfer identity", async () => {
  const f = fixture(); nativeTransfer(f);
  let transfers = 0;
  f.win.PlacesUIUtils.handleTransferItems = async () => { transfers++; return [C]; };
  f.api.setup(f.win);
  f.toolbar.emit("drop", { clientY: 42, dataTransfer: transfer([{ itemGuid: A, instanceId: "different-session" }]) });
  await settle(f);
  assert.equal(transfers, 1, "a GUID collision does not make a foreign transfer a local row-only move");
  assert.equal(f.api.getState(f.win).rows[A], undefined);
  assert.equal(f.api.getState(f.win).rows[C], 1);
});
