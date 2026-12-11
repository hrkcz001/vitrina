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
  controls:ids.map(id=>{const e=document.getElementById(id),r=e.getBoundingClientRect();
    const p=getComputedStyle(e,'::before'),label=e.querySelector('.toolbarbutton-text');
    const hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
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
    pages.require(abs(a['rect']['top'] - b['rect']['top']) < .5,
                  f"Bookmark plus controls have different heights: page={a['rect']['top']} row={b['rect']['top']}")
    for edge in ('top', 'bottom'):
        pages.require(abs(a['label'][edge] - b['label'][edge]) < .5,
                      f"Plus glyph {edge} bounds differ: {a['label']} vs {b['label']}")
    pages.require(a['glyphFont'] == b['glyphFont'],
                  f"Plus glyph typography differs despite equal slots: {a['glyphFont']} vs {b['glyphFont']}")
    for control in data['controls']:
        r = control['rect']
        pages.require(control['hit'] and abs(r['width'] - 24) < .5 and abs(r['height'] - 24) < .5,
                      f"Plus slot must remain a usable 24px square: {control}")
        pages.require(control['clipPath'] != 'none' and control['pointerEvents'] == 'none',
                      f"Plus tab must have a shaped, pointer-transparent paint layer: {control}")
        pages.require(r['bottom'] <= data['toolbar']['bottom'] + .5,
                      'An upward fallback must remain inside the bookmark toolbar')
        pages.require(abs(control['label']['x'] + control['label']['width']/2 - (r['x'] + r['width']/2)) < .5,
                      'Plus glyph is not horizontally centered')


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
                        check_geometry(data)
                        receipt['checks'].append(f'{theme}: aligned shaped plus slots at {rows} rows and {count} pages')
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
