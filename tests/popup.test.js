"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const popupDir = path.join(__dirname, "../extension/popup");
const html = fs.readFileSync(path.join(popupDir, "popup.html"), "utf8");
const source = fs.readFileSync(path.join(popupDir, "popup.js"), "utf8");

function fixture() {
  const elements = new Map();
  for (const match of html.matchAll(/<(button|input|div|p)\b([^>]*\bid="([^"]+)"[^>]*)>([^<]*)/g)) {
    const [, tag, attrs, id, text] = match;
    const listeners = new Map();
    const classes = new Set((attrs.match(/class="([^"]*)"/)?.[1] || "").split(/\s+/));
    const element = {
      disabled: /\bdisabled\b/.test(attrs),
      checked: /\bchecked\b/.test(attrs),
      hidden: /\bhidden\b/.test(attrs),
      textContent: text,
      classList: {
        add: (value) => classes.add(value),
        remove: (value) => classes.delete(value),
        contains: (value) => classes.has(value),
      },
      addEventListener(type, handler) {
        const handlers = listeners.get(type) || [];
        handlers.push(handler);
        listeners.set(type, handlers);
      },
      click() {
        // Native disabled controls neither toggle nor dispatch click/change.
        if (this.disabled) return;
        if (tag === "input") this.checked = !this.checked;
        for (const handler of listeners.get("click") || []) handler();
        if (tag === "input") {
          for (const handler of listeners.get("change") || []) handler();
        }
      },
    };
    elements.set(id, element);
  }
  let resolve;
  let reject;
  const pending = new Promise((res, rej) => { resolve = res; reject = rej; });
  const messages = [];
  const initializationErrors = [];
  const root = { dataset: { vitrinaPopupReady: html.match(/data-vitrina-popup-ready="([^"]+)"/)?.[1] } };
  const document = { documentElement: root, getElementById: (id) => elements.get(id) };
  const browser = {
    storage: { local: { get() {
      // Observe the returned initialization chain without an unhandled rejection
      // terminating the RED run before its UI assertions can explain the bug.
      return { then(...args) {
        const result = pending.then(...args);
        result.catch((error) => initializationErrors.push(error.message));
        return result;
      } };
    } } },
    runtime: { sendMessage(message) { messages.push(JSON.parse(JSON.stringify(message))); return Promise.resolve(); } },
  };
  return {
    elements, root, messages, initializationErrors, resolve, reject,
    start() { vm.runInNewContext(source, { document, browser }); },
    async settle() { await new Promise((done) => setImmediate(done)); },
  };
}

const controlIds = ["theme-ink", "theme-gloss", "always-show-left", "always-show-right"];

test("deferred hydration blocks clicks, then publishes saved state before enabling controls", async () => {
  const popup = fixture();
  popup.start();
  for (const id of controlIds) popup.elements.get(id).click();
  assert.deepEqual(popup.messages, [], "pending initialization must not send user changes");
  for (const id of controlIds) assert.equal(popup.elements.get(id).disabled, true, id);
  assert.equal(popup.root.dataset.vitrinaPopupReady, "false");

  popup.resolve({ activeTheme: "gloss", alwaysShowLeftMenu: true, alwaysShowRightMenu: false });
  await popup.settle();
  assert.equal(popup.elements.get("theme-gloss").classList.contains("active"), true);
  assert.equal(popup.elements.get("theme-ink").classList.contains("active"), false);
  assert.equal(popup.elements.get("always-show-left").checked, true);
  assert.equal(popup.elements.get("always-show-right").checked, false);
  assert.equal(popup.root.dataset.vitrinaPopupReady, "true");
  for (const id of controlIds) assert.equal(popup.elements.get(id).disabled, false, id);

  popup.elements.get("always-show-right").click();
  popup.elements.get("always-show-left").click();
  popup.elements.get("theme-ink").click();
  popup.elements.get("theme-gloss").click();
  assert.deepEqual(popup.messages, [
    { type: "SET_MENU_OPTIONS", alwaysShowLeft: true, alwaysShowRight: true },
    { type: "SET_MENU_OPTIONS", alwaysShowLeft: false, alwaysShowRight: true },
    { type: "SWITCH_THEME", theme: "ink" },
    { type: "SWITCH_THEME", theme: "gloss" },
  ]);
});

test("rejected hydration is handled and leaves controls disabled with a useful status", async () => {
  const popup = fixture();
  popup.start();
  popup.reject(new Error("storage unavailable"));
  await popup.settle();
  assert.deepEqual(popup.initializationErrors, [], "initialization rejection must be handled");
  assert.equal(popup.root.dataset.vitrinaPopupReady, "false");
  for (const id of controlIds) {
    assert.equal(popup.elements.get(id).disabled, true, id);
    popup.elements.get(id).click();
  }
  assert.deepEqual(popup.messages, []);
  const status = popup.elements.get("popup-status");
  assert.ok(status, "an accessible status element must explain the failure");
  assert.equal(status.hidden, false);
  assert.match(status.textContent, /Unable to load settings/);
  assert.match(status.textContent, /Reopen/);
});
