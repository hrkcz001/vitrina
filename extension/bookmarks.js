/* Native bookmark rows. Load with Services.scriptloader.loadSubScript into a
 * scope containing Services and console; the browser chrome globals are read
 * from win. The parent owns themes/bookmarks.css as a per-window USER_SHEET.
 *
 * API: VitrinaBookmarks.setup(win) -> idempotent cleanup function. Call after
 * #PlacesToolbarItems exists; calling again for that window returns the same
 * cleanup. VitrinaBookmarks.getState(win) -> detached snapshot or null.
 *
 * Profile preference: extensions.vitrina.bookmarks.rows stores JSON:
 * { version: 1, rowCount: 2, rows: { "bookmarkGUID": zeroBasedRow },
 *   columns: { "bookmarkGUID": zeroBasedColumn } }.
 * columns is optional for compatibility with the original packed layout.
 * Valid bookmark GUIDs are exactly 12 URL-safe characters. Rows are bounded
 * to 1..12, with two rows by default. Missing GUIDs belong to row zero; positions are never identities.
 * Layout and cross-row local moves never create folders or reorder Places.
 * Same-row rearrangement and incoming/copy transfers use native transactions.
 */
"use strict";
var VitrinaBookmarks = (() => {
  const windows = new WeakMap();
  const PREF = "extensions.vitrina.bookmarks.rows";
  const MIN_ROWS = 1, DEFAULT_ROWS = 2, MAX_ROWS = 12, MAX_ENTRIES = 10000, MAX_COLUMNS = 20000;
  const isGuid = guid => typeof guid === "string" && /^[A-Za-z0-9_-]{12}$/.test(guid);
  function readState() {
    const state = { version: 1, rowCount: DEFAULT_ROWS, rows: Object.create(null), columns: Object.create(null) };
    try {
      const raw = Services.prefs.getStringPref(PREF, "");
      if (raw.length > 1024 * 1024) return state;
      const value = JSON.parse(raw);
      if (!value || value.version !== 1) return state;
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
  function setup(win) {
    if (windows.has(win)) return windows.get(win).cleanup;
    const doc = win.document;
    const items = doc.getElementById("PlacesToolbarItems");
    if (!items) return () => {};
    let state = readState(), disposed = false, timer = null, pendingBuild = null;
    const savedStyles = new Map();
    function style(item, key, value, priority = "") {
      if (!savedStyles.has(item)) savedStyles.set(item, new Map());
      const saved = savedStyles.get(item);
      if (!saved.has(key)) saved.set(key, [item.style.getPropertyValue(key), item.style.getPropertyPriority(key)]);
      if (item.style.getPropertyValue(key) !== value || item.style.getPropertyPriority(key) !== priority) item.style.setProperty(key, value, priority);
    }
    function schedule() {
      if (disposed || timer !== null) return;
      timer = win.setTimeout(() => { timer = null; render(); }, 0);
    }
    const plus = doc.createXULElement("toolbarbutton");
    plus.id = "vitrina-bookmarks-add-row";
    plus.setAttribute("label", "+");
    plus.setAttribute("tooltiptext", "Add bookmark row");
    plus.setAttribute("aria-label", "Add bookmark row");
    items.parentNode.appendChild(plus);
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
    function occupiedRows() {
      // Use the full Places result, not its lazily constructed visible prefix.
      const root = getView()?._resultNode;
      if (!root) return null;
      const occupied = new Set();
      for (let i = 0; i < root.childCount; i++) occupied.add(state.rows[root.getChild(i).bookmarkGuid] || 0);
      return occupied;
    }
    function removeRow(row) {
      if (disposed) return;
      state = readState();
      const occupied = occupiedRows();
      if (!occupied || state.rowCount <= MIN_ROWS || row >= state.rowCount || occupied.has(row)) return;
      for (const [guid, assigned] of Object.entries(state.rows)) {
        if (assigned === row) { delete state.rows[guid]; delete state.columns[guid]; }
        else if (assigned > row) state.rows[guid]--;
      }
      state.rowCount--;
      Services.prefs.setStringPref(PREF, JSON.stringify(state));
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
      const occupied = occupiedRows();
      minuses.forEach(({ button }, row) => {
        button.hidden = !occupied || state.rowCount <= MIN_ROWS || row >= state.rowCount || occupied.has(row);
      });
    }
    function addRow() {
      if (state.rowCount >= MAX_ROWS) return;
      state = readState();
      state.rowCount++;
      Services.prefs.setStringPref(PREF, JSON.stringify(state));
      render();
    }
    const toolbar = doc.getElementById("PersonalToolbar");
    const places = doc.getElementById("PlacesToolbar");
    const getView = () => doc.getElementById("personal-bookmarks")?._placesView || places?._placesView;
    const guidOf = item => item?._placesNode?.bookmarkGuid;
    function nativeGuids() {
      const root = getView()?._resultNode;
      if (!root) return [...items.children].map(guidOf).filter(isGuid);
      return Array.from({ length: root.childCount }, (_, i) => root.getChild(i).bookmarkGuid).filter(isGuid);
    }
    function layout() {
      const guids = nativeGuids(), cells = new Map(), occupied = Array.from({ length: state.rowCount }, () => new Set());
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
      return { row, column: boundary, index, folder, mode, anchorGuid, after };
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
    function dragover(event) {
      clearDrag();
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
    function assignRows(guids, hit, previousCells = new Map()) {
      if (disposed) return;
      state = readState();
      const row = Math.min(hit.row, state.rowCount - 1);
      let column = hit.column;
      const moving = [...new Set(guids.filter(isGuid))];
      if (!moving.length || column + moving.length > MAX_COLUMNS) return;
      const cells = layout();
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
      state.columns = Object.create(null);
      for (const [guid, cell] of cells) {
        state.columns[guid] = cell.column;
        if (moving.includes(guid)) state.rows[guid] = cell.row;
      }
      Services.prefs.setStringPref(PREF, JSON.stringify(state));
      render();
    }
    function drop(event) {
      const hit = hitTest(event);
      if (!hit || hit.folder) return;
      event.stopImmediatePropagation();
      clearDrag();
      try {
        if (!accept(event, hit)) return;
        event.preventDefault();
        const previousCells = layout();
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
          Promise.resolve(helper.onDrop(insertionPoint(hit), dt, {
            selectItems: guids => assignRows(guids, hit, previousCells),
          })).catch(error => console.error("[Vitrina] Bookmark drop failed:", error));
          return;
        }
        const guids = nodes.map(node => node.itemGuid);
        const localGuids = new Set(nativeGuids());
        const sameSession = nodes.every(node => node.instanceId === win.PlacesUtils.instanceId);
        if (internal && sameSession && dt.dropEffect === "move" && guids.length && guids.every(guid => localGuids.has(guid)) && guids.some(guid => (state.rows[guid] || 0) !== hit.row)) {
          assignRows(guids, hit, previousCells);
        } else {
          // Native onDrop() discards transaction GUIDs in Firefox 162. Use its
          // native transaction layer to retain exact created/copied identities.
          Promise.resolve(win.PlacesUIUtils.handleTransferItems(nodes, insertionPoint(hit), ["copy", "link"].includes(dt.dropEffect), getView()))
            .then(guids => { if (guids?.length) assignRows(guids, hit, previousCells); })
            .catch(error => console.error("[Vitrina] Bookmark drop failed:", error));
        }
      } catch (error) { console.error("[Vitrina] Bookmark drop failed:", error); }
      finally { getView()?._cleanupDragDetails?.(); }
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
    win.addEventListener("blur", cancelFolderPress);
    doc.addEventListener("click", folderClick, true);
    toolbar.addEventListener("dragover", dragover, true);
    toolbar.addEventListener("drop", drop, true);
    toolbar.addEventListener("dragleave", clearDrag, true);
    toolbar.addEventListener("dragend", clearDrag, true);
    plus.addEventListener("command", addRow);
    const prefObserver = { observe() { state = readState(); schedule(); } };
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
      mutations.disconnect();
      doc.removeEventListener("popupshowing", suppressTooltip, true);
      doc.removeEventListener("popupshowing", deferFolderPopup, true);
      toolbar.removeEventListener("dragstart", folderDragStart, true);
      toolbar.removeEventListener("mousedown", folderMouseDown, true);
      doc.removeEventListener("mouseup", folderMouseUp, true);
      doc.removeEventListener("keydown", folderKeyDown, true);
      for (const type of folderCancelEvents) doc.removeEventListener(type, cancelFolderPress, true);
      win.removeEventListener("blur", cancelFolderPress);
      doc.removeEventListener("click", folderClick, true);
      folderPress = null;
      clearQueuedFolderPopup();
      toolbar.removeEventListener("dragover", dragover, true);
      toolbar.removeEventListener("drop", drop, true);
      toolbar.removeEventListener("dragleave", clearDrag, true);
      toolbar.removeEventListener("dragend", clearDrag, true);
      clearDrag();
      Services.prefs.removeObserver(PREF, prefObserver);
      if (timer !== null) win.clearTimeout(timer);
      win.removeEventListener("unload", cleanup);
      plus.removeEventListener("command", addRow);
      plus.remove();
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
