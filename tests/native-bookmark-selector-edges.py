"""Live selector edge regressions in a disposable Firefox distribution/profile."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import sys
import time

SPEC = importlib.util.spec_from_file_location(
    "bookmark_pages", Path(__file__).with_name("native-bookmark-pages.py")
)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Cannot load bookmark-page acceptance helpers")
pages = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pages)


def measure(ui, rows):
    return ui.js("""
      const tabs=document.getElementById('vitrina-bookmarks-page-tabs');
      const actions=document.getElementById('vitrina-bookmarks-page-actions');
      const toolbar=document.getElementById('PersonalToolbar');
      return {tabs:{rect:tabs.getBoundingClientRect().toJSON(),clientHeight:tabs.clientHeight,
          offsetHeight:tabs.offsetHeight,scrollWidth:tabs.scrollWidth,clientWidth:tabs.clientWidth},
        toolbar:toolbar.getBoundingClientRect().toJSON(),
        actionRow:actions.getBoundingClientRect().toJSON(),
        actions:[...actions.children].filter(e=>!e.hidden).map(e=>({id:e.id,rect:e.getBoundingClientRect().toJSON()})),
        bottom:[...tabs.children].filter((e,i)=>i%arguments[0]===arguments[0]-1).slice(0,2).map(e=>{
          const r=e.getBoundingClientRect(),t=document.elementFromPoint(r.x+r.width/2,r.bottom-2);
          return {id:e.id,rect:r.toJSON(),edgeHit:t===e||e.contains(t),hit:t?.id};})};
    """, [rows])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', type=Path, required=True)
    parser.add_argument('--xpi', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    browser = args.browser.resolve(strict=True)
    package = pages.validate_xpi(args.xpi)
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    pages.require(not out.is_relative_to(browser.parent), 'Output must be outside source Firefox')
    native = pages.native
    native.copy_distribution_with_hardlinks(browser.parent, out / 'browser')
    (out / 'browser/distribution/policies.json').write_text(
        json.dumps({'policies': {'DisableAppUpdate': True}}), encoding='utf-8')
    native.write_profile_prefs(out / 'profile')
    with (out / 'profile/user.js').open('a', encoding='utf-8') as stream:
        stream.write('user_pref("browser.toolbars.bookmarks.visibility", "always");\n')
        stream.write('user_pref("widget.windows.overlay-scrollbars.enabled", false);\n')
    snapshot = native.GlobalFirefoxSnapshot(out)
    receipt = {'passed': False, 'xpiSHA256': package['sha256'], 'cases': [], 'errors': [],
               'checks': [], 'pointerInputs': [], 'screenshots': []}
    try:
        with native.NativeFirefox(out / 'browser/firefox.exe', out / 'profile', out / 'firefox.log', 90) as instance:
            ui = pages.UI(instance, out, receipt, time.monotonic() + 180)
            pages.install(ui, package)
            ui.wait("return !!document.getElementById('vitrina-bookmarks-page-0')")
            receipt['engine'] = ui.js('return {version:Services.appinfo.version,buildID:Services.appinfo.appBuildID}')
            popup = ui.js("return WebExtensionPolicy.getByID('vitrina@local').getURL('popup/popup.html')")
            ui.m.set_context('content')
            ui.m.navigate(popup)
            ui.wait("return document.documentElement.dataset.vitrinaPopupReady==='true'")
            for theme in ('ink', 'gloss'):
                ui.m.find_element('id', 'theme-' + theme).click()
                ui.m.set_context('chrome')
                ui.wait("return getComputedStyle(document.documentElement).getPropertyValue('--vitrina-theme').trim()===arguments[0]", [theme])
                for rows, count in ((1, 2), (1, 12), (3, 12)):
                    ui.js("""
                      const p=window.__bookmarkPagesProbe,s={version:2,rowCount:arguments[0],pageCount:arguments[1],
                        activePage:arguments[1]-1,rows:{},columns:{},pages:{}};
                      p.order().forEach((g,i)=>{s.rows[g]=0;s.columns[g]=i;});
                      Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',JSON.stringify(s));
                    """, [rows, count])
                    ui.wait("return document.querySelectorAll('#vitrina-bookmarks-page-tabs > toolbarbutton').length===arguments[0]", [count])
                    ui.settle()
                    data = {'theme': theme, 'rows': rows, 'count': count, **measure(ui, rows)}
                    receipt['cases'].append(data)
                    ui.capture(f'{theme}-{rows}-rows-{count}-pages')
                    pages.require(data['actionRow']['left'] >= data['tabs']['rect']['right'] + 4 - .5,
                                  f'{theme}: page actions are not beside the selector block')
                    pages.require(abs(data['toolbar']['height'] - rows * 28) < .5,
                                  f'{theme}: selectors or actions increased bookmark toolbar height')
                    if rows == 1 and count == 2:
                        valid = len(data['actions']) == 2 and all(
                            abs(c['rect']['width'] - 24) < .5 and abs(c['rect']['height'] - 24) < .5 and
                            c['rect']['bottom'] <= data['toolbar']['bottom'] for c in data['actions'])
                        if not valid:
                            receipt['errors'].append(f'{theme}: one-row actions must both be usable 24px squares')
                        else:
                            ui.click('vitrina-bookmarks-remove-page')
                            ui.wait("return window.__bookmarkPagesProbe.state().pageCount===1")
                            ui.click('vitrina-bookmarks-add-page')
                            ui.wait("return window.__bookmarkPagesProbe.state().pageCount===2")
                    else:
                        tabs = data['tabs']
                        if rows == 1:
                            pages.require(tabs['scrollWidth'] > tabs['clientWidth'], 'Overflow fixture did not actually overflow')
                        else:
                            pages.require(tabs['scrollWidth'] == tabs['clientWidth'], 'Twelve three-row selectors must fit without horizontal overflow')
                        if not all(c['edgeHit'] for c in data['bottom']):
                            receipt['errors'].append(f'{theme}: horizontal selector scrollbar clips the final row edge')
                        else:
                            ui.click(data['bottom'][0]['id'])
                            ui.wait("return window.__bookmarkPagesProbe.state().activePage===arguments[0]", [rows-1])
                    ui.receipt['checks'].append(f'{theme}: measured {rows}-row selector edge case')
                ui.m.set_context('content')
        pages.require(not receipt['errors'], '; '.join(receipt['errors']))
        receipt['passed'] = True
    finally:
        snapshot.verify_unchanged()
        receipt['globalStateUnchanged'] = True
        (out / 'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    print(json.dumps({'passed': receipt['passed'], 'cases': len(receipt['cases']), 'output': str(out)}))


if __name__ == '__main__':
    main()
