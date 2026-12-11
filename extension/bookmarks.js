/* Native bookmark rows. Load with Services.scriptloader.loadSubScript into a
 * scope containing Services and console; the browser chrome globals are read
 * from win. The parent owns themes/bookmarks.css as a per-window USER_SHEET.
 *
 * API: VitrinaBookmarks.setup(win) -> idempotent cleanup function. Call after
 * #PlacesToolbarItems exists; calling again for that window returns the same
 * cleanup. VitrinaBookmarks.getState(win) -> detached snapshot or null.
 *
 * Profile preference: extensions.vitrina.bookmarks.rows stores JSON:
 * { version: 1, rowCount: 2, rows: { "bookmarkGUID": zeroBasedRow } }.
 * Valid bookmark GUIDs are exactly 12 URL-safe characters. Rows are bounded
 * to 1..12, with two rows by default. Missing GUIDs belong to row zero; positions are never identities.
 * Layout and cross-row local moves never create folders or reorder Places.
 * Same-row rearrangement and incoming/copy transfers use native transactions.
 */
"use strict";
var VitrinaBookmarks = (() => {
  const windows = new WeakMap();
  const PREF = "extensions.vitrina.bookmarks.rows";
  const MIN_ROWS = 1, DEFAULT_ROWS = 2, MAX_ROWS = 12, MAX_ENTRIES = 10000;
  const isGuid = guid => typeof guid === "string" && /^[A-Za-z0-9_-]{12}$/.test(guid);
  function readState() {
    const state = { version: 1, rowCount: DEFAULT_ROWS, rows: Object.create(null) };
    try {
      const raw = Services.prefs.getStringPref(PREF, "");
      if (raw.length > 1024 * 1024) return state;
      const value = JSON.parse(raw);
      if (!value || value.version !== 1) return state;
      if (Number.isInteger(value.rowCount)) state.rowCount = Math.max(MIN_ROWS, Math.min(MAX_ROWS, value.rowCount));
      if (value.rows && typeof value.rows === "object" && !Array.isArray(value.rows)) {
        for (const [guid, row] of Object.entries(value.rows).slice(0, MAX_ENTRIES)) {
          if (isGuid(guid) && Number.isInteger(row)) state.rows[guid] = Math.max(0, Math.min(state.rowCount - 1, row));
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
        if (assigned === row) delete state.rows[guid];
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
      const columns = Array(state.rowCount).fill(0);
      for (const item of items.children) {
        if (!item._placesNode) continue;
        const row = state.rows[item._placesNode.bookmarkGuid] || 0;
        style(item, "grid-row", String(row + 1), "important");
        style(item, "grid-column", String(++columns[row]), "important");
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
      const children = [...items.children];
      let index = -1, folder = null;
      const rowItems = children.filter(item => isGuid(guidOf(item)) && (state.rows[guidOf(item)] || 0) === row);
      for (const item of rowItems) {
        const r = item.getBoundingClientRect();
        if (x >= r.left && x < r.right && y >= r.top && y < r.bottom && win.PlacesUtils.nodeIsFolderOrShortcut(item._placesNode) && !win.PlacesUIUtils.isFolderReadOnly(item._placesNode) && x > r.left + r.width * .25 && x < r.right - r.width * .25) {
          folder = item; break;
        }
        if (rtl ? x > (r.left + r.right) / 2 : x < (r.left + r.right) / 2) { index = children.indexOf(item); break; }
        index = children.indexOf(item) + 1;
      }
      return { row, index, folder };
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
          style(items, "--vitrina-bookmark-drop-row", String(hit.row));
        } else event.stopImmediatePropagation();
      } catch (error) { event.stopImmediatePropagation(); console.error("[Vitrina] Bookmark drag rejected:", error); }
    }
    function clearDrag() { items.removeAttribute("data-vitrina-drop-row"); }
    function assignRows(guids, row) {
      if (disposed) return;
      state = readState();
      for (const guid of guids) if (isGuid(guid)) state.rows[guid] = Math.min(row, state.rowCount - 1);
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
            selectItems: guids => assignRows(guids, hit.row),
          })).catch(error => console.error("[Vitrina] Bookmark drop failed:", error));
          return;
        }
        const guids = nodes.map(node => node.itemGuid);
        const nativeGuids = new Set([...items.children].map(guidOf));
        const sameSession = nodes.every(node => node.instanceId === win.PlacesUtils.instanceId);
        if (internal && sameSession && dt.dropEffect === "move" && guids.length && guids.every(guid => nativeGuids.has(guid)) && guids.some(guid => (state.rows[guid] || 0) !== hit.row)) {
          assignRows(guids, hit.row);
        } else {
          // Native onDrop() discards transaction GUIDs in Firefox 162. Use its
          // native transaction layer to retain exact created/copied identities.
          Promise.resolve(win.PlacesUIUtils.handleTransferItems(nodes, insertionPoint(hit), ["copy", "link"].includes(dt.dropEffect), getView()))
            .then(guids => { if (guids?.length) assignRows(guids, hit.row); })
            .catch(error => console.error("[Vitrina] Bookmark drop failed:", error));
        }
      } catch (error) { console.error("[Vitrina] Bookmark drop failed:", error); }
      finally { getView()?._cleanupDragDetails?.(); }
    }
    toolbar.addEventListener("dragover", dragover, true);
    toolbar.addEventListener("drop", drop, true);
    toolbar.addEventListener("dragleave", clearDrag, true);
    toolbar.addEventListener("dragend", clearDrag, true);
    plus.addEventListener("command", addRow);
    const prefObserver = { observe() { state = readState(); schedule(); } };
    Services.prefs.addObserver(PREF, prefObserver);
    const mutations = new win.MutationObserver(schedule);
    mutations.observe(items, { childList: true, subtree: true, attributes: true, attributeFilter: ["style", "image", "label"] });
    render();
    function cleanup() {
      if (disposed) return;
      disposed = true;
      mutations.disconnect();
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
