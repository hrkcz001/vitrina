"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const css = fs.readFileSync(path.join(__dirname, "../extension/themes/ink.css"), "utf8")
  .replace(/\/\*[\s\S]*?\*\//g, "");
const api = fs.readFileSync(path.join(__dirname, "../extension/api.js"), "utf8");

function declaration(selector, property) {
  const values = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
    .filter(([, selectors]) => selectors.split(",").map(s => s.trim()).includes(selector))
    .flatMap(([, , body]) => body.split(";").map(line => line.trim()))
    .filter(line => line.startsWith(`${property}:`))
    .map(line => line.slice(property.length + 1).replace(/\s*!important\s*$/, "").trim());
  assert.ok(values.length, `missing ${property} for ${selector}`);
  return values.at(-1).replace(/\s+/g, " ");
}

// Static contract only: the parent must verify the resulting gap in live Firefox.
test("expanded right-menu reservation includes every managed button plus the capsule gap", () => {
  const ids = api.match(/const RIGHT_WIDGET_IDS\s*=\s*(\[[^;]+\]);/);
  assert.ok(ids, "read the actual managed right-widget IDs from api.js");
  const managedIds = JSON.parse(ids[1]);
  assert.match(api, /for\s*\(const id of RIGHT_WIDGET_IDS\)[\s\S]*?rightFlyout\.appendChild\(el\)/,
    "the counted managed IDs must drive the actual capsule contents");
  const settingsButtons = [...api.matchAll(/rightFlyout\.appendChild\(settingsBtn\)/g)].length;
  assert.equal(settingsButtons, 1, "the settings button also occupies one capsule slot");
  const count = managedIds.length + settingsButtons;

  // Three window controls, the capsule's existing 4px inset, all button slots,
  // then the existing 8px breathing gap before tabs or the pinned deck.
  const reservation = `calc(var(--btn-width) * 3 + 4px + var(--flyout-btn-width) * ${count} + 8px)`;
  for (const selector of [':root[right-menu-open="true"]', ':root[always-show-right-menu="true"]']) {
    assert.equal(declaration(selector, "--right-menu-width"), reservation,
      `${selector} must reserve all ${count} right-capsule buttons`);
  }
  assert.equal(declaration("#min-right-flyout", "right"), "calc(var(--btn-width) * 3 + 4px)");
  assert.equal(declaration("#min-pinned-deck", "right"), "var(--right-menu-width)");
});

test("transient tab padding consumes the shared expanded reservation", () => {
  assert.equal(declaration(':root[right-menu-open="true"]', "--tabs-right-padding"),
    "var(--right-menu-width)", "do not retain an independent stale expanded width");
});

test("resting and always-show pinned-deck padding retain their existing layout contracts", () => {
  const withDeck = "calc(var(--right-menu-width) + var(--pinned-extensions-width) + var(--pinned-gap))";
  assert.equal(declaration(":root", "--right-menu-width"), "136px");
  assert.equal(declaration(":root", "--tabs-right-padding"), withDeck);
  assert.equal(declaration(':root[has-pinned-extensions="true"]', "--tabs-right-padding"), withDeck);
  assert.equal(declaration(':root[always-show-right-menu="true"]', "--tabs-right-padding"), withDeck);
});
