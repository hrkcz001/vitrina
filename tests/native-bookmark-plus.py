"""Measure, hit-test and capture aligned bookmark add controls in isolated Firefox.

Use --probe-only before CSS edits. --probe-downward is diagnostic-only and
requires --probe-only; it temporarily moves the controls below the toolbar in the
disposable window to inspect chrome/content clipping.
Screenshots require separate visual review; a DOM pass is not a pixel pass.
"""
from __future__ import annotations
import argparse
import importlib.util
import json
from pathlib import Path
import time

SPEC = importlib.util.spec_from_file_location('bookmark_pages', Path(__file__).with_name('native-bookmark-pages.py'))
if SPEC is None or SPEC.loader is None:
    raise RuntimeError('Cannot load bookmark-page acceptance helpers')
pages = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pages)

MEASURE = r"""
const rect=e=>e.getBoundingClientRect().toJSON();
const chain=e=>{const result=[];for(let n=e;n?.nodeType===1;n=n.parentElement){
  const s=getComputedStyle(n);result.push({id:n.id,tag:n.localName,rect:rect(n),
    display:s.display,position:s.position,overflowX:s.overflowX,overflowY:s.overflowY,
    clipPath:s.clipPath,background:s.backgroundColor,zIndex:s.zIndex});}return result;};
const ids=['vitrina-bookmarks-add-page','vitrina-bookmarks-add-row'];
return {rows:Number(document.getElementById('PlacesToolbarItems').style.getPropertyValue('--vitrina-bookmark-rows')),
  rowHeight:parseFloat(getComputedStyle(document.getElementById('PersonalToolbar')).getPropertyValue('--vitrina-bookmark-row-height')),
  toolbar:rect(document.getElementById('PersonalToolbar')),
  places:rect(document.getElementById('PlacesToolbar')),
  items:rect(document.getElementById('PlacesToolbarItems')),
  tabs:rect(document.getElementById('vitrina-bookmarks-page-tabs')),
  actions:rect(document.getElementById('vitrina-bookmarks-page-actions')),
  nativeIcon:(()=>{const e=[...document.querySelectorAll('#PlacesToolbarItems > .bookmark-item')].find(e=>getComputedStyle(e).display!=='none')?.querySelector('.toolbarbutton-icon');return e ? rect(e) : null;})(),
  selectors:[...document.querySelectorAll('#vitrina-bookmarks-page-tabs > toolbarbutton')].map(e=>({id:e.id,rect:rect(e)})),
  controls:ids.map(id=>{const e=document.getElementById(id),r=e.getBoundingClientRect();
    const p=getComputedStyle(e,'::before'),label=e.querySelector('.toolbarbutton-text');
    const x=id==='vitrina-bookmarks-add-page' ? Math.max(r.left,0)+2 : Math.min(r.right,innerWidth)-2;
    const hit=document.elementFromPoint(x,r.y+r.height/2);
    return {id,rect:rect(e),label:rect(label),hit:hit===e||e.contains(hit),hitId:hit?.id,
      clipPath:p.clipPath,paintTransform:p.transform,background:p.backgroundColor,
      glyphFont:{family:getComputedStyle(label).fontFamily,weight:getComputedStyle(label).fontWeight,
        size:getComputedStyle(label).fontSize,lineHeight:getComputedStyle(label).lineHeight,
        alignContent:getComputedStyle(label).alignContent,verticalAlign:getComputedStyle(label).verticalAlign},
      pointerEvents:p.pointerEvents,chain:chain(e)};})};
"""


