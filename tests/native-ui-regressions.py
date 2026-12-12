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
    args.browser = args.browser.resolve()
    args.xpi = args.xpi.resolve()
    args.output = args.output.resolve()
    if args.previous_xpi:
        args.previous_xpi = args.previous_xpi.resolve()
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

            wait("return window.gBrowserInit?.delayedStartupFinished===true")
            if args.previous_xpi:
                browser.install_manual_xpi(args.previous_xpi)
                browser.wait_for_addon(args.previous_version, 60)
                wait("return !!document.getElementById('min-settings-btn')")
                m.execute_script("window.__nativeWidgets = ['back-button','forward-button','unified-extensions-button'].map(id=>document.getElementById(id));")
            browser.install_manual_xpi(args.xpi)
            runtime = browser.wait_for_addon(version, 60)
            assert runtime["runtimeXpiSHA256"] == expected_hash, runtime
            receipt["engineVersion"] = m.execute_script("return Services.appinfo.version")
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
            approach = m.execute_script("""
                const toolbar=document.getElementById('PersonalToolbar'),r=toolbar.getBoundingClientRect();
                const e=document.getElementById('vitrina-bookmarks-add-row'),b=e.getBoundingClientRect();
                const distance=parseFloat(getComputedStyle(toolbar).getPropertyValue('--vitrina-bookmark-reveal-distance'));
                if(!(distance>0))throw new Error('Missing edge reveal token');
                return {x:r.right-Math.min(distance/2,b.width/2),y:b.y+b.height/2};
            """)
            pointer(approach['x'], approach['y'])
            wait("const e=document.getElementById('vitrina-bookmarks-add-row');return e.getAttribute('data-near')==='true' && Math.abs(new DOMMatrixReadOnly(getComputedStyle(e).transform).m41)<.1")
            m.find_element("id", "vitrina-bookmarks-add-row").click()
            wait("return document.getElementById('PlacesToolbarItems').style.getPropertyValue('--vitrina-bookmark-rows')==='2'")
            screenshot("add-row-tab")
            shape = m.execute_script("const e=document.getElementById('vitrina-bookmarks-add-row'),s=getComputedStyle(e,'::before'),r=e.getBoundingClientRect();return {slot:[r.width,r.height],rect:r.toJSON(),clipPath:s.clipPath,borderRadius:s.borderRadius,pointerEvents:s.pointerEvents,background:s.backgroundColor,display:s.display,transform:s.transform,labelTransform:getComputedStyle(e.querySelector('.toolbarbutton-text')).transform}")
            assert shape["slot"] == [24, 24] and shape["clipPath"] == "none" and shape["borderRadius"] == "8px" and shape["pointerEvents"] == "none", shape
            assert shape["transform"] == "none" and shape["labelTransform"] == "none", shape
            receipt["addRowShape"] = shape
            receipt["checks"].append("trusted minus/edge-plus clicks persist rows and hide minus at one occupied row; row plus retains a square hit slot beneath pointer-transparent rounded paint")

            popup_url = m.execute_script("return WebExtensionPolicy.getByID('vitrina@local').getURL('popup/popup.html')")
            m.set_context("content")
            m.navigate(popup_url)
            wait("return document.documentElement.dataset.vitrinaPopupReady==='true'")
            # Exercise the actual extension UI and background message route.
            m.find_element("id", "always-show-left").click()
            m.set_context("chrome")
            wait("return document.documentElement.getAttribute('always-show-left-menu')==='true'")
            m.set_context("content")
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

            def set_cells(columns, rows=None):
                m.execute_script("""
                    const view=(document.getElementById('personal-bookmarks')._placesView || document.getElementById('PlacesToolbar')._placesView);
                    const rows={},columns={};
                    for(let i=0;i<view._resultNode.childCount;i++) {
                      const g=view._resultNode.getChild(i).bookmarkGuid;
                      rows[g]=1;columns[g]=i+20;
                    }
                    arguments[0].forEach((g,i)=>{columns[g]=arguments[1][i];rows[g]=arguments[2][i];});
                    Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',JSON.stringify({version:1,rowCount:2,rows,columns}));
                    document.getElementById('PlacesToolbarItems').scrollLeft=0;
                """, [guids, columns, rows or [0, 0, 0]])
                wait("return arguments[0].every((g,i)=>{const e=[...document.getElementById('PlacesToolbarItems').children].find(e=>e._placesNode?.bookmarkGuid===g);return e?.style.getPropertyValue('grid-column')===String(arguments[1][i]+1) && e.style.getPropertyValue('grid-row')===String(arguments[2][i]+1)})", [guids, columns, rows or [0, 0, 0]])

            def native_order():
                return m.execute_script("const root=(document.getElementById('personal-bookmarks')._placesView || document.getElementById('PlacesToolbar')._placesView)._resultNode;return Array.from({length:root.childCount},(_,i)=>root.getChild(i).bookmarkGuid).filter(g=>arguments[0].includes(g))", [guids])

            def reset_native_order():
                result = m.execute_async_script("""
                    const done=arguments[arguments.length-1],guids=arguments[0];
                    (async()=>{
                      const {PlacesUtils}=ChromeUtils.importESModule('resource://gre/modules/PlacesUtils.sys.mjs');
                      for(let i=0;i<guids.length;i++) await PlacesUtils.bookmarks.update({guid:guids[i],index:i});
                      return true;
                    })().then(done,e=>done({error:String(e)}));
                """, [guids])
                assert result is True, result
                wait("const r=(document.getElementById('personal-bookmarks')._placesView || document.getElementById('PlacesToolbar')._placesView)._resultNode;return arguments[0].every((g,i)=>r.getChild(i).bookmarkGuid===g)", [guids])

            def boundary_drag(source_guid, target_guid, after, name):
                target = m.execute_script("const e=[...document.getElementById('PlacesToolbarItems').children].find(e=>e._placesNode?.bookmarkGuid===arguments[0]);return e.getBoundingClientRect().toJSON()", [target_guid])
                x, y = target["left"] + target["width"] * (0.8 if after else 0.2), target["top"] + target["height"] / 2
                feedback = m.execute_script("""
                    const scope={};Services.scriptloader.loadSubScript('chrome://remote/content/external/EventUtils.js',scope);
                    const items=document.getElementById('PlacesToolbarItems');
                    const source=[...items.children].find(e=>e._placesNode?.bookmarkGuid===arguments[0]);
                    window.__boundaryEvents=[];
                    window.__boundaryListener=e=>window.__boundaryEvents.push({type:e.type,trusted:e.isTrusted});
                    document.addEventListener('drop',window.__boundaryListener,true);
                    scope.startDragSession(window,'move');
                    const [result,dataTransfer]=scope.synthesizeDragOver(source,items,null,'move',window,window,{clientX:arguments[1],clientY:arguments[2]});
                    window.__boundaryDrag={scope,result,dataTransfer};
                    const s=getComputedStyle(items),indicator=getComputedStyle(items,'::after');
                    return {mode:items.getAttribute('data-vitrina-drop-mode'),column:items.getAttribute('data-vitrina-drop-column'),row:items.getAttribute('data-vitrina-drop-row'),size:s.backgroundSize,position:s.backgroundPosition,image:s.backgroundImage,indicator:{position:indicator.position,width:indicator.width,height:indicator.height,pointer:indicator.pointerEvents,zIndex:indicator.zIndex},labelOpacity:getComputedStyle([...items.children].find(e=>e._placesNode?.bookmarkGuid===arguments[3]).querySelector('.toolbarbutton-text')).opacity,hit:document.elementFromPoint(arguments[1],arguments[2])?.closest('.bookmark-item')?._placesNode?.bookmarkGuid};
                """, [source_guid, x, y, target_guid])
                try:
                    screenshot(name)
                    assert feedback["mode"] == "insert" and feedback["size"] == "2px 28px", feedback
                    assert feedback["indicator"] == {"position": "absolute", "width": "2px", "height": "28px", "pointer": "none", "zIndex": "3"}, feedback
                    assert feedback["labelOpacity"] == "0", feedback
                    assert feedback["hit"] == target_guid, feedback
                    m.execute_script("const d=window.__boundaryDrag;d.scope.synthesizeDropAfterDragOver(d.result,d.dataTransfer,document.getElementById('PlacesToolbarItems'),window,{clientX:arguments[0],clientY:arguments[1]})", [x, y])
                finally:
                    m.execute_script("window.windowUtils.dragSession?.endDragSession(true,0);delete window.__boundaryDrag;document.removeEventListener('drop',window.__boundaryListener,true);delete window.__boundaryListener;")
                wait("return !document.getElementById('PlacesToolbarItems').hasAttribute('data-vitrina-drop-mode')")
                assert m.execute_script("return window.__boundaryEvents.some(e=>e.type==='drop' && e.trusted)"), "native drop must be trusted"
                return feedback

            receipt["boundaryDrags"] = []
            for source_index, target_index, after, expected_columns, expected_order, name in [
                (0, 1, True, [1, 0, 2], [guids[1], guids[0], guids[2]], "boundary-after-occupied"),
                (2, 1, False, [0, 2, 1], [guids[0], guids[2], guids[1]], "boundary-before-occupied"),
            ]:
                reset_native_order()
                set_cells([0, 1, 2])
                feedback = boundary_drag(guids[source_index], guids[target_index], after, name)
                wait("const s=JSON.parse(Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows'));return arguments[0].every((g,i)=>s.columns[g]===arguments[1][i])", [guids, expected_columns])
                assert native_order() == expected_order, native_order()
                assert len(set(expected_columns)) == 3
                receipt["boundaryDrags"].append({"feedback": feedback, "columns": expected_columns, "nativeOrder": expected_order})
            reset_native_order()
            set_cells([4, 0, 1], [1, 0, 0])
            before = native_order()
            feedback = boundary_drag(guids[0], guids[1], False, "boundary-cross-row")
            wait("const s=JSON.parse(Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows'));return s.rows[arguments[0][0]]===0 && arguments[0].every((g,i)=>s.columns[g]===i)", [guids])
            assert native_order() == before
            receipt["boundaryDrags"].append({"feedback": feedback, "columns": [0, 1, 2], "nativeOrderUnchanged": True})
            receipt["checks"].append("trusted occupied-boundary drags insert before/after without swapping and cross-row insertion preserves Places order")
            set_cells([0, 1, 2])

            # A real native drag must pick the exact sparse cell, not merely a row.
            baseline = rects()
            grid = m.execute_script("return document.getElementById('PlacesToolbarItems').getBoundingClientRect().toJSON()")
            source = baseline[0]
            target_x, target_y = grid["x"] + 12 * 32 + 16, grid["y"] + 42
            m.execute_script("""
                window.__cellDragEvents=[];
                for(const type of ['dragstart','dragover','drop']) document.addEventListener(type,e=>{
                  if(window.__cellDragEvents.length<20) window.__cellDragEvents.push({type,trusted:e.isTrusted,x:e.clientX,y:e.clientY});
                },true);
            """)
            feedback = m.execute_script("""
                const scope={};
                Services.scriptloader.loadSubScript('chrome://remote/content/external/EventUtils.js',scope);
                const items=document.getElementById('PlacesToolbarItems');
                const source=[...items.children].find(e=>e._placesNode?.bookmarkGuid===arguments[2]);
                scope.startDragSession(window,'move');
                const [result,dataTransfer]=scope.synthesizeDragOver(source,items,null,'move',window,window,{clientX:arguments[0],clientY:arguments[1]});
                window.__vitrinaDragState={scope,result,dataTransfer};
                const s=getComputedStyle(items);
                return {row:items.getAttribute('data-vitrina-drop-row'),column:items.getAttribute('data-vitrina-drop-column'),size:s.backgroundSize,position:s.backgroundPosition,image:s.backgroundImage,dpr:devicePixelRatio,innerWidth,screenX,screenY,scrollLeft:items.scrollLeft,rect:items.getBoundingClientRect().toJSON(),events:window.__cellDragEvents};
            """, [target_x,target_y,guids[0]])
            receipt["dragProbe"] = {"feedback":feedback,"source":source,"target":[target_x,target_y],"grid":grid}
            screenshot("bookmark-exact-cell-drag")
            assert feedback["row"] == "1" and feedback["column"] == "12", feedback
            assert feedback["size"] == "32px 28px", feedback
            m.execute_script("""
                const drag=window.__vitrinaDragState;
                try {
                  drag.scope.synthesizeDropAfterDragOver(drag.result,drag.dataTransfer,document.getElementById('PlacesToolbarItems'),window,{clientX:arguments[0],clientY:arguments[1]});
                } finally { window.windowUtils.dragSession?.endDragSession(true, 0); }
                delete window.__vitrinaDragState;
            """, [target_x,target_y])
            wait("return JSON.parse(Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows')).columns?.[arguments[0]]===12", [guids[0]])
            cells = m.execute_script("return JSON.parse(Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows'))")
            assert cells["rows"][guids[0]] == 1, cells
            painted = m.execute_script("const e=[...document.getElementById('PlacesToolbarItems').children].find(e=>e._placesNode?.bookmarkGuid===arguments[0]);return {row:e.style.getPropertyValue('grid-row'),column:e.style.getPropertyValue('grid-column')}", [guids[0]])
            assert painted == {"row": "2", "column": "13"}, painted
            events = m.execute_script("return window.__cellDragEvents")
            assert any(e["type"] == "drop" and e["trusted"] for e in events), events
            receipt["cellDrag"] = {"feedback":feedback,"state":cells,"events":events}
            receipt["checks"].append("trusted native drag highlights and persists the exact sparse destination cell")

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

            m.execute_script("const s=JSON.parse(Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows'));s.rowCount=4;s.rows={[arguments[0][0]]:0,[arguments[0][1]]:2,[arguments[0][2]]:3};Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',JSON.stringify(s))", [guids])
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
            assert saved["columns"][guids[0]] == 12, saved
            receipt["checks"].append("same persisted profile retains row assignments and exact runtime XPI after restart")
    finally:
        snapshot.verify_unchanged()
        (args.output / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    receipt["passed"] = True
    (args.output / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
