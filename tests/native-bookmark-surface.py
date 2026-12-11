"""Bookmark surface, black favicon and layout-preservation acceptance.

Use only an isolated distribution/profile and an explicit prebuilt XPI.
--probe records the baseline paint chain before changing CSS.
"""
import argparse
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import threading
import time

from PIL import Image

spec = importlib.util.spec_from_file_location("native", Path(__file__).with_name("native-deployment.py"))
assert spec and spec.loader
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/favicon.svg":
            body = b'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><path fill="#000" d="M8 0 15 6 12 16H4L1 6Z"/></svg>'
            kind = "image/svg+xml"
        else:
            body = b'<!doctype html><meta charset="utf-8"><title>Black favicon fixture</title><link rel="icon" href="/favicon.svg"><style>body{background:#111;color:white}</style>Black favicon fixture'
            kind = "text/html"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", type=Path, required=True)
    parser.add_argument("--xpi", type=Path, required=True)
    parser.add_argument("--previous-xpi", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    xpi = args.xpi.resolve()
    native.copy_distribution_with_hardlinks(args.browser.resolve().parent, out / "browser")
    profile = out / "profile"
    native.STARTUP_PREFS["browser.toolbars.bookmarks.visibility"] = json.dumps("always")
    native.write_profile_prefs(profile)
    snapshot = native.GlobalFirefoxSnapshot(out)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/"
    receipt = {"passed": False, "xpiSHA256": native.sha256(xpi), "themes": {}}
    try:
        with native.NativeFirefox(out / "browser/firefox.exe", profile, out / "firefox.log", 120) as browser:
            m = browser.marionette

            def wait(script, values=()):
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    value = m.execute_script(script, list(values))
                    if value:
                        return value
                    time.sleep(.05)
                raise AssertionError(f"Timed out: {script}")

            initial_xpi = args.previous_xpi.resolve() if args.previous_xpi else xpi
            browser.install_manual_xpi(initial_xpi)
            runtime = browser.wait_for_addon(native.archive_manifest(initial_xpi)["version"], 60)
            assert runtime["runtimeXpiSHA256"] == native.sha256(initial_xpi), runtime
            receipt["engineVersion"] = m.execute_script("return Services.appinfo.version")
            m.set_context("content")
            m.navigate(url)
            m.set_context("chrome")
            wait("return !!gBrowser.selectedTab.getAttribute('image')")
            guid = m.execute_async_script("""
                const done=arguments[arguments.length-1];
                PlacesUtils.bookmarks.insert({parentGuid:PlacesUtils.bookmarks.toolbarGuid,title:'Black favicon',url:arguments[0]}).then(b=>done(b.guid),e=>done({error:String(e)}));
            """, [url])
            assert isinstance(guid, str), guid
            m.execute_script("""
                window.__surfaceGuid=arguments[0];
                window.__surfaceButton=()=>[...document.getElementById('PlacesToolbarItems').children].find(e=>e._placesNode?.bookmarkGuid===window.__surfaceGuid);
                const rows={},columns={};rows[arguments[0]]=1;columns[arguments[0]]=4;
                Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',JSON.stringify({version:1,rowCount:3,rows,columns}));
            """, [guid])
            wait("return window.__surfaceButton()?.style.gridRowStart==='2' && window.__surfaceButton()?.style.gridColumnStart==='5'")
            initial = m.execute_script("return Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows')")
            def sorted_state():
                return m.execute_script("""
                    const view=document.getElementById('personal-bookmarks')._placesView || document.getElementById('PlacesToolbar')._placesView;
                    return {preference:Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows'),
                      order:Array.from({length:view._resultNode.childCount},(_,i)=>view._resultNode.getChild(i).bookmarkGuid),
                      cells:[...document.getElementById('PlacesToolbarItems').children].filter(e=>e._placesNode).map(e=>({guid:e._placesNode.bookmarkGuid,row:e.style.gridRowStart,column:e.style.gridColumnStart}))};
                """)
            before = sorted_state()
            if args.previous_xpi:
                browser.install_manual_xpi(xpi)
                runtime = browser.wait_for_addon(native.archive_manifest(xpi)["version"], 60)
                assert runtime["runtimeXpiSHA256"] == receipt["xpiSHA256"], runtime
                wait("return window.__surfaceButton()?.style.gridRowStart==='2' && window.__surfaceButton()?.style.gridColumnStart==='5'")
                assert sorted_state() == before, "Upgrade changed Places order or the exact saved cell layout"
                receipt["upgradePreservedSort"] = True
                receipt["previousXpiSHA256"] = native.sha256(initial_xpi)
            popup = m.execute_script("return WebExtensionPolicy.getByID('vitrina@local').getURL('popup/popup.html')")
            for theme in ["ink", "gloss"]:
                m.set_context("content")
                m.navigate(popup)
                wait("return document.documentElement.dataset.vitrinaPopupReady==='true'")
                m.find_element("id", "theme-" + theme).click()
                m.set_context("chrome")
                wait("return getComputedStyle(document.documentElement).getPropertyValue('--vitrina-theme').trim()===arguments[0]", [theme])
                m.actions.perform([{"type":"pointer","id":"mouse","parameters":{"pointerType":"mouse"},"actions":[{"type":"pointerMove","duration":0,"origin":"viewport","x":500,"y":180}]}])
                time.sleep(.4)
                state = m.execute_script("""
                    const button=window.__surfaceButton(),r=button.getBoundingClientRect();
                    const chain=[];
                    for(let e=button;e;e=e.parentElement){const s=getComputedStyle(e);chain.push({id:e.id,tag:e.localName,rect:e.getBoundingClientRect().toJSON(),background:s.background,opacity:s.opacity});}
                    const toolbar=document.getElementById('PersonalToolbar'),surface=getComputedStyle(toolbar);
                    const hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
                    return {chain,rect:r.toJSON(),background:surface.backgroundImage,base:surface.backgroundColor,
                      hit:hit===button || button.contains(hit),image:button.getAttribute('image'),
                      preference:Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows')};
                """)
                assert state["preference"] == initial, "Theme change rewrote the existing presentation sort"
                assert state["hit"], state
                assert state["rect"]["width"] == 32 and state["rect"]["height"] == 28, state
                image_path = out / f"{theme}-bookmark-surface.png"
                with image_path.open("wb") as file:
                    m.save_screenshot(file)
                image = Image.open(image_path).convert("RGB")
                r = state["rect"]
                # Capture actual painted background away from icons and controls.
                toolbar_rect = next(e["rect"] for e in state["chain"] if e["id"] == "PersonalToolbar")
                y = round(toolbar_rect["y"] + 4)
                colors = Counter(image.crop((400, y, 600, y + 16)).get_flattened_data())
                state["surfacePixels"] = [{"rgb": color, "count": count} for color, count in colors.most_common(6)]
                center = (round(r["x"] + r["width"] / 2), round(r["y"] + r["height"] / 2))
                state["iconCenterPixel"] = image.getpixel(center)
                receipt["themes"][theme] = state
                if not args.probe:
                    assert "repeating-linear-gradient" in state["background"], state
                    assert (32,32,34) in colors and (37,37,39) in colors, "The dark surface and subtle hatching were not painted"
                    assert state["iconCenterPixel"] == (0, 0, 0), "Fixture favicon is not actually black"
                assert sorted_state() == before, "Theme repaint changed saved sorting"
            receipt["passed"] = True
    finally:
        server.shutdown()
        server.server_close()
        snapshot.verify_unchanged()
        (out / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps({"passed": receipt["passed"], "output": str(out), "xpiSHA256": receipt["xpiSHA256"]}, indent=2))


if __name__ == "__main__":
    main()