def check_geometry(data):
    a, b = data['controls']
    pages.require(abs(data['toolbar']['height'] - data['rows'] * data['rowHeight']) < .5,
                  f"Toolbar gained height beyond its fixed bookmark rows: {data['toolbar']['height']}")
    icon = data['nativeIcon']
    if icon is not None:
        for index, selector in enumerate(data['selectors']):
            r = selector['rect']
            expected_top = icon['top'] + index % data['rows'] * data['rowHeight']
            pages.require(abs(r['top'] - expected_top) < .5 and abs(r['height'] - icon['height']) < .5,
                          f"Page selector does not match the ordinary bookmark icon inset: {selector}; icon={icon}")
    pages.require(abs(a['rect']['top'] - b['rect']['top']) < .5,
                  f"Bookmark plus controls have different heights: page={a['rect']['top']} row={b['rect']['top']}")
    for edge in ('top', 'bottom'):
        pages.require(abs(a['label'][edge] - b['label'][edge]) < .5,
                      f"Plus glyph {edge} bounds differ: {a['label']} vs {b['label']}")
    pages.require(a['glyphFont'] == b['glyphFont'],
                  f"Plus glyph typography differs despite equal slots: {a['glyphFont']} vs {b['glyphFont']}")
    for control in data['controls']:
        r = control['rect']
        pages.require(abs(r['width'] - 24) < .5 and abs(r['height'] - 24) < .5,
                      f"Plus slot must remain a 24px square: {control}")
        pages.require(control['pointerEvents'] == 'none', 'Plus paint must never intercept input')
        pages.require(abs(r['bottom'] - (data['toolbar']['bottom'] - 2)) < .5,
                      'Edge plus must stay 2px above the lower bookmark edge')
        pages.require(abs(control['label']['x'] + control['label']['width']/2 - (r['x'] + r['width']/2)) < .5,
                      'Plus glyph is not horizontally centered')


def move_pointer(ui, x, y):
    ui.m.actions.perform([{'type': 'pointer', 'id': 'mouse', 'parameters': {'pointerType': 'mouse'},
                           'actions': [{'type': 'pointerMove', 'duration': 0, 'origin': 'viewport',
                                        'x': round(x), 'y': round(y)}]}])
    time.sleep(.2)
    ui.settle()


