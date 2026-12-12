/* Native bookmark rows and pages. Load with Services.scriptloader.loadSubScript into a
 * scope containing Services and console; the browser chrome globals are read
 * from win. The parent owns themes/bookmarks.css as a per-window USER_SHEET.
 *
 * API: VitrinaBookmarks.setup(win) -> idempotent cleanup function. Call after
 * #PlacesToolbarItems exists; calling again for that window returns the same
 * cleanup. VitrinaBookmarks.getState(win) -> detached snapshot or null.
 *
 * Profile preference: extensions.vitrina.bookmarks.rows stores JSON:
 * { version: 2, rowCount: 2, rows: { "bookmarkGUID": zeroBasedRow },
 *   columns: { "bookmarkGUID": zeroBasedColumn }, pageCount: 1, activePage: 0,
 *   pages: { "bookmarkGUID": zeroBasedPage } }.
 * Legacy version 1 and optional columns remain readable without a setup write.
 * Valid bookmark GUIDs are exactly 12 URL-safe characters. Rows are bounded
 * to 1..12, with two rows by default. Missing GUIDs belong to row zero; positions are never identities.
 * Unmapped GUIDs belong to page zero. Rows are shared across all pages.
 * Layout and cross-row/cross-page local moves never create folders or reorder Places.
 * Same-row rearrangement and incoming/copy transfers use native transactions.
 */
