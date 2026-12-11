"""Rendered UI acceptance in a disposable Firefox profile, never the user's profile.

Requires marionette_driver. Uses an exact prebuilt XPI, optionally upgrading a
validated previous package in the same open window. Evidence includes trusted pointer
input, screenshots and runtime hashes. Global startup/profile isolation is shared
with native-deployment.py. No live Scoop deployment or registry writes.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import time

spec = importlib.util.spec_from_file_location("native", Path(__file__).with_name("native-deployment.py"))
assert spec is not None and spec.loader is not None
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", type=Path, required=True)
    parser.add_argument("--xpi", type=Path, required=True)
    parser.add_argument("--previous-xpi", type=Path)
    parser.add_argument("--previous-version", default=native.PREVIOUS_VERSION)
    parser.add_argument("--previous-sha256", default=native.PREVIOUS_SHA256)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    version = native.archive_manifest(args.xpi)["version"]
    expected_hash = native.sha256(args.xpi)
    if args.previous_xpi:
        assert native.sha256(args.previous_xpi) == args.previous_sha256
        assert native.archive_manifest(args.previous_xpi)["version"] == args.previous_version
    native.copy_distribution_with_hardlinks(args.browser.resolve().parent, args.output / "browser")
    profile = args.output / "profile"
    native.STARTUP_PREFS["browser.toolbars.bookmarks.visibility"] = json.dumps("always")
    native.write_profile_prefs(profile)
    snapshot = native.GlobalFirefoxSnapshot(args.output)
    receipt = {"version": version, "xpiSHA256": expected_hash, "checks": []}
    try:
        with native.NativeFirefox(args.output / "browser/firefox.exe", profile, args.output / "firefox.log", 120) as browser:
            m = browser.marionette

            def wait(script, arguments=()):
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    value = m.execute_script(script, list(arguments))
                    if value:
                        return value
                    time.sleep(0.05)
                raise AssertionError(f"UI condition timed out: {script}")

            def screenshot(name):
                with (args.output / (name + ".png")).open("wb") as image:
                    m.save_screenshot(image)

            def pointer(x, y, click=False):
                actions = [{"type": "pointerMove", "duration": 0, "origin": "viewport", "x": round(x), "y": round(y)}]
                if click:
                    actions += [{"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}]
                m.actions.perform([{"type": "pointer", "id": "mouse", "parameters": {"pointerType": "mouse"}, "actions": actions}])
                time.sleep(0.3)

            if args.previous_xpi:
                browser.install_manual_xpi(args.previous_xpi)
                browser.wait_for_addon(args.previous_version, 60)
                wait("return !!document.getElementById('min-settings-btn')")
                m.execute_script("window.__nativeWidgets = ['back-button','forward-button','unified-extensions-button'].map(id=>document.getElementById(id));")
            browser.install_manual_xpi(args.xpi)
            runtime = browser.wait_for_addon(version, 60)
            assert runtime["runtimeXpiSHA256"] == expected_hash, runtime
            wait("return getComputedStyle(document.documentElement).getPropertyValue('--vitrina-theme').trim()==='ink' && !!document.getElementById('vitrina-bookmarks-remove-row-1')")
            if args.previous_xpi:
                identities = m.execute_script("return window.__nativeWidgets.map(e=>!!e && e.isConnected && document.getElementById(e.id)===e)")
                assert identities == [True, True, True], identities
                receipt["checks"].append("legacy open-window upgrade preserves native Back/Forward/Extensions identities")

            guids = m.execute_async_script("""
                const done=arguments[arguments.length-1];
                (async()=>{
                  const {PlacesUtils}=ChromeUtils.importESModule('resource://gre/modules/PlacesUtils.sys.mjs');
                  const guids=[];
                  for(let i=0;i<3;i++) guids.push((await PlacesUtils.bookmarks.insert({parentGuid:PlacesUtils.bookmarks.toolbarGuid,title:'Bookmark regression label '+i,url:'https://example.test/vitrina/'+i})).guid);
                  return guids;
                })().then(done,e=>done({error:String(e)}));
            """)
            assert isinstance(guids, list), guids
            wait("return arguments[0].every(g=>[...document.getElementById('PlacesToolbarItems').children].some(e=>e._placesNode?.bookmarkGuid===g && e.style.getPropertyValue('grid-row')==='1'))", [guids])
            m.find_element("id", "vitrina-bookmarks-remove-row-1").click()
            wait("return document.getElementById('PlacesToolbarItems').style.getPropertyValue('--vitrina-bookmark-rows')==='1'")
            state = m.execute_script("return {rows:JSON.parse(Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows')).rowCount,display:getComputedStyle(document.getElementById('vitrina-bookmarks-remove-row-1')).display}")
            assert state == {"rows": 1, "display": "none"}, state
            m.find_element("id", "vitrina-bookmarks-add-row").click()
            wait("return document.getElementById('PlacesToolbarItems').style.getPropertyValue('--vitrina-bookmark-rows')==='2'")
            screenshot("add-row-rounded-trapezoid")
            shape = m.execute_script("const e=document.getElementById('vitrina-bookmarks-add-row'),s=getComputedStyle(e,'::before'),r=e.getBoundingClientRect();return {slot:[r.width,r.height],clipPath:s.clipPath,background:s.backgroundColor,display:s.display}")
            assert shape["slot"] == [24, 28] and shape["clipPath"].startswith("path("), shape
            receipt["addRowShape"] = shape
            receipt["checks"].append("trusted minus/plus clicks persist rows and hide minus at one occupied row; plus shape is a rounded trapezoid")

            popup_url = m.execute_script("return WebExtensionPolicy.getByID('vitrina@local').getURL('popup/popup.html')")
            m.set_context("content")
            m.navigate(popup_url)
            # Exercise the actual extension UI and background message route.
            m.find_element("id", "always-show-left").click()
            m.find_element("id", "always-show-right").click()
            m.set_context("chrome")
            wait("return document.documentElement.getAttribute('always-show-left-menu')==='true' && document.documentElement.getAttribute('always-show-right-menu')==='true'")
            controls = m.execute_script("return ['back-button','forward-button','unified-extensions-button'].map(id=>{const e=document.getElementById(id),r=e.getBoundingClientRect(),s=getComputedStyle(e);return {id,parent:e.parentNode.id,width:r.width,height:r.height,display:s.display,visibility:s.visibility}})")
            for control, parent in zip(controls, ["min-nav-flyout", "min-nav-flyout", "min-right-flyout"]):
                assert control["parent"] == parent and control["width"] > 0 and control["height"] > 0 and control["visibility"] == "visible", control
            receipt["controls"] = controls

            def rects():
                return m.execute_script("return arguments[0].map(g=>[...document.getElementById('PlacesToolbarItems').children].find(e=>e._placesNode?.bookmarkGuid===g).getBoundingClientRect().toJSON())", [guids])

            for theme, width in [("ink", "160px"), ("gloss", "150px")]:
                m.set_context("content")
                m.find_element("id", "theme-" + theme).click()
                m.set_context("chrome")
                wait("return getComputedStyle(document.documentElement).getPropertyValue('--vitrina-theme').trim()===arguments[0]", [theme])
                baseline = rects()
                first = baseline[0]
                pointer(first["x"] + first["width"] / 2, first["y"] + first["height"] / 2)
                label = m.execute_script("""
                    const e=[...document.getElementById('PlacesToolbarItems').children].find(e=>e._placesNode?.bookmarkGuid===arguments[0]);
                    const s=getComputedStyle(e.querySelector('.toolbarbutton-text'));
                    return {hover:e.matches(':hover'),opacity:s.opacity,pointer:s.pointerEvents,maxWidth:s.maxWidth,background:s.backgroundColor};
                """, [guids[0]])
                assert label["hover"] and label["opacity"] == "1" and label["pointer"] == "none" and label["maxWidth"] == width, label
                assert label["background"] != "rgba(0, 0, 0, 0)", label
                assert rects() == baseline, "hover label must never move neighboring cells"
                screenshot(theme + "-bookmark-hover")
                m.execute_script("""
                    window.__bookmarkClick=null;
                    document.getElementById('PlacesToolbarItems').addEventListener('click', function capture(e) {
                      window.__bookmarkClick={guid:e.target.closest('.bookmark-item')?._placesNode?.bookmarkGuid,trusted:e.isTrusted};
                      e.preventDefault(); e.stopImmediatePropagation();
                    }, {capture:true,once:true});
                """)
                second = baseline[1]
                pointer(second["x"] + second["width"] / 2, second["y"] + second["height"] / 2, click=True)
                click = m.execute_script("return window.__bookmarkClick")
                assert click == {"guid": guids[1], "trusted": True}, click
                assert rects() == baseline
                receipt[theme] = label
                receipt["checks"].append(theme + " hover retains geometry and lets trusted clicks reach the neighboring bookmark")

            # Native history commands still work, rather than merely painting buttons.
            for name in ["first", "second"]:
                m.set_context("content")
                m.navigate("data:text/html,<title>" + name + "</title>" + name)
            m.set_context("chrome")
            m.find_element("id", "back-button").click()
            wait("return gBrowser.selectedBrowser.currentURI.spec.includes('<title>first</title>')")
            m.find_element("id", "forward-button").click()
            wait("return gBrowser.selectedBrowser.currentURI.spec.includes('<title>second</title>')")
            m.find_element("id", "unified-extensions-button").click()
            wait("return document.getElementById('unified-extensions-panel')?.state==='open'")
            screenshot("native-extensions-panel")
            m.execute_script("document.getElementById('unified-extensions-panel').hidePopup()")
            receipt["checks"].append("trusted Back/Forward navigation and native Extensions panel opening")

            m.execute_script("Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',JSON.stringify({version:1,rowCount:4,rows:{[arguments[0][0]]:0,[arguments[0][1]]:2,[arguments[0][2]]:3}}))", [guids])
            wait("return document.getElementById('PlacesToolbarItems').style.getPropertyValue('--vitrina-bookmark-rows')==='4'")
            m.find_element("id", "vitrina-bookmarks-remove-row-1").click()
            compacted = m.execute_script("return JSON.parse(Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows'))")
            assert compacted["rowCount"] == 3 and [compacted["rows"].get(g, 0) for g in guids] == [0, 1, 2], compacted
            wait("return getComputedStyle(document.getElementById('vitrina-bookmarks-remove-row-1')).display==='none'")
            receipt["checks"].append("interior empty-row removal compacts only presentation rows and protects occupied rows")
        with native.NativeFirefox(args.output / "browser/firefox.exe", profile, args.output / "restart.log", 120) as browser:
            runtime = browser.wait_for_addon(version, 60)
            assert runtime["runtimeXpiSHA256"] == expected_hash, runtime
            saved = browser.marionette.execute_script("return JSON.parse(Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows'))")
            assert saved == compacted, (saved, compacted)
            receipt["checks"].append("same persisted profile retains row assignments and exact runtime XPI after restart")
    finally:
        snapshot.verify_unchanged()
        (args.output / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    receipt["passed"] = True
    (args.output / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
