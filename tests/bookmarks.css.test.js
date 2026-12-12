"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const file = path.join(__dirname, "../extension/themes/bookmarks.css");
const css = fs.existsSync(file) ? fs.readFileSync(file, "utf8").replace(/\/\*[\s\S]*?\*\//g, "") : "";
function declarations(selector, source = css) {
  const rules = [...source.matchAll(/([^{}]+)\{([^{}]*)\}/g)];
  return rules.filter(([, selectors]) => selectors.split(",").map(s => s.trim()).includes(selector)).map(([, , body]) => body).join("\n");
}
function declarationValue(body, property) {
  const matches = [...body.matchAll(new RegExp(`(?:^|;)\\s*${property}:\\s*([^;]+)`, "g"))];
  return matches.at(-1)?.[1].replace(/\s*!important\s*$/, "").trim();
}
// Contract tests only: real XUL layout, clipping, specificity and hit testing
// must also be exercised by the parent in its disposable Firefox profile.
test("plus controls peek from opposite window edges without reserving layout slots", () => {
  const surface=declarations('#PersonalToolbar:has(#PlacesToolbarItems[data-vitrina-bookmark-rows="true"])');
  assert.match(surface,/--vitrina-bookmark-plus-peek:\s*3px/);
  for(const id of ['#vitrina-bookmarks-add-page','#vitrina-bookmarks-add-row']) {
    const button=declarations(id);
    assert.match(button,/position:\s*absolute\s*!important/);
    assert.match(button,/bottom:\s*2px\s*!important/);
    assert.match(button,/transition:\s*transform 0\.15s/);
    assert.doesNotMatch(button, /(?:^|;)\s*(?:order|align-self|margin-block-start|grid-row):/,
      "edge overlays cannot reserve a normal-flow slot or another row");
    assert.match(declarations(id+'[data-near="true"]'),/transform:\s*translateX\(0\)\s*!important/);
    assert.ok(Number(declarationValue(declarations('#vitrina-bookmarks-page-tabs'),'z-index')) >
      Number(declarationValue(button,'z-index')), 'selectors must retain hit priority after plus reveal');
    assert.match(declarations(id+':focus-visible'),/transform:\s*translateX\(0\)\s*!important/);
  }
  assert.match(declarations('#vitrina-bookmarks-page-actions > #vitrina-bookmarks-add-page'), /position:\s*absolute\s*!important/,
    "the edge rule must beat the two-ID action toolbarbutton rule");
  assert.match(declarations('#vitrina-bookmarks-add-page'),/left:\s*0\s*!important/);
  assert.match(declarations('#vitrina-bookmarks-add-row'),/right:\s*0\s*!important/);
  assert.match(declarations('#vitrina-bookmarks-add-page'),/translateX\(calc\(var\(--vitrina-bookmark-plus-peek\)\s*-\s*100%\)\)/);
  assert.match(declarations('#vitrina-bookmarks-add-row'),/translateX\(calc\(100%\s*-\s*var\(--vitrina-bookmark-plus-peek\)\)\)/);
  assert.match(declarations('#vitrina-bookmarks-page-actions'),/display:\s*contents\s*!important/);
});

test("selector surfaces mask the revealed plus glyph in every interaction state", () => {
  const selector = '#vitrina-bookmarks-page-tabs > toolbarbutton';
  assert.match(declarations(selector), /background:\s*var\(--vitrina-bookmark-label-surface,\s*#131318\)/);
  for (const state of [':hover:not([disabled="true"])', '[data-active="true"]']) {
    const body = declarations(selector + state);
    assert.match(body, /background-color:\s*var\(--vitrina-bookmark-label-surface,\s*#131318\)/);
    assert.match(body, /background-image:\s*linear-gradient/);
  }
});

test("compact page selectors stay centered in full row tracks and hidden pages never paint", () => {
  const surface = declarations('#PersonalToolbar:has(#PlacesToolbarItems[data-vitrina-bookmark-rows="true"])');
  assert.match(surface, /--vitrina-bookmark-row-height:\s*28px\s*;/);
  assert.match(surface, /--vitrina-bookmark-page-gap:\s*4px\s*;/);
  const pages=declarations('#vitrina-bookmarks-pages');
  assert.match(pages,/display:\s*flex\s*!important/);
  assert.match(pages,/order:\s*-1\s*!important/);
  const tabs=declarations('#vitrina-bookmarks-page-tabs');
  assert.match(tabs,/display:\s*grid\s*!important/);
  assert.match(tabs,/grid-template-rows:\s*repeat\(var\(--vitrina-bookmark-rows\),\s*var\(--vitrina-bookmark-row-height\)\)/);
  assert.match(tabs,/align-items:\s*center\s*!important/);
  assert.match(tabs,/grid-auto-flow:\s*column\s*!important/);
  assert.match(tabs,/grid-auto-columns:\s*var\(--vitrina-bookmark-page-size\)/);
  const button=declarations('#vitrina-bookmarks-page-tabs > toolbarbutton');
  assert.match(button,/width:\s*var\(--vitrina-bookmark-page-size\)/);
  assert.match(button,/height:\s*var\(--vitrina-bookmark-page-size\)/);
  assert.match(tabs,/(?:^|;)\s*column-gap:\s*var\(--vitrina-bookmark-page-gap\)\s*!important/);
  assert.match(tabs,/(?:^|;)\s*row-gap:\s*0\s*!important/);
  assert.doesNotMatch(tabs,/(?:^|;)\s*gap:/, "vertical selector gaps must not accumulate across rows");
  assert.match(declarations('#vitrina-bookmarks-page-tabs > toolbarbutton[hidden]'),/display:\s*none\s*!important/);
  assert.match(declarations('#vitrina-bookmarks-page-actions > toolbarbutton[hidden]'),/display:\s*none\s*!important/);
  assert.match(declarations('#PlacesToolbarItems[data-vitrina-bookmark-rows="true"] > [data-vitrina-bookmark-inactive="true"]'),/display:\s*none\s*!important/);
  const disabled=declarations('#vitrina-bookmarks-row-controls > .vitrina-bookmarks-remove-row[disabled="true"]');
  assert.match(disabled,/opacity:\s*0\.35\s*!important/);
  assert.doesNotMatch(disabled,/pointer-events:\s*none/,"disabled row minus still has a hover tooltip");
});

test("page selectors derive their shared size from the themed bookmark icon token", () => {
  const surface = declarations('#PersonalToolbar:has(#PlacesToolbarItems[data-vitrina-bookmark-rows="true"])');
  assert.equal(
    declarationValue(surface, '--vitrina-bookmark-page-size'),
    'var(--vitrina-bookmark-icon-size, 18px)',
    'all page selectors must share the themed icon-size token with an 18px fallback',
  );
  const tabs = declarations('#vitrina-bookmarks-page-tabs');
  const button = declarations('#vitrina-bookmarks-page-tabs > toolbarbutton');
  assert.match(tabs, /grid-auto-columns:\s*var\(--vitrina-bookmark-page-size\)/);
  assert.match(button, /width:\s*var\(--vitrina-bookmark-page-size\)/);
  assert.match(button, /height:\s*var\(--vitrina-bookmark-page-size\)/);
});

for (const [theme, size] of [["ink", "18px"], ["gloss", "16px"]]) {
  test(`${theme} page selector size matches ordinary bookmark icon width and height`, () => {
    const source = fs.readFileSync(path.join(__dirname, `../extension/themes/${theme}.css`), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    const scope = declarations(':root', source) + declarations('#PersonalToolbar', source);
    const token = declarationValue(scope, '--vitrina-bookmark-icon-size');
    assert.equal(token, size, `${theme} must expose --vitrina-bookmark-icon-size: ${size} to the bookmark toolbar`);
    const icon = declarations('#PlacesToolbarItems > .bookmark-item .toolbarbutton-icon', source)
      + declarations('#PlacesToolbarItems > .bookmark-item > .toolbarbutton-icon', source);
    for (const dimension of ["width", "height"]) {
      // Gloss keeps the native 16px icon dimensions unless the theme overrides them.
      // This static contract does not replace a live computed-style measurement.
      const value = declarationValue(icon, dimension) ?? "16px";
      const resolved = value === "var(--vitrina-bookmark-icon-size)" ? token : value;
      assert.equal(resolved, size, `${theme} ordinary bookmark icon ${dimension} must match its page-selector token`);
    }
  });
}

test("muted Roman tabs keep native labels and edge actions have no page-minus rail", () => {
  const pages = declarations('#vitrina-bookmarks-pages');
  assert.match(pages, /flex-direction:\s*row\s*!important/);
  assert.doesNotMatch(pages, /(?:^|;)\s*(?:grid-template-columns|grid-template-rows|flex-basis):/,
    "the page wrapper must not become a reserved action rail");
  const tab = declarations('#vitrina-bookmarks-page-tabs > toolbarbutton');
  assert.match(tab, /border:\s*1px\s+solid\s+rgb\(255 255 255 \/ 22%\)\s*!important/);
  assert.match(tab, /color:\s*rgb\(255 255 255 \/ 58%\)\s*!important/);
  assert.match(tab, /font-family:\s*"Times New Roman"[^;]*serif/);
  assert.match(tab, /font-size:\s*13px\s*!important/);
  assert.match(tab, /font-weight:\s*700\s*!important/);
  assert.match(tab, /line-height:\s*1\s*!important/);
  const actions = declarations('#vitrina-bookmarks-page-actions');
  assert.match(actions, /display:\s*contents\s*!important/);
  assert.doesNotMatch(actions, /(?:^|;)\s*(?:grid[^:]*|flex|(?:min-|max-)?(?:width|height)|padding|margin):/,
    "page actions cannot reserve a rail beside the selectors");
  assert.equal(declarations('#vitrina-bookmarks-page-actions > #vitrina-bookmarks-remove-page[hidden]'), "",
    "page removal belongs to its context menu, not a hidden toolbar slot");
  assert.doesNotMatch(declarations('#vitrina-bookmarks-remove-page'), /(?:grid-row|grid-column|position|width|height):/);
  const action = declarations('#vitrina-bookmarks-page-actions > toolbarbutton');
  assert.match(action, /border:\s*none\s*!important/);
  assert.match(action, /font-size:\s*18px\s*!important/);
  assert.match(action, /line-height:\s*1\s*!important/, "font:inherit on the native label must inherit the same plus baseline");
  assert.match(action, /width:\s*var\(--vitrina-bookmark-control-width\)\s*!important/);
  assert.match(action, /height:\s*var\(--vitrina-bookmark-control-width\)\s*!important/);
  assert.match(declarations('#vitrina-bookmarks-add-page::before'), /background:\s*var\(--vitrina-bookmark-label-surface/);
  assert.match(declarations('#vitrina-bookmarks-add-page > .toolbarbutton-text'), /top:\s*-1px\s*!important/);
  assert.match(declarations('#vitrina-bookmarks-remove-page:hover:not([disabled="true"])'), /background:\s*var\(--toolbarbutton-hover-background/);
  for (const selector of ['#vitrina-bookmarks-page-tabs > toolbarbutton', '#vitrina-bookmarks-page-actions > toolbarbutton']) {
    const label = declarations(selector + ' > .toolbarbutton-text');
    assert.match(label, /display:\s*block\s*!important/);
    assert.match(label, /font:\s*inherit\s*!important/);
    assert.match(declarations(selector + ':focus-visible'), /outline:\s*1px solid currentColor\s*!important/);
  }
});

test("page wrapper overrides the theme hbox rule without an extra toolbar-height band", () => {
  const pages = declarations('#PlacesToolbar > hbox#vitrina-bookmarks-pages');
  assert.match(pages, /display:\s*flex\s*!important/);
  assert.match(pages, /width:\s*max-content\s*!important/);
  const tabs = declarations('#vitrina-bookmarks-page-tabs');
  assert.match(tabs, /width:\s*max-content\s*!important/);
  assert.match(tabs, /overflow-x:\s*auto\s*!important/);
  assert.match(tabs, /height:\s*auto\s*!important/, "native horizontal scrollbar must not consume the final selector row");
  assert.match(pages, /height:\s*calc\(var\(--vitrina-bookmark-rows\)\s*\*\s*var\(--vitrina-bookmark-row-height\)\)/);
  assert.match(tabs, /scrollbar-width:\s*none\s*!important/, "selector overflow cannot add a scrollbar-height band");
});

test("edge plus glyphs retain matching centered native labels", () => {
  for (const id of ['#vitrina-bookmarks-add-page', '#vitrina-bookmarks-add-row']) {
    const label = declarations(id + ' > .toolbarbutton-text');
    assert.match(label, /font-size:\s*18px\s*!important/);
    assert.match(label, /line-height:\s*1\s*!important/);
    const button = declarations(id) + (id === '#vitrina-bookmarks-add-page' ? declarations('#vitrina-bookmarks-page-actions > toolbarbutton') : "");
    assert.match(button, /align-items:\s*center\s*!important/);
    assert.match(button, /justify-content:\s*center\s*!important/);
  }
});

test("bookmark surface adds only a dark subtle hatch behind native cells", () => {
  const surface = declarations('#PersonalToolbar:has(#PlacesToolbarItems[data-vitrina-bookmark-rows="true"])');
  assert.match(surface, /background-image:\s*repeating-linear-gradient\(/);
  assert.match(surface, /background-color:\s*#202022\s*!important/);
  assert.match(surface, /rgb\(255 255 255 \/ 2%\)/);
  assert.match(surface, /height:\s*auto\s*!important/);
  assert.match(surface, /max-height:\s*none\s*!important/);
  assert.equal(declarationValue(surface,'position'),'relative','outer toolbar anchors overlays without changing normal flow');
  assert.doesNotMatch(surface, /(?:^|;)\s*(?:filter|opacity|transform|margin|border|width):/,
    "shared toolbar sizing must not recolor icons or alter native cell and hit geometry");
  assert.match(surface, /padding:\s*0 var\(--vitrina-bookmark-inline-padding\)\s*!important/);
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

test("bookmark overflow range overlays the last row without adding toolbar height", () => {
  const grid = declarations('#PlacesToolbar > #PlacesToolbarItems[data-vitrina-bookmark-rows="true"]');
  assert.match(grid, /scrollbar-width:\s*none\s*!important/, "hide only the native host's unstyleable anonymous bar");
  assert.match(grid, /-moz-window-dragging:\s*no-drag\s*!important/);
  const space = declarations('#PlacesToolbar:has(> #vitrina-bookmarks-scroll:not([hidden]))');
  assert.doesNotMatch(space, /padding-bottom:/, "overflow must not add height");
  const scrollbar = declarations('#vitrina-bookmarks-scroll');
  assert.match(scrollbar, /top:\s*calc\(var\(--vitrina-scroll-top\)\s*-\s*6px\)/);
  assert.match(scrollbar, /height:\s*6px\s*!important/);
  assert.match(scrollbar, /z-index:\s*3\s*!important/, "the range must remain above hovered bookmark hit boxes");
  assert.match(scrollbar, /-moz-window-dragging:\s*no-drag\s*!important/);
  assert.match(declarations('#vitrina-bookmarks-scroll[hidden]'), /display:\s*none\s*!important/);
  const thumb = declarations('#vitrina-bookmarks-scroll::-moz-range-thumb');
  assert.match(thumb, /border-radius:\s*4px\s*!important/);
  assert.match(thumb, /background:\s*rgb\(255 255 255 \/ 24%\)\s*!important/);
  assert.doesNotMatch(css, /scrollbar\[orient=/, "USER_SHEET rules cannot style native anonymous scrollbar parts");
});

test("hover text is an absolute cursor-transparent overlay and never expands icon cells", () => {
  const base = declarations('#PlacesToolbarItems[data-vitrina-bookmark-rows="true"] > .bookmark-item > .toolbarbutton-text');
  assert.match(base, /position:\s*absolute\s*!important/);
  assert.match(base, /pointer-events:\s*none\s*!important/);
  assert.match(base, /opacity:\s*0\s*!important/);
  assert.match(base, /max-width:\s*min\(var\(--vitrina-bookmark-label-reserve,\s*0px\),\s*var\(--vitrina-bookmark-label-width,\s*160px\)\)\s*!important/);
  const reserve = declarations('#PlacesToolbarItems[data-vitrina-bookmark-rows="true"] > .bookmark-item::before');
  assert.match(reserve, /width:\s*var\(--vitrina-bookmark-label-reserve,\s*0px\)\s*!important/);
  assert.match(reserve, /position:\s*absolute\s*!important/);
  assert.match(reserve, /pointer-events:\s*none\s*!important/);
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

test("edge plus controls preserve square native hit targets beneath pointer-transparent rounded paint", () => {
  const surface = declarations('#PersonalToolbar:has(#PlacesToolbarItems[data-vitrina-bookmark-rows="true"])');
  assert.match(surface, /--vitrina-bookmark-control-width:\s*24px\s*;/);
  for (const id of ['#vitrina-bookmarks-add-page', '#vitrina-bookmarks-add-row']) {
    const plus = declarations(id) + (id === '#vitrina-bookmarks-add-page' ? declarations('#vitrina-bookmarks-page-actions > toolbarbutton') : "");
    assert.match(plus, /position:\s*absolute\s*!important/);
    assert.match(plus, /width:\s*var\(--vitrina-bookmark-control-width\)\s*!important/);
    assert.match(plus, /height:\s*var\(--vitrina-bookmark-control-width\)\s*!important/);
    assert.match(plus, /box-sizing:\s*border-box\s*!important/);
    assert.match(plus, /margin:\s*0\s*!important/);
    assert.match(plus, /padding:\s*0\s*!important/);
    assert.doesNotMatch(plus, /(?:rotate|scale|translateY)\(/, "edge reveal moves the square horizontally without rotating or resizing it");
    const shape = declarations(id + '::before');
    assert.match(shape, /content:\s*[\"']\s*[\"']\s*!important/);
    assert.match(shape, /position:\s*absolute\s*!important/);
    assert.match(shape, /inset:\s*0\s*!important/);
    assert.match(shape, /pointer-events:\s*none\s*!important/);
    assert.match(shape, /clip-path:\s*none\s*!important/);
    assert.match(shape, /border-radius:\s*8px\s*!important/);
    assert.match(shape, /transform:\s*none\s*!important/);
    const text = declarations(id + ' > .toolbarbutton-text');
    assert.match(text, /position:\s*relative\s*!important/);
    assert.match(text, /z-index:\s*1\s*!important/);
    assert.doesNotMatch(text, /transform:/);
    assert.match(text, /font-size:\s*18px\s*!important/);
    assert.match(text, /top:\s*-1px\s*!important/, "optical glyph alignment must not move the input slot");
    const hover = declarations(id + ':hover:not([disabled="true"])::before');
    assert.match(hover, /background:\s*var\(--vitrina-bookmark-hover-background/);
    assert.match(hover, /box-shadow:\s*var\(--vitrina-bookmark-hover-shadow/);
  }
  const rowPlus = declarations('#vitrina-bookmarks-add-row');
  assert.match(rowPlus, /max-width:\s*var\(--vitrina-bookmark-control-width\)\s*!important/);
  assert.match(rowPlus, /max-height:\s*var\(--vitrina-bookmark-control-width\)\s*!important/);
  assert.match(rowPlus, /aspect-ratio:\s*1\s*\/\s*1\s*!important/);
});

test("row minus is a compact square control with the existing hover surface", () => {
  const minus = declarations('#vitrina-bookmarks-row-controls > .vitrina-bookmarks-remove-row');
  assert.match(minus, /width:\s*var\(--vitrina-bookmark-control-width\)\s*!important/);
  assert.match(minus, /height:\s*var\(--vitrina-bookmark-control-width\)\s*!important/);
  assert.match(minus, /aspect-ratio:\s*1\s*\/\s*1\s*!important/);
  const hover = declarations('#vitrina-bookmarks-row-controls > .vitrina-bookmarks-remove-row:hover:not([disabled="true"])');
  assert.match(hover, /background:\s*var\(--toolbarbutton-hover-background/);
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

test("Other Bookmarks retains its native normal-flow icon slot", () => {
  const other = declarations('#PlacesToolbar:has(> #PlacesToolbarItems[data-vitrina-bookmark-rows="true"]) > #OtherBookmarks');
  assert.match(other, /position:\s*static\s*!important/);
  assert.match(other, /flex:\s*0 0 var\(--vitrina-bookmark-cell-width\)/);
  assert.match(css, /\[data-vitrina-drop-row\][\s\S]*background-position/);
});
