"""Bookmark press/drag and pre-paint regression checks in isolated Firefox chrome.

Requires the same explicit native browser and prebuilt XPI as native-ui-regressions.
The owner profile and browser distribution are never modified.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import time

spec = importlib.util.spec_from_file_location("native", Path(__file__).with_name("native-deployment.py"))
assert spec and spec.loader
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", type=Path, required=True)
    parser.add_argument("--xpi", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--check", choices=["frames", "folders", "all"], default="all")
    args = parser.parse_args()
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    xpi = args.xpi.resolve()
    native.copy_distribution_with_hardlinks(args.browser.resolve().parent, args.output / "browser")
    profile = args.output / "profile"
    native.STARTUP_PREFS["browser.toolbars.bookmarks.visibility"] = json.dumps("always")
    native.write_profile_prefs(profile)
    snapshot = native.GlobalFirefoxSnapshot(args.output)
    receipt = {"xpiSHA256": native.sha256(xpi), "checks": [], "passed": False}
    try:
        with native.NativeFirefox(args.output / "browser/firefox.exe", profile, args.output / "firefox.log", 120) as browser:
            m = browser.marionette
            def wait(script, args=()):
                deadline = time.monotonic() + 15
                last = None
                while time.monotonic() < deadline:
                    last = m.execute_script(script, list(args))
                    if last:
                        return last
                    time.sleep(.05)
                raise AssertionError(f"Timed out: {script}; last={last}")

            def pointer(actions):
                m.actions.perform([{"type":"pointer", "id":"mouse", "parameters":{"pointerType":"mouse"}, "actions":actions}])

            def move(x, y):
                return {"type":"pointerMove", "duration":0, "origin":"viewport", "x":round(x), "y":round(y)}

            def capture(name):
                with (args.output / (name + ".png")).open("wb") as image:
                    m.save_screenshot(image)

            browser.install_manual_xpi(xpi)
            runtime = browser.wait_for_addon(native.archive_manifest(xpi)["version"], 60)
            assert runtime["runtimeXpiSHA256"] == receipt["xpiSHA256"], runtime
            receipt["engineVersion"] = m.execute_script("return Services.appinfo.version")
            wait("return !!document.getElementById('vitrina-bookmarks-add-row')")
            guids = m.execute_async_script("""
                const done=arguments[arguments.length-1];
                (async()=>{
                  const {PlacesUtils}=ChromeUtils.importESModule('resource://gre/modules/PlacesUtils.sys.mjs');
                  const folder=await PlacesUtils.bookmarks.insert({parentGuid:PlacesUtils.bookmarks.toolbarGuid,title:'Folder drag regression',type:PlacesUtils.bookmarks.TYPE_FOLDER});
                  await PlacesUtils.bookmarks.insert({parentGuid:folder.guid,title:'Native folder child',url:'https://example.test/child'});
                  const bookmark=await PlacesUtils.bookmarks.insert({parentGuid:PlacesUtils.bookmarks.toolbarGuid,title:'Position regression',url:'https://example.test/position'});
                  const other=await PlacesUtils.bookmarks.insert({parentGuid:PlacesUtils.bookmarks.toolbarGuid,title:'Hover cancellation regression',type:PlacesUtils.bookmarks.TYPE_FOLDER});
                  await PlacesUtils.bookmarks.insert({parentGuid:other.guid,title:'Hover destination child',url:'https://example.test/hover'});
                  window.__otherFolderGuid=other.guid;
                  return [folder.guid,bookmark.guid];
                })().then(done,e=>done({error:String(e)}));
            """)
            assert isinstance(guids, list), guids
            m.execute_script("""
                window.__bookmarkGuids=arguments[0];
                window.__bookmarkItems=()=>document.getElementById('PlacesToolbarItems');
                window.__bookmarkView=()=>document.getElementById('personal-bookmarks')._placesView || document.getElementById('PlacesToolbar')._placesView;
                window.__bookmarkButton=g=>[...window.__bookmarkItems().children].find(e=>e._placesNode?.bookmarkGuid===g);
                const root=window.__bookmarkView()._resultNode,rows={},columns={};
                for(let i=0;i<root.childCount;i++){const g=root.getChild(i).bookmarkGuid;rows[g]=1;columns[g]=i+20;}
                rows[arguments[0][0]]=0;columns[arguments[0][0]]=2;
                rows[arguments[0][1]]=1;columns[arguments[0][1]]=4;
                Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',JSON.stringify({version:1,rowCount:2,rows,columns}));
            """, [guids])
            wait("return window.__bookmarkGuids.every(g=>window.__bookmarkButton(g)?.style.getPropertyValue('grid-column'))")

            if args.check in ["frames", "all"]:
                m.execute_script("""
                    window.__bookmarkMutationBatches=0;
                    window.__bookmarkMutationProbe=new MutationObserver(()=>window.__bookmarkMutationBatches++);
                    window.__bookmarkMutationProbe.observe(window.__bookmarkItems(),{childList:true,subtree:true,attributes:true,attributeFilter:['style','image','label']});
                """)
                # Native TabOpen/TabClose schedules _applyChildVisibility. Run that
                # real native callback inside rAF and inspect its microtask checkpoint,
                # before another task/timer can hide an intermediate frame.
                frames = m.execute_async_script("""
                    const done=arguments[arguments.length-1];
                    requestAnimationFrame(()=>{
                      window.__bookmarkView()._applyChildVisibility(0);
                      queueMicrotask(()=>done(window.__bookmarkGuids.map(g=>{
                        const e=window.__bookmarkButton(g),s=getComputedStyle(e);
                        return {guid:g,image:e.getAttribute('image'),expectedImage:e._placesNode.icon,visibility:s.visibility,row:s.gridRowStart,column:s.gridColumnStart};
                      })));
                    });
                """)
                receipt["overflowCheckpoint"] = frames
                assert all(f["visibility"] == "visible" and (not f["expectedImage"] or f["image"] == f["expectedImage"]) for f in frames), frames
                # Observe native rebuilding before a new task, including the initial
                # prefix and fragment append; not a synthetic replacement element.
                rebuilt = m.execute_async_script("""
                    const done=arguments[arguments.length-1],samples=[];
                    const items=window.__bookmarkItems();
                    const observer=new MutationObserver(()=>{
                      for(const g of window.__bookmarkGuids){const e=window.__bookmarkButton(g);if(e)samples.push({guid:g,row:e.style.gridRowStart,column:e.style.gridColumnStart});}
                    });
                    observer.observe(items,{childList:true});
                    const view=window.__bookmarkView();
                    // Use the native entry point that publishes promiseRebuilt().
                    // Calling _rebuild() alone bypasses its lifecycle guard.
                    view.invalidateContainer(view._resultNode);
                    Promise.resolve(view.promiseRebuilt()).then(()=>{
                      queueMicrotask(()=>{observer.disconnect();done(samples);});
                    },e=>{observer.disconnect();done({error:String(e)});});
                """)
                receipt["rebuildCheckpoints"] = rebuilt
                assert rebuilt and all(s["row"] == ("1" if s["guid"] == guids[0] else "2") and s["column"] == ("3" if s["guid"] == guids[0] else "5") for s in rebuilt), rebuilt
                identities = m.execute_script("return window.__bookmarkGuids.map(g=>[...window.__bookmarkItems().children].filter(e=>e._placesNode?.bookmarkGuid===g).length)")
                assert identities == [1, 1], identities
                tabs = m.execute_async_script("""
                    const done=arguments[arguments.length-1],samples=[];
                    (async()=>{
                      for(let i=0;i<20;i++){
                        const tab=gBrowser.addTrustedTab('about:blank');gBrowser.selectedTab=tab;
                        await new Promise(resolve=>requestAnimationFrame(()=>queueMicrotask(resolve)));
                        samples.push(window.__bookmarkGuids.map(g=>{const e=window.__bookmarkButton(g);return {row:e.style.gridRowStart,column:e.style.gridColumnStart,image:e.getAttribute('image'),expectedImage:e._placesNode.icon};}));
                        gBrowser.removeTab(tab);
                      }
                      return samples;
                    })().then(done,e=>done({error:String(e)}));
                """)
                receipt["newTabCheckpoints"] = tabs
                assert len(tabs) == 20 and all(s["row"] and s["column"] and (not s["expectedImage"] or s["image"] == s["expectedImage"]) for frame in tabs for s in frame), tabs
                quiet = m.execute_async_script("""
                    const done=arguments[arguments.length-1];
                    (async()=>{
                      const frame=()=>new Promise(resolve=>requestAnimationFrame(()=>queueMicrotask(resolve)));
                      await frame();await frame();
                      const start=window.__bookmarkMutationBatches,samples=[];
                      for(let i=0;i<4;i++){await frame();samples.push(window.__bookmarkMutationBatches);}
                      window.__bookmarkMutationProbe.disconnect();
                      return {start,samples};
                    })().then(done,e=>done({error:String(e)}));
                """)
                receipt["mutationQuiescence"] = quiet
                assert quiet["start"] > 0 and all(n == quiet["start"] for n in quiet["samples"]), "Layout/image observers did not settle: " + str(quiet)
                capture("positioned-bookmarks")
                receipt["checks"].append("native overflow and rebuild are repaired before yielding to paint; 20 new tabs retain positions and images")

            if args.check in ["folders", "all"]:
                m.execute_script("""
                    window.__folderPopupEvents=[];
                    for(const type of ['popupshowing','popupshown','popuphiding','popuphidden']) document.addEventListener(type,event=>{
                      if(event.originalTarget?.parentNode?._placesNode?.bookmarkGuid!==window.__bookmarkGuids[0]) return;
                      const entry={type,popup:event.originalTarget.state,time:performance.now(),openedGuid:window.__bookmarkView()._openedMenuButton?._placesNode?.bookmarkGuid ?? null};
                      window.__folderPopupEvents.push(entry);
                      queueMicrotask(()=>{entry.after=window.__bookmarkView()._openedMenuButton?._placesNode?.bookmarkGuid ?? null;});
                    },true);
                """)
                # Hold the real folder button before moving: no popup may capture
                # the pointer until a completed click distinguishes it from a drag.
                rect = m.execute_script("return window.__bookmarkButton(arguments[0]).getBoundingClientRect().toJSON()", [guids[0]])
                x,y=rect["x"]+rect["width"]/2,rect["y"]+rect["height"]/2
                pointer([move(x,y),{"type":"pointerDown","button":0},{"type":"pause","duration":150}])
                press = m.execute_script("const e=window.__bookmarkButton(arguments[0]);return {open:e.open,popup:e.menupopup.state,openedGuid:window.__bookmarkView()._openedMenuButton?._placesNode?.bookmarkGuid ?? null}", [guids[0]])
                receipt["folderPress"] = press
                pointer([{"type":"pointerUp","button":0}])

                receipt["folderHit"] = m.execute_script("const e=document.elementFromPoint(arguments[0],arguments[1]);return {tag:e?.localName,id:e?.id,guid:e?._placesNode?.bookmarkGuid,rect:window.__bookmarkButton(arguments[2]).getBoundingClientRect().toJSON(),focus:document.hasFocus()}", [x,y,guids[0]])
                assert not press["open"] and press["popup"] == "closed", press
                assert press["openedGuid"] is None, "Cancelled popupshowing leaked native opened-menu bookkeeping: " + str(press)
                wait("return window.__bookmarkButton(arguments[0]).menupopup.state==='open'", [guids[0]])
                capture("native-folder-click")
                pointer([move(x,y),{"type":"pointerDown","button":0},{"type":"pointerUp","button":0}])
                wait("return window.__bookmarkButton(arguments[0]).menupopup.state==='closed'", [guids[0]])
                # Release just beyond the edge without crossing the native drag
                # threshold, then hover a different real folder. No open-menu
                # switch state may survive a popup that never actually opened.
                edge=rect["right"]-1
                pointer([move(edge,y),{"type":"pointerDown","button":0},move(edge+3,y),{"type":"pointerUp","button":0}])
                aborted = m.execute_script("return {openedGuid:window.__bookmarkView()._openedMenuButton?._placesNode?.bookmarkGuid ?? null,popup:window.__bookmarkButton(arguments[0]).menupopup.state}", [guids[0]])
                receipt["abortedPress"] = aborted
                assert aborted == {"openedGuid":None,"popup":"closed"}, aborted
                other = m.execute_script("return window.__bookmarkButton(window.__otherFolderGuid).getBoundingClientRect().toJSON()")
                pointer([move(other["x"]+other["width"]/2,other["y"]+other["height"]/2),{"type":"pause","duration":150}])
                assert m.execute_script("return window.__bookmarkButton(window.__otherFolderGuid).menupopup.state") == "closed", "Hover opened a folder after an aborted press"
                receipt["checks"].append("cancelled source popups leave no native opened-menu marker and cannot open another folder on hover")
                pointer([move(x,y),{"type":"pointerDown","button":2},{"type":"pointerUp","button":2}])
                wait("return document.getElementById('placesContext').state==='open'")
                capture("native-folder-context")
                m.execute_script("document.getElementById('placesContext').hidePopup()")
                keyboard = m.execute_script("""
                    const scope={};Services.scriptloader.loadSubScript('chrome://remote/content/external/EventUtils.js',scope);
                    const button=window.__bookmarkButton(arguments[0]);
                    ToolbarKeyboardNavigator._focusButton(button);
                    const focused=document.activeElement===button;
                    scope.synthesizeKey('KEY_Enter',{},window);
                    return {focused};
                """, [guids[0]])
                receipt["keyboard"] = keyboard
                assert keyboard["focused"], keyboard
                wait("return window.__bookmarkButton(arguments[0]).menupopup.state==='open'", [guids[0]])
                m.execute_script("window.__bookmarkButton(arguments[0]).menupopup.hidePopup()", [guids[0]])
                wait("return window.__bookmarkButton(arguments[0]).menupopup.state==='closed'", [guids[0]])
                receipt["afterKeyboardClose"] = m.execute_script("return {openedGuid:window.__bookmarkView()._openedMenuButton?._placesNode?.bookmarkGuid ?? null,events:window.__folderPopupEvents}")
                receipt["checks"].append("trusted context click and native keyboard Enter retain folder menus")
                receipt["checks"].append("trusted folder press stays closed; completed clicks open and close native popup")

                m.execute_script("""
                  window.__nativeBookmarkDrag=(sourceGuid,targetGuid,column,row)=>{
                    const scope={};Services.scriptloader.loadSubScript('chrome://remote/content/external/EventUtils.js',scope);
                    const items=window.__bookmarkItems(),source=window.__bookmarkButton(sourceGuid);
                    const target=targetGuid ? window.__bookmarkButton(targetGuid) : items;
                    const r=target.getBoundingClientRect(),s=getComputedStyle(items);
                    const x=targetGuid ? r.x+r.width/2 : r.x+(column+.5)*parseFloat(s.getPropertyValue('--vitrina-bookmark-cell-width'));
                    const y=targetGuid ? r.y+r.height/2 : r.y+(row+.5)*parseFloat(s.getPropertyValue('--vitrina-bookmark-row-height'));
                    const events=[];
                    const listener=e=>events.push({type:e.type,target:e.target.localName,guid:e.target._placesNode?.bookmarkGuid,x:e.clientX,y:e.clientY,trusted:e.isTrusted,time:performance.now()});
                    for(const t of ['mousedown','mousemove','mouseup','dragstart','popupshowing'])window.addEventListener(t,listener,true);
                    scope.startDragSession(window,'move');
                    try {
                      const [result,dataTransfer]=scope.synthesizeDragOver(source,target,null,'move',window,window,{clientX:x,clientY:y});
                      const flavors=dataTransfer?Array.from(dataTransfer.mozTypesAt(0)):[];
                      scope.synthesizeDropAfterDragOver(result,dataTransfer,target,window,{clientX:x,clientY:y});
                      return {result,flavors,events};
                    } catch(e) {return {error:String(e),events};}
                    finally {
                      window.windowUtils.dragSession?.endDragSession(true,0);
                      for(const t of ['mousedown','mousemove','mouseup','dragstart','popupshowing'])window.removeEventListener(t,listener,true);
                    }
                  };
                """)
                drag = m.execute_script("return window.__nativeBookmarkDrag(arguments[0],null,6,1)", [guids[0]])
                receipt["folderDrag"] = drag
                wait("const s=JSON.parse(Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows'));return s.rows[arguments[0]]===1 && s.columns[arguments[0]]===6", [guids[0]])
                assert any(f.startswith("text/x-moz-place") for f in drag["flavors"]), drag
                drag_cleanup = m.execute_script("const v=window.__bookmarkView();return {draggedGuid:v._draggedElt?.bookmarkGuid ?? null,openedGuid:v._openedMenuButton?._placesNode?.bookmarkGuid ?? null,dropTarget:!!PlacesControllerDragHelper.currentDropTarget,indicatorCollapsed:v._dropIndicator.collapsed}")
                receipt["folderDragCleanup"] = drag_cleanup
                receipt["folderDragPopup"] = m.execute_script("const e=window.__bookmarkButton(arguments[0]),v=window.__bookmarkView();return {popup:e.menupopup.state,open:e.open,hoverGuid:v._overFolder.elt?._placesNode?.bookmarkGuid??null,hoverTimer:!!v._overFolder.openTimer,focus:document.activeElement?.id}", [guids[0]])
                receipt["folderPopupEvents"] = m.execute_script("return window.__folderPopupEvents")
                assert drag_cleanup == {"draggedGuid":None,"openedGuid":None,"dropTarget":False,"indicatorCollapsed":True}, drag_cleanup
                capture("native-folder-dragged")
                receipt["checks"].append("native folder drag carries Places data and persists the exact cross-row cell")
                horizontal = m.execute_script("return window.__nativeBookmarkDrag(arguments[0],null,8,1)", [guids[0]])
                receipt["horizontalFolderDrag"] = horizontal
                assert "error" not in horizontal, horizontal
                wait("const s=JSON.parse(Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows'));return s.rows[arguments[0]]===1 && s.columns[arguments[0]]===8", [guids[0]])
                into_folder = m.execute_script("return window.__nativeBookmarkDrag(arguments[0],arguments[1])", [guids[1],guids[0]])
                receipt["nativeFolderDrop"] = into_folder
                assert "error" not in into_folder, into_folder
                child = m.execute_async_script("""
                    const guid=arguments[0],parent=arguments[1],done=arguments[arguments.length-1];
                    const deadline=Date.now()+5000;
                    async function check(){
                      try { const child=await PlacesUtils.bookmarks.fetch(guid);
                        if(child.parentGuid===parent || Date.now()>deadline) done(child);
                        else setTimeout(check,25);
                      } catch(e){done({error:String(e)});}
                    }
                    check();
                """, [guids[1],guids[0]])
                assert child["parentGuid"] == guids[0], child
                receipt["checks"].append("same-row folder drag retains native transactions; dropping a bookmark into its center moves the real Places parent")
        receipt["passed"] = True
    finally:
        snapshot.verify_unchanged()
        (args.output / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