"use strict";
var VitrinaBookmarks = (() => {
  const windows = new WeakMap();
  let pendingNativeTransfers = 0;
  const PREF = "extensions.vitrina.bookmarks.rows";
  const MIN_ROWS = 1, DEFAULT_ROWS = 2, MAX_ROWS = 12, MAX_PAGES = 12, MAX_ENTRIES = 10000, MAX_COLUMNS = 20000;
  const isGuid = guid => typeof guid === "string" && /^[A-Za-z0-9_-]{12}$/.test(guid);
  function toRoman(number) {
    if (number === 8) return "IIX";
    const numerals = [[50, "L"], [40, "XL"], [10, "X"], [9, "IX"], [5, "V"], [4, "IV"], [1, "I"]];
    let result = "";
    for (const [value, numeral] of numerals) {
      while (number >= value) { result += numeral; number -= value; }
    }
    return result;
  }
  function readState() {
    const state = { version: 2, rowCount: DEFAULT_ROWS, rows: Object.create(null), columns: Object.create(null), pageCount: 1, activePage: 0, pages: Object.create(null) };
    try {
      const raw = Services.prefs.getStringPref(PREF, "");
      if (raw.length > 1024 * 1024) return state;
      const value = JSON.parse(raw);
      if (!value || ![1, 2].includes(value.version)) return state;
      if (value.version === 2) {
        if (Number.isInteger(value.pageCount)) state.pageCount = Math.max(1, Math.min(MAX_PAGES, value.pageCount));
        if (Number.isInteger(value.activePage)) state.activePage = Math.max(0, Math.min(state.pageCount - 1, value.activePage));
        if (value.pages && typeof value.pages === "object" && !Array.isArray(value.pages)) {
          for (const [guid, page] of Object.entries(value.pages)) {
            if (isGuid(guid) && Number.isInteger(page)) state.pages[guid] = Math.max(0, Math.min(state.pageCount - 1, page));
          }
        }
      }
      if (Number.isInteger(value.rowCount)) state.rowCount = Math.max(MIN_ROWS, Math.min(MAX_ROWS, value.rowCount));
      if (value.rows && typeof value.rows === "object" && !Array.isArray(value.rows)) {
        for (const [guid, row] of Object.entries(value.rows)) {
          if (isGuid(guid) && Number.isInteger(row)) state.rows[guid] = Math.max(0, Math.min(state.rowCount - 1, row));
        }
      }
      if (value.columns && typeof value.columns === "object" && !Array.isArray(value.columns)) {
        for (const [guid, column] of Object.entries(value.columns)) {
          if (isGuid(guid) && Number.isInteger(column) && column >= 0 && column < MAX_COLUMNS) state.columns[guid] = column;
        }
      }
    } catch { /* Missing or invalid data uses safe defaults without rewriting it. */ }
    return state;
  }
  function writeState(state) {
    const raw = Services.prefs.getStringPref(PREF, "");
    let overflow = false;
    try {
      const previous = raw.length <= 1024 * 1024 ? JSON.parse(raw) : null;
      overflow = previous?.version === 2 && Number.isInteger(previous.pageCount) && previous.pageCount > MAX_PAGES;
    } catch { /* Invalid preferences have no valid overflow layout to preserve. */ }
    // The new cap merges old pages into XII. Keep the exact original before
    // that first write; failure to save recovery must leave the source intact.
    const backup = PREF + ".beforePageLimit12";
    if (overflow && !Services.prefs.prefHasUserValue(backup)) Services.prefs.setStringPref(backup, raw);
    Services.prefs.setStringPref(PREF, JSON.stringify(state));
  }
  function setup(win) {
    if (windows.has(win)) return windows.get(win).cleanup;
    const doc = win.document;
    const items = doc.getElementById("PlacesToolbarItems");
    if (!items) return () => {};
    const toolbar = doc.getElementById("PersonalToolbar");
    let state = readState(), disposed = false, timer = null, pendingBuild = null;
    let pagePointerCommand = false, pagePointerTimer = null;
    const savedStyles = new Map();
    function style(item, key, value, priority = "") {
      if (!savedStyles.has(item)) savedStyles.set(item, new Map());
      const saved = savedStyles.get(item);
      if (!saved.has(key)) saved.set(key, [item.style.getPropertyValue(key), item.style.getPropertyPriority(key)]);
      if (item.style.getPropertyValue(key) !== value || item.style.getPropertyPriority(key) !== priority) item.style.setProperty(key, value, priority);
    }
    function labelReserve(item) {
      const label = item.getAttribute("label") || item._placesNode?.title || "";
      if (!label) return 0;
      const text = item.querySelector?.(".toolbarbutton-text");
      let width = 0;
      if (text?.getBoundingClientRect) width = text.scrollWidth || text.getBoundingClientRect().width;
      if (!(width > 0)) width = [...label].length * 8;
      return Math.ceil(Math.max(width, 0));
    }
    function schedule() {
      if (disposed || timer !== null) return;
      timer = win.setTimeout(() => { timer = null; render(); }, 0);
    }
    const pages = doc.createXULElement("hbox");
    pages.id = "vitrina-bookmarks-pages";
    pages.setAttribute("role", "group");
    pages.setAttribute("aria-label", "Bookmark pages");
    items.parentNode.insertBefore(pages, items);
    const pageTabs = doc.createXULElement("vbox");
    pageTabs.id = "vitrina-bookmarks-page-tabs";
    pageTabs.setAttribute("role", "tablist");
    pages.appendChild(pageTabs);
    const pageActions = doc.createXULElement("vbox");
    pageActions.id = "vitrina-bookmarks-page-actions";
    pageActions.setAttribute("role", "group");
    toolbar.appendChild(pageActions);
    const pageButtons = [];
    function pageControl(id, label, tooltip, command, parent = pageActions) {
      const button = doc.createXULElement("toolbarbutton");
      button.id = id;
      button.setAttribute("label", label);
      button.setAttribute("tooltiptext", tooltip);
      button.setAttribute("aria-label", tooltip);
      button.addEventListener("command", command);
      parent.appendChild(button);
      return { button, command };
    }
    const pagePlus = pageControl("vitrina-bookmarks-add-page", "+", "Add empty bookmark page", addPage);
    const pageMenu = doc.createXULElement("menupopup");
    pageMenu.id = "vitrina-bookmarks-page-menu";
    (doc.getElementById("mainPopupSet") || doc.documentElement).appendChild(pageMenu);
    let contextPage = null;
    const pageMinus = { button: doc.createXULElement("menuitem"), command: () => {
      const page = contextPage;
      contextPage = null;
      pageMenu.hidePopup?.();
      removePage(page);
    } };
    pageMinus.button.id = "vitrina-bookmarks-remove-page";
    pageMinus.button.setAttribute("label", "Remove empty bookmark page");
    pageMinus.button.addEventListener("command", pageMinus.command);
    pageMenu.appendChild(pageMinus.button);
    function showPageMenu(event) {
      if (event.target !== pageMenu) return;
      const page = pageTarget({ target: pageMenu.triggerNode });
      if (page < 0) { event.preventDefault(); return; }
      contextPage = page;
      state = readState();
      const occupied = occupiedPages();
      pageMinus.button.hidden = false;
      pageMinus.button.disabled = !occupied || state.pageCount <= 1 || occupied.has(page);
    }
    function hidePageMenu() { contextPage = null; renderPages(); }
    pageMenu.addEventListener("popupshowing", showPageMenu);
    pageMenu.addEventListener("popuphidden", hidePageMenu);
    function removePage(page) {
      if (disposed || pendingNativeTransfers) return;
      state = readState();
      const occupied = occupiedPages();
      if (!occupied || state.pageCount <= 1 || !Number.isInteger(page) || page < 0 || page >= state.pageCount || occupied.has(page)) return;
      for (const [guid, assigned] of Object.entries(state.pages)) {
        if (assigned === page) { delete state.pages[guid]; delete state.rows[guid]; delete state.columns[guid]; }
        else if (assigned > page) state.pages[guid]--;
      }
      state.pageCount--;
      state.activePage = Math.min(state.activePage - (state.activePage > page ? 1 : 0), state.pageCount - 1);
      savePageSelection();
    }
    function addPage() {
      if (disposed) return;
      state = readState();
      if (state.pageCount >= MAX_PAGES) return;
      state.activePage = state.pageCount++;
      savePageSelection();
    }
    function selectPage(page, restoreFocus = false) {
      if (disposed) return;
      state = readState();
      if (page < 0 || page >= state.pageCount || page === state.activePage) return;
      state.activePage = page;
      savePageSelection(restoreFocus);
    }
    function savePageSelection(restoreFocus = false) {
      clearPageHover();
      cancelFolderPress(); clearQueuedFolderPopup(); clearDrag();
      const view = getView();
      view?._clearOverFolder?.();
      if (view?._dropIndicator) view._dropIndicator.collapsed = true;
      const menu = view?._openedMenuButton;
      if (menu?.open) menu.menupopup.hidePopup();
      let focusedItem = doc.activeElement;
      while (focusedItem && focusedItem.parentNode !== items) focusedItem = focusedItem.parentNode;
      const moveFocus = restoreFocus && focusedItem?._placesNode && (state.pages[guidOf(focusedItem)] || 0) !== state.activePage;
      writeState(state);
      render();
      if (moveFocus) win.ToolbarKeyboardNavigator?._focusButton?.(pageButtons[state.activePage]?.button);
    }
    function renderPages() {
      while (pageButtons.length < state.pageCount) {
        const page = pageButtons.length;
        const numeral = toRoman(page + 1);
        const entry = pageControl(`vitrina-bookmarks-page-${page}`, numeral, `Bookmark page ${numeral}`, () => {
          const restoreFocus = !pagePointerCommand;
          pagePointerCommand = false;
          if (pagePointerTimer !== null) win.clearTimeout(pagePointerTimer);
          pagePointerTimer = null;
          selectPage(page, restoreFocus);
        }, pageTabs);
        entry.button.setAttribute("context", pageMenu.id);
        pageTabs.appendChild(entry.button);
        pageButtons.push(entry);
      }
      while (pageButtons.length > state.pageCount) {
        const { button, command } = pageButtons.pop();
        button.removeEventListener("command", command); button.remove();
      }
      style(pages, "--vitrina-bookmark-rows", String(state.rowCount));
      pageButtons.forEach(({ button }, page) => {
        button.setAttribute("aria-pressed", String(page === state.activePage));
        button.setAttribute("data-active", String(page === state.activePage));
      });
      pagePlus.button.disabled = state.pageCount >= MAX_PAGES;
      const occupied = occupiedPages();
      if (contextPage === null) pageMinus.button.hidden = !occupied || state.pageCount <= 1 || occupied.has(state.activePage);
    }
    const plus = doc.createXULElement("toolbarbutton");
    plus.id = "vitrina-bookmarks-add-row";
    plus.setAttribute("label", "+");
    plus.setAttribute("tooltiptext", "Add bookmark row");
    plus.setAttribute("aria-label", "Add bookmark row");
    toolbar.appendChild(plus);
    const controls = doc.createXULElement("vbox");
    controls.id = "vitrina-bookmarks-row-controls";
    items.parentNode.appendChild(controls);
    const minuses = Array.from({ length: MAX_ROWS }, (_, row) => {
      const button = doc.createXULElement("toolbarbutton");
      button.id = `vitrina-bookmarks-remove-row-${row}`;
      button.setAttribute("class", "vitrina-bookmarks-remove-row");
      button.setAttribute("label", "−");
      button.setAttribute("tooltiptext", "Remove empty bookmark row");
      button.setAttribute("aria-label", `Remove empty bookmark row ${row + 1}`);
      button.style.setProperty("grid-row", String(row + 1));
      button.hidden = true;
      const command = () => removeRow(row);
      button.addEventListener("command", command);
      controls.appendChild(button);
      return { button, command };
    });
    function occupiedRows(page = null) {
      // Use the full Places result, not its lazily constructed visible prefix.
      const root = getView()?._resultNode;
      if (!root) return null;
      const occupied = new Set();
      for (let i = 0; i < root.childCount; i++) {
        const guid = root.getChild(i).bookmarkGuid;
        if (page === null || (state.pages[guid] || 0) === page) occupied.add(state.rows[guid] || 0);
      }
      return occupied;
    }
    function occupiedPages() {
      const root = getView()?._resultNode;
      if (!root) return null;
      const occupied = new Set();
      for (let i = 0; i < root.childCount; i++) occupied.add(state.pages[root.getChild(i).bookmarkGuid] || 0);
      return occupied;
    }
    function removeRow(row) {
      if (disposed || pendingNativeTransfers) return;
      state = readState();
      const occupied = occupiedRows();
      if (!occupied || state.rowCount <= MIN_ROWS || row >= state.rowCount || occupied.has(row)) return;
      for (const [guid, assigned] of Object.entries(state.rows)) {
        if (assigned === row) { delete state.rows[guid]; delete state.columns[guid]; }
        else if (assigned > row) state.rows[guid]--;
      }
      state.rowCount--;
      writeState(state);
      render();
    }
    function render() {
      if (disposed) return;
      completeNativeItems();
      if (items.getAttribute("data-vitrina-bookmark-rows") !== "true") items.setAttribute("data-vitrina-bookmark-rows", "true");
      style(items, "--vitrina-bookmark-rows", String(state.rowCount));
      style(controls, "--vitrina-bookmark-rows", String(state.rowCount));
      style(plus, "--vitrina-bookmark-rows", String(state.rowCount));
      const cells = layout();
      for (const item of items.children) {
        if (!item._placesNode) continue;
        const cell = cells.get(guidOf(item));
        style(item, "--vitrina-bookmark-label-reserve", `${labelReserve(item)}px`);
        const inactive = (state.pages[guidOf(item)] || 0) !== state.activePage;
        if (inactive) {
          if (!item.hasAttribute("data-vitrina-bookmark-inactive")) item.setAttribute("data-vitrina-bookmark-inactive", "true");
        } else if (item.hasAttribute("data-vitrina-bookmark-inactive")) item.removeAttribute("data-vitrina-bookmark-inactive");
        style(item, "display", inactive ? "none" : item.localName === "toolbarseparator" ? "block" : "flex", "important");
        if (!cell) continue;
        const { row, column } = cell;
        style(item, "grid-row", String(row + 1), "important");
        style(item, "grid-column", String(column + 1), "important");
        // Native Places overflow assumes one row and strips icons past its edge.
        style(item, "visibility", "visible", "important");
        const icon = item._placesNode.icon;
        if (icon && item.getAttribute("image") !== icon) item.setAttribute("image", icon);
      }
      plus.disabled = state.rowCount >= MAX_ROWS;
      renderPages();
      const occupied = occupiedRows();
      const activeOccupied = occupiedRows(state.activePage);
      minuses.forEach(({ button }, row) => {
        button.hidden = !occupied || state.rowCount <= MIN_ROWS || row >= state.rowCount || activeOccupied.has(row);
        button.disabled = !!occupied?.has(row);
        const tooltip = button.disabled ? "This row contains bookmarks on another bookmark page" : "Remove empty bookmark row";
        if (button.getAttribute("tooltiptext") !== tooltip) button.setAttribute("tooltiptext", tooltip);
      });
      syncScroll();
    }
    function addRow() {
      if (state.rowCount >= MAX_ROWS) return;
      state = readState();
      state.rowCount++;
      writeState(state);
      render();
    }
    const places = doc.getElementById("PlacesToolbar");
    function clearPlusProximity() {
      pagePlus.button.removeAttribute("data-near");
      plus.removeAttribute("data-near");
    }
    function plusProximity(event) {
      const rect = toolbar.getBoundingClientRect();
      const distance = parseFloat(win.getComputedStyle(toolbar).getPropertyValue("--vitrina-bookmark-reveal-distance"));
      if (!(distance > 0)) { clearPlusProximity(); return; }
      const within = event.clientY >= rect.top && event.clientY <= rect.bottom;
      for (const [button, near] of [[pagePlus.button, within && event.clientX >= rect.left && event.clientX <= rect.left + distance],
        [plus, within && event.clientX <= rect.right && event.clientX >= rect.right - distance]]) {
        if (near) button.setAttribute("data-near", "true");
        else button.removeAttribute("data-near");
      }
    }
    toolbar.addEventListener("mousemove", plusProximity);
    toolbar.addEventListener("mouseleave", clearPlusProximity);
    // Native anonymous scrollbar parts reject USER_SHEET rules. Keep the real
    // Places scroll host and expose a separately styled, accessible range.
    const scroll = doc.createElementNS("http://www.w3.org/1999/xhtml", "input");
    scroll.id = "vitrina-bookmarks-scroll";
    scroll.type = "range";
    scroll.min = "0";
    scroll.max = "0";
    scroll.step = "any";
    scroll.value = "0";
    scroll.hidden = true;
    scroll.setAttribute("aria-label", "Scroll bookmarks horizontally");
    scroll.setAttribute("aria-controls", items.id);
    places.appendChild(scroll);
    function syncScroll() {
      if (disposed) return;
      const width = items.clientWidth || 0;
      const extent = Math.max(0, (items.scrollWidth || 0) - width);
      const rtl = win.getComputedStyle(items).direction === "rtl";
      const value = Math.max(0, Math.min(extent, (items.scrollLeft || 0) * (rtl ? -1 : 1)));
      scroll.max = String(extent);
      scroll.value = String(value);
      const hidden = !width || extent <= 1;
      if (scroll.hidden !== hidden) scroll.hidden = hidden;
      if (hidden) return;
      const grid = items.getBoundingClientRect(), parent = places.getBoundingClientRect();
      style(scroll, "--vitrina-scroll-left", `${grid.left - parent.left}px`);
      style(scroll, "--vitrina-scroll-top", `${grid.bottom - parent.top}px`);
      style(scroll, "--vitrina-scroll-width", `${grid.width}px`);
      style(scroll, "--vitrina-scroll-thumb-width", `${Math.min(width, Math.max(28, width * width / (width + extent)))}px`);
      style(scroll, "direction", rtl ? "rtl" : "ltr");
    }
    function scrollInput() {
      if (disposed) return;
      const rtl = win.getComputedStyle(items).direction === "rtl";
      items.scrollLeft = Number(scroll.value) * (rtl ? -1 : 1);
    }
    scroll.addEventListener("input", scrollInput);
    items.addEventListener("scroll", syncScroll);
    const scrollResize = win.ResizeObserver ? new win.ResizeObserver(syncScroll) : null;
    scrollResize?.observe(items);
    const getView = () => doc.getElementById("personal-bookmarks")?._placesView || places?._placesView;
    const guidOf = item => item?._placesNode?.bookmarkGuid;
    function nativeGuids() {
      const root = getView()?._resultNode;
      if (!root) return [...items.children].map(guidOf).filter(isGuid);
      return Array.from({ length: root.childCount }, (_, i) => root.getChild(i).bookmarkGuid).filter(isGuid);
    }
    function layout(page = state.activePage) {
      const guids = nativeGuids().filter(guid => (state.pages[guid] || 0) === page), cells = new Map(), occupied = Array.from({ length: state.rowCount }, () => new Set());
      const reserve = (guid, column) => {
        const row = state.rows[guid] || 0;
        if (occupied[row].has(column)) return;
        occupied[row].add(column); cells.set(guid, { row, column });
      };
      // Explicit positions win over legacy packed items. Duplicate/corrupt cells
      // fall back deterministically without overwriting the stored preference.
      for (const guid of guids) if (Number.isInteger(state.columns[guid])) reserve(guid, state.columns[guid]);
      const next = Array(state.rowCount).fill(0);
      for (const guid of guids) if (!cells.has(guid)) {
        const row = state.rows[guid] || 0;
        while (occupied[row].has(next[row])) next[row]++;
        reserve(guid, next[row]++);
      }
      return cells;
    }
    function completeNativeItems() {
      const view = getView();
      if (pendingBuild || !view?._resultNode || view._rootElt !== items || items.children.length === view._resultNode.childCount) return;
      // Firefox intentionally builds a one-row prefix. Ask its own factory for
      // the remaining real buttons, after its asynchronous rebuild settles.
      pendingBuild = Promise.resolve(view.promiseRebuilt?.()).then(() => {
        if (disposed || getView() !== view || !view._resultNode || view._rootElt !== items) return;
        const existing = new Set([...items.children].map(guidOf));
        for (let i = 0; i < view._resultNode.childCount; ++i) {
          const node = view._resultNode.getChild(i);
          if (!existing.has(node.bookmarkGuid)) view._insertNewItem(node, items, items.children[i] || null);
        }
        render();
      }).catch(error => console.error("[Vitrina] Bookmark toolbar build failed:", error))
        .finally(() => { pendingBuild = null; });
    }
    function hitTest(event) {
      const rect = items.getBoundingClientRect();
      const { clientX: x, clientY: y } = event;
      if (x < rect.left || x >= rect.right || y < rect.top || y >= rect.bottom || !rect.width || !rect.height) return null;
      // Popups can geometrically overlap the grid but are separate native views.
      let target = event.originalTarget || event.target;
      for (let node = target; node && node !== items; node = node.parentNode) {
        if (node.localName === "menupopup" || node === plus) return null;
      }
      const computed = win.getComputedStyle(items);
      const rowHeight = parseFloat(computed.getPropertyValue("--vitrina-bookmark-row-height")) || rect.height / state.rowCount;
      const row = Math.floor((y - rect.top + (items.scrollTop || 0)) / rowHeight);
      if (row < 0 || row >= state.rowCount) return null;
      const rtl = computed.direction === "rtl";
      const cellWidth = parseFloat(computed.getPropertyValue("--vitrina-bookmark-cell-width"));
      if (!(cellWidth > 0)) return null;
      const inline = rtl ? rect.right - x - (items.scrollLeft || 0) : x - rect.left + (items.scrollLeft || 0);
      const column = Math.floor(inline / cellWidth);
      if (column < 0 || column >= MAX_COLUMNS) return null;
      const cells = layout(), order = nativeGuids();
      const rowCells = [...cells].filter(([, cell]) => cell.row === row).sort((a, b) => a[1].column - b[1].column);
      const occupied = rowCells.find(([, cell]) => cell.column === column);
      const anchorGuid = occupied?.[0];
      const after = !!occupied && inline / cellWidth - column >= .5;
      const mode = occupied ? "insert" : "cell";
      const boundary = occupied ? column + Number(after) : column;
      let index = -1, folder = null;
      if (occupied) {
        index = order.indexOf(anchorGuid) + Number(after);
        const item = [...items.children].find(item => guidOf(item) === anchorGuid);
        const r = item?.getBoundingClientRect();
        if (r && win.PlacesUtils.nodeIsFolderOrShortcut(item._placesNode) && !win.PlacesUIUtils.isFolderReadOnly(item._placesNode) && x > r.left + r.width * .25 && x < r.right - r.width * .25) folder = item;
      } else {
        const next = rowCells.find(([, cell]) => cell.column > column);
        if (next) index = order.indexOf(next[0]);
        else if (rowCells.length) index = order.indexOf(rowCells.at(-1)[0]) + 1;
      }
      return { page: state.activePage, row, column: boundary, index, folder, mode, anchorGuid, after };
    }
    function insertionPoint(hit) {
      return new win.PlacesInsertionPoint({ parentGuid: win.PlacesUtils.bookmarks.toolbarGuid, index: hit.index, orientation: -1 });
    }
    function accept(event, hit) {
      const helper = win.PlacesControllerDragHelper;
      const dt = event.dataTransfer;
      if (!helper || !getView() || !dt || !(dt.mozItemCount > 0) || dt.mozItemCount > MAX_ENTRIES) return false;
      helper.currentDropTarget = items;
      return helper.canDrop(insertionPoint(hit), dt);
    }
    function consume(event) { event.preventDefault(); event.stopImmediatePropagation(); }
    let hoverPage = null, hoverPageTimer = null;
    function clearPageHover() {
      if (hoverPageTimer !== null) win.clearTimeout(hoverPageTimer);
      hoverPage = hoverPageTimer = null;
    }
    function pageTarget(event) {
      let target = event.originalTarget || event.target;
      while (target && target !== pages) {
        const page = pageButtons.findIndex(entry => entry.button === target);
        if (page >= 0) return page;
        target = target.parentNode;
      }
      return -1;
    }
    function pageClick(event) {
      if (pageTarget(event) < 0) return;
      pagePointerCommand = true;
      if (pagePointerTimer !== null) win.clearTimeout(pagePointerTimer);
      pagePointerTimer = win.setTimeout(() => { pagePointerTimer = null; pagePointerCommand = false; }, 0);
    }
    function wheelPage(event) {
      // Folder popups are native scrollable views even when owned by this bar.
      for (let node = event.originalTarget || event.target; node && node !== toolbar; node = node.parentNode) {
        if (node.localName === "menupopup") return;
      }
      const deltaY = Number(event.deltaY), deltaX = Number(event.deltaX);
      if (!Number.isFinite(deltaY) || !Number.isFinite(deltaX) || !deltaY || Math.abs(deltaY) <= Math.abs(deltaX)) return;
      state = readState();
      if (state.pageCount <= 1) return;
      consume(event);
      const page = Math.max(0, Math.min(state.pageCount - 1, state.activePage + (deltaY > 0 ? 1 : -1)));
      if (page !== state.activePage) selectPage(page, false);
    }
    function dragleave(event) {
      clearDrag();
      const page = pageTarget(event);
      if (page < 0 || !pageButtons[page].button.contains(event.relatedTarget)) clearPageHover();
    }
    function dragend() { clearPageHover(); clearDrag(); }
    function dragover(event) {
      clearDrag();
      const page = pageTarget(event);
      if (page >= 0) {
        try {
          if (!accept(event, { index: -1 })) { clearPageHover(); return; }
          getView()._clearOverFolder?.();
          consume(event);
          if (page === state.activePage) { clearPageHover(); return; }
          if (hoverPage !== page) {
            clearPageHover(); hoverPage = page;
            hoverPageTimer = win.setTimeout(() => {
              hoverPageTimer = null; hoverPage = null;
              selectPage(page, false);
            }, 400);
          }
        } catch (error) { clearPageHover(); console.error("[Vitrina] Bookmark page drag rejected:", error); }
        return;
      }
      clearPageHover();
      const hit = hitTest(event);
      if (!hit || hit.folder) return;
      try {
        if (accept(event, hit)) {
          getView()._clearOverFolder?.();
          if (getView()._dropIndicator) getView()._dropIndicator.collapsed = true;
          consume(event);
          items.setAttribute("data-vitrina-drop-row", String(hit.row));
          items.setAttribute("data-vitrina-drop-column", String(hit.column));
          items.setAttribute("data-vitrina-drop-mode", hit.mode);
          style(items, "--vitrina-bookmark-drop-row", String(hit.row));
          style(items, "--vitrina-bookmark-drop-column", String(hit.column));
        } else event.stopImmediatePropagation();
      } catch (error) { event.stopImmediatePropagation(); console.error("[Vitrina] Bookmark drag rejected:", error); }
    }
    function clearDrag() {
      items.removeAttribute("data-vitrina-drop-row");
      items.removeAttribute("data-vitrina-drop-column");
      items.removeAttribute("data-vitrina-drop-mode");
    }
    function assignRows(guids, hit, previousCells, previousGuids) {
      if (disposed) return;
      state = readState();
      if (hit.page >= state.pageCount) return;
      const row = Math.min(hit.row, state.rowCount - 1);
      let column = hit.column;
      const moving = [...new Set(guids.filter(isGuid))];
      if (!moving.length || column + moving.length > MAX_COLUMNS) return;
      // Newly created/copied GUIDs briefly default to page zero in Places. They
      // have no presentation source whose temporary packing should be saved.
      const sourcePages = new Set(moving.filter(guid => previousGuids.has(guid))
        .map(guid => state.pages[guid] || 0).filter(page => page !== hit.page));
      for (const page of sourcePages) {
        for (const [guid, cell] of layout(page)) state.columns[guid] = cell.column;
      }
      const cells = layout(hit.page);
      // Native insertion can temporarily pack a new item into row zero before
      // transaction completion. Preserve previously painted legacy cells.
      for (const [guid, cell] of previousCells) {
        if (!Number.isInteger(state.columns[guid]) && cells.get(guid)?.row === cell.row) cells.set(guid, cell);
      }
      if (hit.mode === "insert" && moving.includes(hit.anchorGuid)) return;
      const slots = new Map([...cells].filter(([, cell]) => cell.row === row).map(([guid, cell]) => [cell.column, guid]));
      // Close only a same-row source's contiguous run. Sparse gaps and other
      // rows remain explicit positions, rather than being globally repacked.
      const sources = moving.slice().sort((a, b) => (cells.get(a)?.column || 0) - (cells.get(b)?.column || 0));
      for (const guid of sources) {
        const source = cells.get(guid);
        cells.delete(guid);
        if (source?.row !== row) continue;
        slots.delete(source.column);
        if (hit.mode !== "insert" || !previousCells.has(guid)) continue;
        let free = source.column;
        while (slots.has(free + 1)) {
          const shifted = slots.get(free + 1);
          slots.delete(free + 1); slots.set(free, shifted);
          cells.set(shifted, { row, column: free++ });
        }
      }
      if (hit.mode === "insert") {
        const anchor = cells.get(hit.anchorGuid);
        if (!anchor || anchor.row !== row) return;
        column = anchor.column + Number(hit.after);
      }
      // Insert a block and shift the colliding suffix in order, stopping at a
      // gap. Never send just the first occupant past its neighbors or wrap.
      let next = column + moving.length;
      for (const [guid, cell] of [...cells].filter(([, cell]) => cell.row === row && cell.column >= column).sort((a, b) => a[1].column - b[1].column)) {
        if (cell.column >= next) break;
        if (next >= MAX_COLUMNS) return;
        cells.set(guid, { row, column: next++ });
      }
      moving.forEach((guid, i) => cells.set(guid, { row, column: column + i }));
      for (const [guid, cell] of cells) {
        state.columns[guid] = cell.column;
        if (moving.includes(guid)) { state.rows[guid] = cell.row; state.pages[guid] = hit.page; }
      }
      writeState(state);
      render();
    }
    function drop(event) {
      clearPageHover();
      const hit = hitTest(event);
      if (!hit || hit.folder) return;
      event.stopImmediatePropagation();
      clearDrag();
      try {
        if (!accept(event, hit)) return;
        event.preventDefault();
        const previousCells = layout();
        const previousGuids = new Set(nativeGuids());
        const dt = event.dataTransfer, helper = win.PlacesControllerDragHelper;
        const nodes = [], duplicates = new Map();
        let internal = true;
        // Like native controller.js, read DataTransfer synchronously. It expires
        // when the drop event returns; never retain it across an await.
        for (let i = 0; i < dt.mozItemCount; ++i) {
          const flavor = helper.getMostRelevantFlavor(dt.mozTypesAt(i));
          if (!flavor) return;
          internal &&= flavor.startsWith("text/x-moz-place");
          const data = dt.mozGetDataAt(flavor, i);
          if (flavor === win.PlacesUtils.TYPE_X_MOZ_URL || flavor === win.PlacesUtils.TYPE_PLAINTEXT) {
            if (!duplicates.has(flavor)) duplicates.set(flavor, new Set());
            if (duplicates.get(flavor).has(data)) continue;
            duplicates.get(flavor).add(data);
          }
          if (flavor === "application/x-moz-tabbrowser-tab") {
            if (!win.XULElement.isInstance(data) || !data.documentGlobal.isChromeWindow) return;
            const tabs = data.localName === "tab" ? [data] : data.localName === "tab-split-view-wrapper" ? data.tabs : null;
            if (!tabs) return;
            for (const tab of tabs) nodes.push({ uri: tab.linkedBrowser.currentURI?.spec || "about:blank", title: tab.label, type: win.PlacesUtils.TYPE_X_MOZ_URL });
          } else nodes.push(...win.PlacesUtils.unwrapNodes(data, flavor).validNodes);
        }
        // Preserve controller.js security behavior when retaining transaction
        // GUIDs: reject mixed external bookmarklets, delegate a single one to
        // native onDrop for its confirmation dialog. Never execute dropped URLs.
        const hasBookmarklet = nodes.some(node => win.URL.parse(node.uri)?.protocol === "javascript:");
        if (!internal && hasBookmarklet) {
          if (nodes.length !== 1 || dt.mozItemCount !== 1) return;
          trackNativeTransfer(() => helper.onDrop(insertionPoint(hit), dt, {
            selectItems: guids => assignRows(guids, hit, previousCells, previousGuids),
          })).catch(error => console.error("[Vitrina] Bookmark drop failed:", error));
          return;
        }
        const guids = nodes.map(node => node.itemGuid);
        const localGuids = new Set(nativeGuids());
        const sameSession = nodes.every(node => node.instanceId === win.PlacesUtils.instanceId);
        if (internal && sameSession && dt.dropEffect === "move" && guids.length && guids.every(guid => localGuids.has(guid)) && guids.some(guid => (state.rows[guid] || 0) !== hit.row || (state.pages[guid] || 0) !== hit.page)) {
          assignRows(guids, hit, previousCells, previousGuids);
        } else {
          // Native onDrop() discards transaction GUIDs in Firefox 162. Use its
          // native transaction layer to retain exact created/copied identities.
          trackNativeTransfer(() => Promise.resolve(win.PlacesUIUtils.handleTransferItems(nodes, insertionPoint(hit), ["copy", "link"].includes(dt.dropEffect), getView()))
            .then(guids => { if (guids?.length) assignRows(guids, hit, previousCells, previousGuids); }))
            .catch(error => console.error("[Vitrina] Bookmark drop failed:", error));
        }
      } catch (error) { console.error("[Vitrina] Bookmark drop failed:", error); }
      finally { getView()?._cleanupDragDetails?.(); }
    }
    function trackNativeTransfer(start) {
      pendingNativeTransfers++;
      try {
        return Promise.resolve(start()).finally(() => { pendingNativeTransfers--; });
      } catch (error) {
        pendingNativeTransfers--;
        throw error;
      }
    }
    function suppressTooltip(event) {
      // bhTooltip inherits from PersonalToolbar: removing title/tooltiptext from
      // its buttons cannot suppress this shared native URL/title popup.
      if (event.target?.localName !== "tooltip") return;
      let node = event.target.triggerNode;
      while (node && node.parentNode !== items) {
        if (node.localName === "menupopup") return;
        node = node.parentNode;
      }
      if (node?._placesNode) event.preventDefault();
    }
    let folderPress = null, queuedFolderPopup = null, queuedPopupTimer = null;
    function clearQueuedFolderPopup() {
      queuedFolderPopup = null;
      if (queuedPopupTimer !== null) win.clearTimeout(queuedPopupTimer);
      queuedPopupTimer = null;
    }
    function folderTarget(event) {
      let node = event.target;
      while (node && node.parentNode !== items) {
        if (node.localName === "menupopup") return null;
        node = node.parentNode;
      }
      return node?._placesNode && node.getAttribute("type") === "menu" ? node : null;
    }
    function plainPrimary(event) {
      return event.button === 0 && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey;
    }
    function folderMouseDown(event) {
      folderPress = null;
      clearQueuedFolderPopup();
      const button = folderTarget(event);
      if (!button || !plainPrimary(event)) return;
      folderPress = { button, open: button.open };
      queuedFolderPopup = button.menupopup;
      // Never cancel mousedown: Gecko also uses it to start drag tracking.
      // Cancel only this folder's attempted popup until the completed click.
    }
    function deferFolderPopup(event) {
      const popup = event.originalTarget || event.target;
      if (folderPress?.button.menupopup !== popup && queuedFolderPopup !== popup) return;
      clearQueuedFolderPopup();
      event.preventDefault();
      // Native Places must not record a popup that this handler suppresses.
      event.stopPropagation();
    }
    function cancelFolderPress() {
      folderPress = null;
      // Native mousedown queues AsyncOpenMenu. A fast drag or aborted release
      // can finish first; reject that already-queued opening for one task only.
      if (queuedFolderPopup && queuedPopupTimer === null) queuedPopupTimer = win.setTimeout(clearQueuedFolderPopup, 0);
    }
    function folderKeyDown() { cancelFolderPress(); clearQueuedFolderPopup(); }
    function folderMouseUp(event) {
      if (folderTarget(event) !== folderPress?.button) cancelFolderPress();
    }
    function folderClick(event) {
      const press = folderPress;
      folderPress = null;
      if (!press || !plainPrimary(event) || folderTarget(event) !== press.button) return;
      clearQueuedFolderPopup();
      consume(event);
      press.button.open = !press.open;
    }
    function folderDragStart(event) {
      cancelFolderPress();
      const button = folderTarget(event), view = getView();
      if (!button || !view?._controller?.setDataTransfer) return;
      // Native Places treats vertical folder motion as open-instead-of-drag.
      // A multi-row grid needs that direction for real moves. Keep its native
      // serialization/controller, omitting only the one-row gesture heuristic.
      if (button.open) {
        button.menupopup.hidePopup();
        button.open = false;
      }
      view._draggedElt = button._placesNode;
      items.focus();
      view._controller.setDataTransfer(event);
      event.stopPropagation();
    }
    doc.addEventListener("popupshowing", suppressTooltip, true);
    doc.addEventListener("popupshowing", deferFolderPopup, true);
    toolbar.addEventListener("dragstart", folderDragStart, true);
    toolbar.addEventListener("mousedown", folderMouseDown, true);
    doc.addEventListener("mouseup", folderMouseUp, true);
    doc.addEventListener("keydown", folderKeyDown, true);
    const folderCancelEvents = ["pointercancel", "lostpointercapture", "dragend"];
    for (const type of folderCancelEvents) doc.addEventListener(type, cancelFolderPress, true);
    function onWindowBlur() { clearPageHover(); cancelFolderPress(); clearPlusProximity(); }
    win.addEventListener("blur", onWindowBlur);
    doc.addEventListener("click", folderClick, true);
    toolbar.addEventListener("dragover", dragover, true);
    toolbar.addEventListener("drop", drop, true);
    toolbar.addEventListener("dragleave", dragleave, true);
    toolbar.addEventListener("dragend", dragend, true);
    toolbar.addEventListener("wheel", wheelPage, true);
    pages.addEventListener("click", pageClick, true);
    doc.addEventListener("dragend", dragend, true);
    doc.addEventListener("drop", clearPageHover, true);
    plus.addEventListener("command", addRow);
    const prefObserver = { observe() {
      if (contextPage !== null) {
        contextPage = null;
        pageMenu.hidePopup?.();
      }
      state = readState(); schedule();
    } };
    Services.prefs.addObserver(PREF, prefObserver);
    // Mutation observers run at the microtask checkpoint before painting. Do
    // not defer this repair to a timer: native rebuild/overflow callbacks can
    // otherwise paint auto-placed buttons or stripped icons for one frame.
    const mutations = new win.MutationObserver(render);
    mutations.observe(items, { childList: true, subtree: true, attributes: true, attributeFilter: ["style", "image", "label"] });
    render();
    function cleanup() {
      if (disposed) return;
      disposed = true;
      toolbar.removeEventListener("mousemove", plusProximity);
      toolbar.removeEventListener("mouseleave", clearPlusProximity);
      mutations.disconnect();
      scrollResize?.disconnect();
      items.removeEventListener("scroll", syncScroll);
      scroll.removeEventListener("input", scrollInput);
      scroll.remove();
      doc.removeEventListener("popupshowing", suppressTooltip, true);
      doc.removeEventListener("popupshowing", deferFolderPopup, true);
      toolbar.removeEventListener("dragstart", folderDragStart, true);
      toolbar.removeEventListener("mousedown", folderMouseDown, true);
      doc.removeEventListener("mouseup", folderMouseUp, true);
      doc.removeEventListener("keydown", folderKeyDown, true);
      for (const type of folderCancelEvents) doc.removeEventListener(type, cancelFolderPress, true);
      win.removeEventListener("blur", onWindowBlur);
      doc.removeEventListener("click", folderClick, true);
      folderPress = null;
      clearQueuedFolderPopup();
      toolbar.removeEventListener("dragover", dragover, true);
      toolbar.removeEventListener("drop", drop, true);
      toolbar.removeEventListener("dragleave", dragleave, true);
      toolbar.removeEventListener("dragend", dragend, true);
      toolbar.removeEventListener("wheel", wheelPage, true);
      pages.removeEventListener("click", pageClick, true);
      if (pagePointerTimer !== null) win.clearTimeout(pagePointerTimer);
      pagePointerTimer = null; pagePointerCommand = false;
      doc.removeEventListener("dragend", dragend, true);
      doc.removeEventListener("drop", clearPageHover, true);
      dragend();
      Services.prefs.removeObserver(PREF, prefObserver);
      if (timer !== null) win.clearTimeout(timer);
      win.removeEventListener("unload", cleanup);
      plus.removeEventListener("command", addRow);
      plus.remove();
      pageMenu.removeEventListener("popupshowing", showPageMenu);
      pageMenu.removeEventListener("popuphidden", hidePageMenu);
      pageMenu.hidePopup?.();
      pageMenu.remove();
      for (const { button, command } of [...pageButtons, pagePlus, pageMinus]) button.removeEventListener("command", command);
      pageActions.remove();
      pages.remove();
      for (const item of items.children) item.removeAttribute("data-vitrina-bookmark-inactive");
      for (const { button, command } of minuses) button.removeEventListener("command", command);
      controls.remove();
      items.removeAttribute("data-vitrina-bookmark-rows");
      for (const [item, props] of savedStyles) {
        for (const [key, [value, priority]] of props) {
          if (value) item.style.setProperty(key, value, priority);
          else item.style.removeProperty(key);
        }
      }
      savedStyles.clear();
      if (!win.closed) getView()?.updateNodesVisibility?.();
      windows.delete(win);
    }
    win.addEventListener("unload", cleanup);
    windows.set(win, { get state() { return state; }, cleanup });
    return cleanup;
  }
  function getState(win) {
    const entry = windows.get(win);
    return entry ? JSON.parse(JSON.stringify(entry.state)) : null;
  }
  return { setup, getState };
})();
