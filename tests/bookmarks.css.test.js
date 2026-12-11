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
test("bookmark surface adds only a dark subtle hatch behind native cells", () => {
  const surface = declarations('#PersonalToolbar:has(#PlacesToolbarItems[data-vitrina-bookmark-rows="true"])');
  assert.match(surface, /background-image:\s*repeating-linear-gradient\(/);
  assert.match(surface, /background-color:\s*#202022\s*!important/);
  assert.match(surface, /rgb\(255 255 255 \/ 2%\)/);
  assert.doesNotMatch(surface, /(?:^|;)\s*(?:filter|opacity|transform|position|padding|margin|border|height|width):/,
    "surface paint must not alter icon colors, grid geometry or native hit targets");
});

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
  assert.match(base, /max-width:\s*0\s*!important/);
  assert.match(base, /transition:[^;]*max-width 0\.2s ease-out/);
  const hover = declarations('#PlacesToolbarItems[data-vitrina-bookmark-rows="true"] > .bookmark-item[label]:not([label=""]):hover > .toolbarbutton-text');
  assert.match(hover, /opacity:\s*1\s*!important/);
  assert.match(hover, /margin:\s*0\s*!important/);
  assert.match(hover, /pointer-events:\s*none\s*!important/);
  assert.match(hover, /max-width:\s*var\(--vitrina-bookmark-label-width/);
});

test("bookmark label reveals the original themed highlight rather than a tooltip bubble", () => {
  const base = declarations('#PlacesToolbarItems[data-vitrina-bookmark-rows="true"] > .bookmark-item > .toolbarbutton-text');
  assert.match(base, /background:\s*var\(--vitrina-bookmark-hover-background/);
  assert.match(base, /box-shadow:\s*var\(--vitrina-bookmark-hover-shadow/);
  assert.match(base, /inset-inline-start:\s*0\s*!important/);
  assert.match(base, /padding-inline-start:\s*calc\(var\(--vitrina-bookmark-cell-width\)/);
  assert.match(base, /background-color:\s*var\(--vitrina-bookmark-label-surface/,
    "translucent hover gradient needs an opaque backing to occlude neighboring icons");
  assert.doesNotMatch(base, /arrowpanel-background|translateY/);
});

test("themes retain their original bookmark label width and gap", () => {
  for (const [theme, width, gap] of [["ink",160,6], ["gloss",150,4]]) {
    const source = fs.readFileSync(path.join(__dirname, `../extension/themes/${theme}.css`), "utf8");
    assert.match(source, new RegExp(`--vitrina-bookmark-label-width:\\s*${width}px`));
    assert.match(source, new RegExp(`--vitrina-bookmark-label-gap:\\s*${gap}px`));
    assert.match(source, /--vitrina-bookmark-label-surface:/);
  }
});

test("remove-row controls reserve one per-row column and hidden controls do not paint or intercept input", () => {
  const wrapper = declarations('#vitrina-bookmarks-row-controls');
  assert.match(wrapper, /position:\s*static\s*!important/);
  assert.match(wrapper, /flex:\s*0 0 var\(--vitrina-bookmark-control-width\)/);
  assert.match(wrapper, /grid-template-rows:\s*repeat\(var\(--vitrina-bookmark-rows\)/);
  assert.match(wrapper, /pointer-events:\s*none\s*!important/);
  const minus = declarations('#vitrina-bookmarks-row-controls > .vitrina-bookmarks-remove-row');
  assert.match(minus, /position:\s*static\s*!important/);
  assert.match(minus, /width:\s*var\(--vitrina-bookmark-control-width\)/);
  assert.match(minus, /pointer-events:\s*auto\s*!important/);
  assert.match(declarations('#vitrina-bookmarks-row-controls > .vitrina-bookmarks-remove-row[hidden]'), /display:\s*none\s*!important/);
});

test("add-row control paints as a rounded trapezoid without changing its hit slot", () => {
  const plus = declarations('#vitrina-bookmarks-add-row');
  assert.match(plus, /position:\s*relative\s*!important/);
  const shape = declarations('#vitrina-bookmarks-add-row::before');
  assert.match(shape, /content:\s*[\"']\s*[\"']\s*!important/);
  assert.match(shape, /position:\s*absolute\s*!important/);
  assert.match(shape, /pointer-events:\s*none\s*!important/);
  assert.match(shape, /clip-path:\s*path\(/);
  assert.match(shape, /border-radius:/);
  assert.match(shape, /transform:\s*scaleY\(-1\)\s*!important/);
  assert.doesNotMatch(plus, /transform:/, "only paint is flipped, never the hit slot");
  const text = declarations('#vitrina-bookmarks-add-row > .toolbarbutton-text');
  assert.match(text, /position:\s*relative\s*!important/);
  assert.match(text, /z-index:\s*1\s*!important/);
  assert.doesNotMatch(text, /transform:/);
});

test("occupied drop feedback paints a narrow boundary without covering the occupied cell", () => {
  const rule = declarations('#PlacesToolbarItems[data-vitrina-bookmark-rows="true"][data-vitrina-drop-mode="insert"]');
  assert.match(rule, /background-size:\s*2px var\(--vitrina-bookmark-row-height\)/);
  assert.match(rule, /background-image:\s*linear-gradient\(currentColor, currentColor\)/);
  assert.match(rule, /background-position:[^;]*--vitrina-bookmark-drop-column[^;]*--vitrina-bookmark-drop-row/);
});

test("insertion boundary paints above bookmark labels and dragged-over labels stay hidden", () => {
  const indicator = declarations('#PlacesToolbarItems[data-vitrina-bookmark-rows="true"][data-vitrina-drop-mode="insert"]::after');
  assert.match(indicator, /position:\s*absolute\s*!important/);
  assert.match(indicator, /pointer-events:\s*none\s*!important/);
  assert.match(indicator, /z-index:\s*3\s*!important/);
  assert.match(indicator, /width:\s*2px\s*!important/);
  assert.match(indicator, /inset-inline-start:[^;]*--vitrina-bookmark-drop-column/);
  const label = declarations('#PlacesToolbarItems[data-vitrina-bookmark-rows="true"][data-vitrina-drop-mode] > .bookmark-item[label]:not([label=""]):hover > .toolbarbutton-text');
  assert.match(label, /opacity:\s*0\s*!important/);
  const fading = declarations('#PlacesToolbarItems[data-vitrina-bookmark-rows="true"][data-vitrina-drop-mode] > .bookmark-item[label]:not([label=""]) > .toolbarbutton-text');
  assert.match(fading, /opacity:\s*0\s*!important/);
  assert.match(fading, /transition:\s*none\s*!important/);
});

test("drop feedback paints a single cell using both coordinates without adding a grid child", () => {
  const rule = declarations('#PlacesToolbarItems[data-vitrina-bookmark-rows="true"][data-vitrina-drop-row][data-vitrina-drop-column]');
  assert.match(rule, /background-size:\s*var\(--vitrina-bookmark-cell-width\) var\(--vitrina-bookmark-row-height\)/);
  assert.match(rule, /background-position:[^;]*--vitrina-bookmark-drop-column[^;]*--vitrina-bookmark-drop-row/);
  assert.match(rule, /background-attachment:\s*local/);
});

test("add-row control and Other Bookmarks occupy normal-flow reserved slots", () => {
  const plus = declarations('#vitrina-bookmarks-add-row');
  assert.match(plus, /position:\s*relative\s*!important/);
  assert.match(plus, /flex:\s*0 0 var\(--vitrina-bookmark-control-width\)/);
  assert.match(plus, /width:\s*var\(--vitrina-bookmark-control-width\)/);
  assert.match(plus, /order:\s*4\s*!important/);
  assert.match(plus, /margin-block-start:\s*calc\(\(var\(--vitrina-bookmark-rows\)\s*-\s*1\)\s*\*\s*var\(--vitrina-bookmark-row-height\)\)/);
  const other = declarations('#PlacesToolbar:has(> #PlacesToolbarItems[data-vitrina-bookmark-rows="true"]) > #OtherBookmarks');
  assert.match(other, /position:\s*static\s*!important/);
  assert.match(other, /flex:\s*0 0 var\(--vitrina-bookmark-cell-width\)/);
  assert.match(css, /\[data-vitrina-drop-row\][\s\S]*background-position/);
});
