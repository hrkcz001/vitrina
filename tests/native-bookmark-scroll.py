"""Native bookmark scrollbar acceptance for an exact XPI in a disposable profile.

Requires Windows and marionette_driver. --headed adds real Win32 hit testing and
mouse dragging in the fixture window; default headless uses trusted Marionette
input but cannot establish titlebar drag exclusion. Screenshots need visual review.
No installed profile, policies, preferences or source modules are modified.
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import importlib.util
import json
from pathlib import Path
import shutil
import time

SPEC = importlib.util.spec_from_file_location("pages", Path(__file__).with_name("native-bookmark-pages.py"))
assert SPEC and SPEC.loader
pages = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pages)
native = pages.native
require = pages.require

MEASURE = """
const p=window.__bookmarkPagesProbe,i=p.items(),s=document.getElementById('vitrina-bookmarks-scroll');
const r=s.getBoundingClientRect(),t=getComputedStyle(s,'::-moz-range-thumb');
return {hidden:s.hidden,max:Number(s.max),value:Number(s.value),left:i.scrollLeft,
  width:i.clientWidth,extent:i.scrollWidth,range:r.toJSON(),grid:i.getBoundingClientRect().toJSON(),
  toolbar:document.getElementById('PersonalToolbar').getBoundingClientRect().toJSON(),
  thumbWidth:parseFloat(t.width),thumbColor:t.backgroundColor,
  hit:document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)?.id,
  cells:p.nodes().map(e=>({guid:e._placesNode.bookmarkGuid,rect:e.getBoundingClientRect().toJSON()})),
  labels:p.nodes().map(e=>{const l=e.querySelector('.toolbarbutton-text'),s=getComputedStyle(l);
    return {guid:e._placesNode.bookmarkGuid,hover:e.matches(':hover'),opacity:s.opacity,
      natural:l.scrollWidth,reserved:e.style.getPropertyValue('--vitrina-bookmark-label-reserve')};})};
