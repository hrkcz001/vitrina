/* Native downloads companion. Load with Services.scriptloader.loadSubScript
 * into a scope containing ChromeUtils. The parent loads themes/downloads.css
 * as a per-window USER_SHEET after building the native right flyout.
 * API: VitrinaDownloads.setup(win, { isOpen: () => boolean }) returns an
 * idempotent cleanup function immediately. isOpen defaults to the root's
 * right-menu-open attribute. This module never opens/closes menus, changes
 * native download handlers, or creates/removes Downloads records.
 */
"use strict";
var VitrinaDownloads = (() => {
  const windows = new WeakMap();
  const HTML = "http://www.w3.org/1999/xhtml", SVG = "http://www.w3.org/2000/svg";
  const DURATION = 720;
  function setup(win, { isOpen = () => win.document.documentElement.getAttribute("right-menu-open") === "true" } = {}) {
    if (windows.has(win)) return windows.get(win);
    const { Downloads } = ChromeUtils.importESModule("resource://gre/modules/Downloads.sys.mjs");
    const { PrivateBrowsingUtils } = ChromeUtils.importESModule("resource://gre/modules/PrivateBrowsingUtils.sys.mjs");
    const { BrowserWindowTracker } = ChromeUtils.importESModule("resource:///modules/BrowserWindowTracker.sys.mjs");
    const isPrivate = PrivateBrowsingUtils.isWindowPrivate(win);
    const doc = win.document;
    let disposed = false, list = null;
    const seen = new WeakSet(), flights = new Set();
    const motion = win.matchMedia("(prefers-reduced-motion: reduce)");
    function cancelFlights() {
      for (const { node, animation } of flights) { animation.cancel(); node.remove(); }
      flights.clear();
    }
    function onMotionChange() { if (motion.matches) cancelFlights(); }
    motion.addEventListener("change", onMotionChange);
    function visible(element) {
      if (!element) return false;
      const rect = element.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return false;
      for (let node = element; node; node = node.parentElement) {
        const style = win.getComputedStyle(node);
        if (style.display === "none" || style.visibility !== "visible" || Number(style.opacity) === 0) return false;
      }
      return true;
    }
    const button = doc.getElementById("downloads-button");
    const hamburger = doc.getElementById("PanelUI-menu-button");
    const progress = doc.getElementById("downloads-indicator-progress-inner");
    function syncProxy() {
      if (disposed || !hamburger) return;
      const hidden = !isOpen() || !visible(doc.getElementById("downloads-indicator-anchor"));
      const downloading = hidden && button?.hasAttribute("progress");
      const attention = hidden ? button?.getAttribute("attention") : null;
      if (downloading) hamburger.setAttribute("data-vitrina-download-progress", "true");
      else hamburger.removeAttribute("data-vitrina-download-progress");
      if (attention) hamburger.setAttribute("data-vitrina-download-attention", attention);
      else hamburger.removeAttribute("data-vitrina-download-attention");
      if (downloading && progress) {
        hamburger.style.setProperty("--vitrina-download-progress", win.getComputedStyle(progress).getPropertyValue("--download-progress-pcent").trim() || "0%");
      } else hamburger.style.removeProperty("--vitrina-download-progress");
    }
    const observer = new win.MutationObserver(syncProxy);
    if (button) observer.observe(button, { attributes: true, attributeFilter: ["progress", "attention"] });
    if (progress) observer.observe(progress, { attributes: true, attributeFilter: ["style"] });
    observer.observe(doc.documentElement, { attributes: true, attributeFilter: ["right-menu-open", "always-show-right-menu"] });
    const flyout = doc.getElementById("min-right-flyout");
    if (flyout) observer.observe(flyout, { attributes: true, attributeFilter: ["class", "style"] });
    syncProxy();
    function fly() {
      if (motion.matches) return;
      const anchor = doc.getElementById("downloads-indicator-anchor");
      const target = isOpen() && visible(anchor) ? anchor : doc.getElementById("PanelUI-menu-button");
      if (!visible(target)) return;
      const end = target.getBoundingClientRect();
      const content = win.gBrowser.selectedBrowser.getBoundingClientRect();
      const startX = content.left + content.width * 0.65;
      const startY = content.top + Math.min(content.height * 0.18, 140);
      const dx = end.left + end.width / 2 - startX, dy = end.top + end.height / 2 - startY;
      const node = doc.createElementNS(HTML, "div");
      node.setAttribute("class", "vitrina-download-flight");
      node.setAttribute("aria-hidden", "true");
      node.setAttribute("data-target", target.id);
      node.style.setProperty("left", `${startX}px`);
      node.style.setProperty("top", `${startY}px`);
      const svg = node.appendChild(doc.createElementNS(SVG, "svg"));
      svg.setAttribute("viewBox", "0 0 24 24");
      const path = svg.appendChild(doc.createElementNS(SVG, "path"));
      path.setAttribute("d", "M11 3h2v10.2l3.6-3.6 1.4 1.4-6 6-6-6 1.4-1.4 3.6 3.6V3ZM5 18h2v2h10v-2h2v4H5v-4Z");
      doc.documentElement.appendChild(node);
      const animation = node.animate([
        { transform: "translate(-50%, -50%) scale(1.25)", opacity: 0 },
        { offset: 0.14, transform: "translate(-50%, -50%) scale(1.1)", opacity: 1 },
        { offset: 0.82, transform: `translate(-50%, -50%) translate(${dx * 0.92}px, ${dy * 0.92}px) scale(0.75)`, opacity: 1 },
        { transform: `translate(-50%, -50%) translate(${dx}px, ${dy}px) scale(0.5)`, opacity: 0 },
      ], { duration: DURATION, easing: "cubic-bezier(.22,.61,.36,1)", fill: "both" });
      const flight = { node, animation };
      flights.add(flight);
      const finish = () => { flights.delete(flight); node.remove(); };
      animation.finished.then(finish, finish);
    }
    const view = { onDownloadAdded(download) {
      if (disposed || seen.has(download)) return;
      seen.add(download);
      if (!!download.source?.isPrivate !== isPrivate || BrowserWindowTracker.getTopWindow({ private: isPrivate }) !== win) return;
      fly();
    } };
    (async () => {
      try {
        list = await Downloads.getList(isPrivate ? Downloads.PRIVATE : Downloads.PUBLIC);
        if (disposed) return;
        for (const download of await list.getAll()) seen.add(download);
        if (disposed) return;
        await list.addView(view);
        if (disposed) list.removeView(view);
      } catch (error) { if (!disposed) console.error("[vitrina] Downloads integration failed", error); }
    })();
    function cleanup() {
      if (disposed) return;
      disposed = true;
      list?.removeView(view);
      observer.disconnect();
      hamburger?.removeAttribute("data-vitrina-download-progress");
      hamburger?.removeAttribute("data-vitrina-download-attention");
      hamburger?.style.removeProperty("--vitrina-download-progress");
      cancelFlights();
      motion.removeEventListener("change", onMotionChange);
      win.removeEventListener("unload", cleanup);
      windows.delete(win);
    }
    win.addEventListener("unload", cleanup);
    windows.set(win, cleanup);
    return cleanup;
  }
  return { setup };
})();