def check_edges(ui, data, label):
    toolbar = data['toolbar']
    move_pointer(ui, toolbar['width']/2, toolbar['bottom'] + 30)
    peek = ui.js(MEASURE)
    for control in peek['controls']:
        r = control['rect']
        visible = max(0, min(r['right'], toolbar['right']) - max(r['left'], toolbar['left']))
        pages.require(abs(visible - 3) < .5, f"Plus should peek only 3px: {control}")
    ui.capture(label + '-peek')
    first = peek['selectors'][0]['rect']
    move_pointer(ui, first['x'] + first['width']/2, first['y'] + first['height']/2)
    pages.require(ui.js("""
      const e=document.getElementById('vitrina-bookmarks-page-0'),r=e.getBoundingClientRect();
      const hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
      return e===hit||e.contains(hit);
    """), 'Approaching the first page selector reveals a plus on top of its hit target')
    move_pointer(ui, toolbar['width']/2, toolbar['bottom'] + 30)
    for index, side in enumerate(('left', 'right')):
        x = toolbar['left'] + 4 if side == 'left' else toolbar['right'] - 4
        move_pointer(ui, x, toolbar['bottom'] - 14)
        revealed = ui.js(MEASURE)
        control = revealed['controls'][index]
        pages.require(control['hit'], f"Revealed {side} plus is not hit-testable: {control}")
        r = control['rect']
        pages.require(abs(r[side] - toolbar[side]) < .5, f"Revealed {side} plus must reach the window edge: {r}")
        ui.capture(label + '-' + side + '-reveal')
        if side == 'left':
            # Do not park between reveal and selector approach: that would hide
            # the overlay and miss a hover-latched hit interception regression.
            move_pointer(ui, first['x'] + first['width']/2, first['y'] + first['height']/2)
            pages.require(ui.js("""
              const e=document.getElementById('vitrina-bookmarks-page-0'),r=e.getBoundingClientRect();
              const hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
              return e===hit||e.contains(hit);
            """), 'Revealed page plus steals the first selector on the continuous edge-to-selector trajectory')
        for key in ('x', 'y', 'width', 'height'):
            pages.require(abs(revealed['items'][key] - data['items'][key]) < .5,
                          f"Plus reveal moved the bookmark grid: {key}")
    move_pointer(ui, toolbar['width']/2, toolbar['bottom'] + 30)
    ui.receipt['checks'].append(label + ': 3px edge peeks, proximity reveals and unchanged grid')


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', type=Path, required=True)
    parser.add_argument('--xpi', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--probe-only', action='store_true')
    parser.add_argument('--probe-downward', action='store_true')
    args = parser.parse_args(argv)
    if args.probe_downward and not args.probe_only:
        parser.error('--probe-downward requires --probe-only')
    return args


def main():
    args = parse_args()
    browser = args.browser.resolve(strict=True)
    package = pages.validate_xpi(args.xpi)
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    pages.require(not out.is_relative_to(browser.parent), 'Output must be outside source Firefox')
    native = pages.native
    native.copy_distribution_with_hardlinks(browser.parent, out / 'browser')
    (out / 'browser/distribution/policies.json').write_text(json.dumps({'policies': {'DisableAppUpdate': True}}), encoding='utf-8')
    native.write_profile_prefs(out / 'profile')
    with (out / 'profile/user.js').open('a', encoding='utf-8') as stream:
        stream.write('user_pref("browser.toolbars.bookmarks.visibility", "always");\n')
    guard = native.GlobalFirefoxSnapshot(out)
    receipt = {'passed': False, 'probeOnly': args.probe_only, 'xpiSHA256': package['sha256'],
               'checks': [], 'pointerInputs': [], 'screenshots': [], 'cases': []}
    try:
        with native.NativeFirefox(out / 'browser/firefox.exe', out / 'profile', out / 'firefox.log', 90) as instance:
            ui = pages.UI(instance, out, receipt, time.monotonic() + 240)
            receipt['runtime'] = pages.install(ui, package)
            ui.wait("return !!document.getElementById('vitrina-bookmarks-page-0')")
            ui.m.execute_async_script("""
              const done=arguments[arguments.length-1];
              (async()=>{
                const {PlacesUtils}=ChromeUtils.importESModule('resource://gre/modules/PlacesUtils.sys.mjs');
                for(let i=0;i<3;i++)await PlacesUtils.bookmarks.insert({parentGuid:PlacesUtils.bookmarks.toolbarGuid,
                  title:i===0 ? 'Long bookmark title '.repeat(120) : 'Plus control fixture '+i,
                  url:'https://example.test/plus/'+i});
                return true;
              })().then(done,e=>done({error:String(e)}));
            """)
            ui.wait("return window.__bookmarkPagesProbe.nodes().length>=3")
            receipt['engine'] = ui.js('return {version:Services.appinfo.version,buildID:Services.appinfo.appBuildID}')
            popup = ui.js("return WebExtensionPolicy.getByID('vitrina@local').getURL('popup/popup.html')")
            ui.m.set_context('content')
            ui.m.navigate(popup)
            ui.wait("return document.documentElement.dataset.vitrinaPopupReady==='true'")
            for theme in ('ink', 'gloss'):
                ui.m.find_element('id', 'theme-' + theme).click()
                ui.m.set_context('chrome')
                ui.wait("return getComputedStyle(document.documentElement).getPropertyValue('--vitrina-theme').trim()===arguments[0]", [theme])
                cases = ((2, 2),) if args.probe_only else ((1, 2), (2, 2), (3, 12), (12, 2))
                for rows, count in cases:
                    ui.js("Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows', JSON.stringify({version:2,rowCount:arguments[0],pageCount:arguments[1],activePage:0,rows:{},columns:{},pages:{}}));", [rows, count])
                    ui.wait("return document.querySelectorAll('#vitrina-bookmarks-page-tabs > toolbarbutton').length===arguments[0] && document.getElementById('PlacesToolbarItems').style.getPropertyValue('--vitrina-bookmark-rows')===String(arguments[1])", [count, rows])
                    ui.settle()
                    data = {'theme': theme, 'rows': rows, 'pages': count, **ui.js(MEASURE)}
                    receipt['cases'].append(data)
                    ui.capture(f'{theme}-{rows}-rows-{count}-pages')
                    if not args.probe_only:
                        pages.require(data['nativeIcon'] is not None, 'Occupied-page fixture must expose a real native bookmark icon')
                        check_geometry(data)
                        check_edges(ui, data, f'{theme}-{rows}-rows-{count}-pages')
                        pages.require(ui.js("return document.getElementById('vitrina-bookmarks-remove-page').localName==='menuitem' && !document.getElementById('PersonalToolbar').contains(document.getElementById('vitrina-bookmarks-page-menu'))"),
                                      'Page removal must not occupy any bookmark-toolbar space')
                        receipt['checks'].append(f'{theme}: selectors match native icon inset at {rows} rows and {count} pages')
                        ui.click('vitrina-bookmarks-page-1')
                        ui.wait('return window.__bookmarkPagesProbe.state().activePage===1')
                        empty = ui.js(MEASURE)
                        check_geometry(empty)
                        for key in ('x', 'y', 'width', 'height'):
                            pages.require(abs(empty['items'][key] - data['items'][key]) < .5,
                                          f'Page minus visibility or overflow moved the bookmark grid: {key}')
                        ui.capture(f'{theme}-{rows}-rows-empty-page')
                        receipt['checks'].append(f'{theme}: empty-page minus and hidden scroll range do not shift or resize bookmarks')
                        ui.click('vitrina-bookmarks-remove-page')
                        ui.wait('return window.__bookmarkPagesProbe.state().pageCount===arguments[0]', [count - 1])
                        check_geometry(ui.js(MEASURE))
                        ui.click('vitrina-bookmarks-add-page')
                        ui.wait('return window.__bookmarkPagesProbe.state().pageCount===arguments[0]', [count])
                        if count < 12:
                            ui.click('vitrina-bookmarks-add-page')
                            ui.wait('return window.__bookmarkPagesProbe.state().pageCount===arguments[0]', [count + 1])
                        if rows < 12:
                            ui.click('vitrina-bookmarks-add-row')
                            ui.wait('return window.__bookmarkPagesProbe.state().rowCount===arguments[0]', [rows + 1])
                            check_geometry(ui.js(MEASURE))
                if args.probe_downward:
                    ui.js(r"""
                      const toolbar=document.getElementById('PersonalToolbar').getBoundingClientRect();
                      let css='';
                      for(const id of ['vitrina-bookmarks-add-page','vitrina-bookmarks-add-row']){
                        const r=document.getElementById(id).getBoundingClientRect();
                        css+='#PlacesToolbar #'+id+'{transform:translateY('+(toolbar.bottom-r.top)+'px)!important;z-index:999!important;}';
                      }
                      const uri='data:text/css,'+encodeURIComponent(css);
                      window.windowUtils.loadSheetUsingURIString(uri,window.windowUtils.USER_SHEET);
                    """)
                    ui.settle()
                    receipt.setdefault('downwardProbe', []).append({'theme': theme, **ui.js(MEASURE)})
                    ui.capture(theme + '-downward-probe')
                    # End this experiment before switching themes or testing production.
                    break
                ui.m.set_context('content')
            if not args.probe_only:
                ui.m.set_context('chrome')
                ui.m.execute_async_script("""
                  const done=arguments[arguments.length-1];
                  const {PlacesUtils}=ChromeUtils.importESModule('resource://gre/modules/PlacesUtils.sys.mjs');
                  PlacesUtils.bookmarks.eraseEverything().then(()=>done(true),e=>done({error:String(e)}));
                """)
                ui.wait('return window.__bookmarkPagesProbe.nodes().length===0')
                for theme in ('ink', 'gloss'):
                    ui.m.set_context('content')
                    ui.m.find_element('id', 'theme-' + theme).click()
                    ui.m.set_context('chrome')
                    ui.wait("return getComputedStyle(document.documentElement).getPropertyValue('--vitrina-theme').trim()===arguments[0]", [theme])
                    ui.js("Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows', JSON.stringify({version:2,rowCount:1,pageCount:2,activePage:0,rows:{},columns:{},pages:{}}));")
                    ui.wait("return document.getElementById('PlacesToolbarItems').style.getPropertyValue('--vitrina-bookmark-rows')==='1'")
                    ui.settle()
                    data = {'theme': theme, 'emptyToolbar': True, **ui.js(MEASURE)}
                    receipt['cases'].append(data)
                    check_geometry(data)
                    check_edges(ui, data, theme + '-completely-empty-toolbar')
                    ui.click('vitrina-bookmarks-add-page')
                    ui.wait('return window.__bookmarkPagesProbe.state().pageCount===3')
                    ui.click('vitrina-bookmarks-add-row')
                    ui.wait('return window.__bookmarkPagesProbe.state().rowCount===2')
        guard.verify_unchanged()
        receipt['globalStateUnchanged'] = True
        receipt['passed'] = not args.probe_only
    except Exception as exc:
        receipt['error'] = repr(exc)
        raise
    finally:
        try:
            guard.verify_unchanged()
            receipt['globalStateUnchanged'] = True
        except Exception as exc:
            receipt['passed'] = False
            receipt['isolationError'] = repr(exc)
            raise
        finally:
            (out / 'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    print(json.dumps({'passed': receipt['passed'], 'probeOnly': args.probe_only, 'cases': len(receipt['cases']), 'output': str(out)}))


if __name__ == '__main__':
    main()