"""


class Desktop:
    """Target only the fixture HWND; preserve the cursor and foreground window."""
    def __init__(self, pid, ui):
        self.ui = ui
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.user.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        self.user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        self.user.GetForegroundWindow.restype = wintypes.HWND
        self.user.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        self.user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        self.user.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        self.user.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.user.SendMessageW.restype = ctypes.c_ssize_t
        self.previous = self.user.GetForegroundWindow()
        self.cursor = wintypes.POINT()
        self.user.GetCursorPos(ctypes.byref(self.cursor))
        found = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        @callback_type
        def visit(hwnd, _):
            owner = wintypes.DWORD()
            self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            name = ctypes.create_unicode_buffer(256)
            self.user.GetClassNameW(hwnd, name, 256)
            if owner.value == pid and name.value == 'MozillaWindowClass':
                found.append(hwnd)
            return True
        self.user.EnumWindows(visit, 0)
        require(len(found) == 1, f'Expected one fixture browser HWND, got {found}')
        self.hwnd = found[0]
        self.user.SetForegroundWindow(self.hwnd)
        time.sleep(.2)
        self.active = self.user.GetForegroundWindow() == self.hwnd

    def hit_test(self, point):
        x, y = self.screen(*point)
        hit = self.user.SendMessageW(self.hwnd, 0x84, 0, (y & 0xffff) << 16 | (x & 0xffff))
        require(hit == 1, f'Range must be HTCLIENT, not a titlebar drag region: {hit}')
        return hit

    def screen(self, x, y):
        rect, origin = wintypes.RECT(), wintypes.POINT()
        require(self.user.GetClientRect(self.hwnd, ctypes.byref(rect)), 'GetClientRect failed')
        require(self.user.ClientToScreen(self.hwnd, ctypes.byref(origin)), 'ClientToScreen failed')
        width, height = self.ui.js('return [innerWidth,innerHeight]')
        return round(origin.x + x * (rect.right-rect.left) / width), round(origin.y + y * (rect.bottom-rect.top) / height)

    def bounds(self):
        r = wintypes.RECT()
        require(self.user.GetWindowRect(self.hwnd, ctypes.byref(r)), 'GetWindowRect failed')
        return [r.left, r.top, r.right, r.bottom]

    def drag(self, start, end):
        sx, sy = self.screen(*start)
        ex, ey = self.screen(*end)
        hit = self.user.SendMessageW(self.hwnd, 0x84, 0, (sy & 0xffff) << 16 | (sx & 0xffff))
        require(hit == 1, f'Range must be HTCLIENT, not a titlebar drag region: {hit}')
        before = self.bounds()
        self.user.SetCursorPos(sx, sy)
        time.sleep(.1)
        self.user.mouse_event(0x2, 0, 0, 0, 0)
        try:
            for step in range(1, 13):
                self.user.SetCursorPos(round(sx+(ex-sx)*step/12), round(sy+(ey-sy)*step/12))
                time.sleep(.025)
        finally:
            self.user.mouse_event(0x4, 0, 0, 0, 0)
        time.sleep(.1)
        after = self.bounds()
        require(before == after, f'Range drag moved the browser window: {before} -> {after}')
        return {'hitTest': hit, 'beforeWindow': before, 'afterWindow': after}

    def close(self):
        self.user.SetCursorPos(self.cursor.x, self.cursor.y)
        if self.previous:
            self.user.SetForegroundWindow(self.previous)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--browser', type=Path, required=True)
    parser.add_argument('--xpi', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--headed', action='store_true')
    args = parser.parse_args()
    args.output = args.output.resolve()
    args.xpi = args.xpi.resolve(strict=True)
    args.output.mkdir(parents=True, exist_ok=False)
    receipt = {'passed': False, 'headed': args.headed, 'xpiSHA256': native.sha256(args.xpi), 'checks': [], 'screenshots': []}
    native.copy_distribution_with_hardlinks(args.browser.resolve(strict=True).parent, args.output/'browser')
    native.STARTUP_PREFS['browser.toolbars.bookmarks.visibility'] = json.dumps('always')
    native.STARTUP_PREFS['browser.shell.checkDefaultBrowser'] = 'false'
    native.write_profile_prefs(args.output/'profile')
    snapshot = native.GlobalFirefoxSnapshot(args.output)
    desktop = None
    try:
        with native.NativeFirefox(args.output/'browser/firefox.exe', args.output/'profile', args.output/'firefox.log', 60,
                                  headless=not args.headed) as browser:
            ui = pages.UI(browser, args.output, receipt, time.monotonic()+200)
            ui.wait('return window.gBrowserInit?.delayedStartupFinished===true')
            browser.install_manual_xpi(args.xpi)
            runtime = browser.wait_for_addon(native.archive_manifest(args.xpi)['version'], 45)
            native.assert_runtime_xpi_sha256(runtime, receipt['xpiSHA256'])
            receipt['engine'] = ui.js('return {version:Services.appinfo.version,buildID:Services.appinfo.appBuildID}')
            receipt['runtime'] = runtime
            ui.m.set_window_rect(x=70, y=90, width=1100, height=720)
            ui.wait("return !!document.getElementById('vitrina-bookmarks-scroll')")
            if args.headed:
                desktop = Desktop(ui.js('return Services.appinfo.processID'), ui)
            guids = ui.m.execute_async_script("""
              const done=arguments[arguments.length-1];
              const {PlacesUtils}=ChromeUtils.importESModule('resource://gre/modules/PlacesUtils.sys.mjs');
              (async()=>{const a=[];for(let i=0;i<2;i++)a.push((await PlacesUtils.bookmarks.insert({
                parentGuid:PlacesUtils.bookmarks.toolbarGuid,title:'Short '+i,url:'https://example.test/scroll/'+i})).guid);
                return a;})().then(done,e=>done({error:String(e)}));
            """)
            require(isinstance(guids, list), guids)
            ui.wait('return arguments[0].every(g=>!!window.__bookmarkPagesProbe.button(g))', [guids])
            # Place the first item near the viewport edge. Initially the short label fits.
            layout = ui.js("""
              const p=window.__bookmarkPagesProbe,w=p.items().clientWidth;
              const column=Math.max(0,Math.floor((w-110)/32));
              const s={version:2,rowCount:2,rows:{[arguments[0]]:0,[arguments[1]]:1},
                columns:{[arguments[0]]:column,[arguments[1]]:0},pageCount:2,activePage:0,pages:{}};
              Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',JSON.stringify(s));return s;
            """, guids)
            ui.settle()
            ui.js("window.__scrollRefs=new Map(window.__bookmarkPagesProbe.nodes().map(e=>[e._placesNode.bookmarkGuid,e]));")
            before = ui.js(MEASURE)
            receipt['shortTitle'] = before
            require(before['hidden'], f'Short labels should fit: {before}')
            ui.m.execute_async_script("""
              const done=arguments[arguments.length-1];
              const {PlacesUtils}=ChromeUtils.importESModule('resource://gre/modules/PlacesUtils.sys.mjs');
              PlacesUtils.bookmarks.update({guid:arguments[0],title:'Long bookmark title '.repeat(120)}).then(()=>done(true),e=>done({error:String(e)}));
            """, [guids[0]])
            ui.wait("return !document.getElementById('vitrina-bookmarks-scroll').hidden")
            ui.settle()
            long = ui.js(MEASURE)
            receipt['longTitle'] = long
            require(before['cells'] == long['cells'], 'Pre-hover label reservation moved native bookmark cells')
            require(not long['labels'][0]['hover'] and long['labels'][0]['opacity'] == '0', long)
            require(long['hit'] == 'vitrina-bookmarks-scroll', long)
            require(abs(long['range']['bottom'] - long['grid']['bottom']) < .5 and long['range']['height'] == 6, long)
            require(long['toolbar']['height'] == before['toolbar']['height'] == 56,
                    'Showing the overflow range must not add height to the two bookmark rows')
            require(long['range']['bottom'] <= long['toolbar']['bottom'], long)
            receipt['checks'].append('Renaming a non-hovered native bookmark reveals a bottom-edge range without moving cells or adding height')
            r = long['range']
            bottom_cell = next(c['rect'] for c in long['cells'] if abs(c['rect']['bottom'] - long['grid']['bottom']) < .5)
            x = round(bottom_cell['x'] + bottom_cell['width']/2)
            for y in (round(bottom_cell['y'] + bottom_cell['height']/2), round(r['y'] + r['height']/2)):
                ui.m.actions.perform([{'type':'pointer','id':'mouse','parameters':{'pointerType':'mouse'},'actions':[
                    {'type':'pointerMove','duration':0,'origin':'viewport','x':x,'y':y}]}])
                ui.settle()
            hover_hit = ui.js("return document.elementFromPoint(arguments[0],arguments[1])?.id", [x, round(r['y'] + r['height']/2)])
            receipt['rangeAfterBookmarkHover'] = hover_hit
            require(hover_hit == 'vitrina-bookmarks-scroll',
                    f'A hovered final-row bookmark intercepts the overlaid scrollbar: {hover_hit}')
            receipt['checks'].append('Moving from a hovered last-row bookmark into the bottom-edge range keeps the range hit-testable')
            start = (r['left']+long['thumbWidth']/2, r['top']+r['height']/2)
            end = (min(r['right']-10, start[0]+180), start[1])
            ui.js("""
              window.__scrollInputs=[];
              document.getElementById('vitrina-bookmarks-scroll').addEventListener('input',e=>window.__scrollInputs.push({trusted:e.isTrusted,value:e.target.value}));
            """)
            if desktop:
                receipt['headedHitTest'] = desktop.hit_test(start)
            if desktop and desktop.active:
                receipt['desktopDrag'] = desktop.drag(start, end)
            else:
                if desktop:
                    receipt['desktopDragSkipped'] = 'Windows did not grant foreground access; used trusted Marionette input instead'
                ui.m.actions.perform([{'type':'pointer','id':'mouse','parameters':{'pointerType':'mouse'},'actions':[
                    {'type':'pointerMove','duration':0,'origin':'viewport','x':round(start[0]),'y':round(start[1])},
                    {'type':'pointerDown','button':0},
                    {'type':'pointerMove','duration':400,'origin':'viewport','x':round(end[0]),'y':round(end[1])},
                    {'type':'pointerUp','button':0}]}])
            ui.wait("return document.getElementById('PlacesToolbarItems').scrollLeft>1")
            dragged = ui.js(MEASURE)
            require(abs(dragged['value']-dragged['left']) <= 1, dragged)
            inputs = ui.js('return window.__scrollInputs')
            require(inputs and all(e['trusted'] for e in inputs), inputs)
            receipt['dragged'] = dragged
            receipt['checks'].append('Trusted range dragging scrolls the real Places host and keeps range/native scroll offsets synchronized')
            # Capture both themes via the actual extension popup route.
            popup = ui.js("return WebExtensionPolicy.getByID('vitrina@local').getURL('popup/popup.html')")
            ui.m.set_context('content'); ui.m.navigate(popup)
            ui.wait("return document.documentElement.dataset.vitrinaPopupReady==='true'")
            ui.m.set_context('chrome')
            layout['rowCount'] = 3
            layout['pageCount'] = 4
            ui.js("Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',JSON.stringify(arguments[0]));window.__bookmarkPagesProbe.items().scrollLeft=0", [layout])
            ui.m.set_context('content')
            for theme in ('ink', 'gloss'):
                ui.m.find_element('id','theme-'+theme).click()
                ui.m.set_context('chrome')
                ui.wait("return getComputedStyle(document.documentElement).getPropertyValue('--vitrina-theme').trim()===arguments[0]", [theme])
                ui.settle()
                ui.capture(theme+'-scrollbar')
                ui.reveal_plus('vitrina-bookmarks-add-row')
                controls = ui.js("""
                  return ['vitrina-bookmarks-add-row','vitrina-bookmarks-remove-row-2',
                    'vitrina-bookmarks-page-0','vitrina-bookmarks-page-1','vitrina-bookmarks-page-2',
                    'vitrina-bookmarks-page-3'].map(id=>{
                      const e=document.getElementById(id),r=e.getBoundingClientRect(),s=getComputedStyle(e),
                        l=e.querySelector('.toolbarbutton-text'),ls=getComputedStyle(l);
                      return {id,rect:r.toJSON(),label:l.getBoundingClientRect().toJSON(),fontSize:ls.fontSize,
                        lineHeight:ls.lineHeight,border:s.borderTopWidth,transform:ls.transform};
                    });
                """)
                receipt[theme+'Controls'] = controls
                for index,name in [(0,'plus'),(1,'minus')]:
                    r=controls[index]['rect']
                    ui.m.actions.perform([{'type':'pointer','id':'mouse','parameters':{'pointerType':'mouse'},'actions':[
                        {'type':'pointerMove','duration':0,'origin':'viewport','x':round(r['x']+r['width']/2),'y':round(r['y']+r['height']/2)}]}])
                    ui.capture(theme+'-row-'+name+'-hover')
                require(controls[0]['fontSize'] == controls[1]['fontSize'] == '18px', f'{theme} row glyphs must be intermediate 18px; see receipt')
                require(abs(controls[0]['rect']['top'] - controls[1]['rect']['top']) < .5,
                        f'{theme} edge plus and final row minus must share the centered 24px slot; see receipt')
                require(all(c['border'] == '1px' for c in controls[2:]), f'{theme} page frames must be 1px')
                require(controls[2]['rect']['left'] == controls[3]['rect']['left'] == controls[4]['rect']['left'] and
                        controls[2]['rect']['top'] < controls[3]['rect']['top'] < controls[4]['rect']['top'], f'{theme} page tabs are not vertical')
                measured = ui.js(MEASURE)
                receipt[theme] = measured
                receipt[theme+'Ancestors'] = ui.js("""
                  const a=[];
                  for(let e=document.getElementById('vitrina-bookmarks-scroll');e;e=e.parentElement){
                    const s=getComputedStyle(e);a.push({id:e.id,tag:e.localName,rect:e.getBoundingClientRect().toJSON(),
                      height:s.height,minHeight:s.minHeight,maxHeight:s.maxHeight,overflow:s.overflow,
                      flex:s.flex,display:s.display,padding:s.padding});}
                  return a;
                """)
                require(measured['thumbColor'] != 'rgba(0, 0, 0, 0)', measured)
                require(measured['hit'] == 'vitrina-bookmarks-scroll', f'{theme} scrollbar is not hit-testable; see receipt')
                require(measured['range']['bottom'] <= measured['toolbar']['bottom'], f'{theme} scrollbar is clipped: {measured}')
                receipt[theme] = measured
                ui.m.set_context('content')
            ui.m.set_context('chrome')
            ui.js("window.__bookmarkPagesProbe.items().scrollLeft=0")
            ui.wait("return Number(document.getElementById('vitrina-bookmarks-scroll').value)===0")
            layout['columns'][guids[0]] = 0
            ui.js("Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',JSON.stringify(arguments[0]))", [layout])
            ui.settle()
            first = ui.js(MEASURE)
            receipt['firstColumnGiantTitle'] = first
            require(not first['hidden'], f'A giant first-column title must reserve its natural width before hover: {first}')
            receipt['checks'].append('A giant first-column title reserves horizontal extent even before hover')
            layout['activePage'] = 1
            ui.js("Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',JSON.stringify(arguments[0]))", [layout])
            ui.wait("return document.getElementById('vitrina-bookmarks-scroll').hidden")
            require(ui.js("return window.__bookmarkPagesProbe.nodes().every(e=>window.__scrollRefs.get(e._placesNode.bookmarkGuid)===e)"), 'Native node identity changed')
            receipt['checks'].append('Switching to an empty page hides the range and preserves every native Places identity')
            receipt['behaviorPassed'] = True
    except Exception as exc:
        receipt['error'] = str(exc)
        raise
    finally:
        if desktop:
            desktop.close()
        try:
            snapshot.verify_unchanged()
            receipt['globalStateUnchanged'] = True
            receipt['passed'] = receipt.get('behaviorPassed', False)
        except Exception as exc:
            receipt['passed'] = False
            receipt['globalStateUnchanged'] = False
            receipt['isolationError'] = str(exc)
            raise
        finally:
            (args.output/'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
            for name in ('browser','profile'):
                for attempt in range(10):
                    try:
                        shutil.rmtree(args.output/name)
                        break
                    except FileNotFoundError:
                        break
                    except OSError:
                        if attempt == 9:
                            raise
                        time.sleep(.5)
    print(json.dumps(receipt, indent=2))


if __name__ == '__main__':
    main()
