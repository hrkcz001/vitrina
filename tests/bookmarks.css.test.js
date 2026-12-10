"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const file = path.join(__dirname, "../extension/themes/bookmarks.css");
const css = fs.existsSync(file) ? fs.readFileSync(file, "utf8").replace(/\/\*[\s\S]*?\*\//g, "") : "";
function declarations(selector) {
  const rules = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)];
  return rules.filter(([, selectors]) => selectors.split(",").map(s => s.trim()).includes(selector)).map(([, , body]) => body).join("\n");
}
// Contract tests only: real XUL layout, clipping, specificity and hit testing
// must also be exercised by the parent in its disposable Firefox profile.
test("explicit rows reserve empty tracks and use a fixed horizontally scrollable icon grid", () => {
  const rule = declarations('#PlacesToolbar > #PlacesToolbarItems[data-vitrina-bookmark-rows="true"]');
  assert.match(rule, /display:\s*grid\s*!important/);
  assert.match(rule, /grid-template-rows:\s*repeat\(var\(--vitrina-bookmark-rows\),\s*var\(--vitrina-bookmark-row-height\)\)/);
  assert.match(rule, /grid-auto-columns:\s*var\(--vitrina-bookmark-cell-width\)/);
  assert.match(rule, /overflow-x:\s*auto/);
  assert.match(rule, /overflow-y:\s*hidden/);
  assert.match(rule, /padding:\s*0\s*!important/);
  assert.match(rule, /height:\s*auto\s*!important/, "horizontal scrollbar must not reduce the final row's usable height");
});

test("hover text is an absolute cursor-transparent overlay and never expands icon cells", () => {
  const base = declarations('#PlacesToolbarItems[data-vitrina-bookmark-rows="true"] > .bookmark-item > .toolbarbutton-text');
  assert.match(base, /position:\s*absolute\s*!important/);
  assert.match(base, /pointer-events:\s*none\s*!important/);
  assert.match(base, /opacity:\s*0\s*!important/);
  assert.doesNotMatch(base, /transition:[^;]*(?:width|margin)/);
  const hover = declarations('#PlacesToolbarItems[data-vitrina-bookmark-rows="true"] > .bookmark-item[label]:not([label=""]):hover > .toolbarbutton-text');
  assert.match(hover, /opacity:\s*1\s*!important/);
  assert.match(hover, /margin:\s*0\s*!important/);
  assert.match(hover, /pointer-events:\s*none\s*!important/);
});

test("add-row control and Other Bookmarks occupy normal-flow reserved slots", () => {
  const plus = declarations('#vitrina-bookmarks-add-row');
  assert.match(plus, /position:\s*static\s*!important/);
  assert.match(plus, /flex:\s*0 0 var\(--vitrina-bookmark-control-width\)/);
  assert.match(plus, /width:\s*var\(--vitrina-bookmark-control-width\)/);
  const other = declarations('#PlacesToolbar:has(> #PlacesToolbarItems[data-vitrina-bookmark-rows="true"]) > #OtherBookmarks');
  assert.match(other, /position:\s*static\s*!important/);
  assert.match(other, /flex:\s*0 0 var\(--vitrina-bookmark-cell-width\)/);
  assert.match(css, /\[data-vitrina-drop-row\][\s\S]*background-position/);
});
