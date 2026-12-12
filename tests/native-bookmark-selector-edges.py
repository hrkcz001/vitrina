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
      const pagePlus=document.getElementById('vitrina-bookmarks-add-page');
      const pageMinus=document.getElementById('vitrina-bookmarks-remove-page');
      const menu=document.getElementById('vitrina-bookmarks-page-menu');
      const tabStyle=getComputedStyle(tabs),toolbarStyle=getComputedStyle(toolbar);
      return {tabs:{rect:tabs.getBoundingClientRect().toJSON(),clientHeight:tabs.clientHeight,
          offsetHeight:tabs.offsetHeight,scrollWidth:tabs.scrollWidth,clientWidth:tabs.clientWidth},
        toolbar:toolbar.getBoundingClientRect().toJSON(),
        actions:{rect:actions.getBoundingClientRect().toJSON(),display:getComputedStyle(actions).display,
          children:[...actions.children].map(e=>({id:e.id,rect:e.getBoundingClientRect().toJSON(),position:getComputedStyle(e).position}))},
        pagePlus:{rect:pagePlus.getBoundingClientRect().toJSON(),position:getComputedStyle(pagePlus).position,
          bottom:getComputedStyle(pagePlus).bottom,
          visibleWidth:Math.max(0,Math.min(pagePlus.getBoundingClientRect().right,toolbar.getBoundingClientRect().right)-
            Math.max(pagePlus.getBoundingClientRect().left,toolbar.getBoundingClientRect().left))},
        pageMenu:{id:menu.id,tag:pageMinus.localName,label:pageMinus.getAttribute('label'),parent:pageMinus.parentNode.id,
          outsideToolbar:!toolbar.contains(pageMinus),context:menu.id},
        selectorStyle:{display:tabStyle.display,flow:tabStyle.gridAutoFlow,align:tabStyle.alignItems,
          pageSize:parseFloat(tabStyle.getPropertyValue('--vitrina-bookmark-page-size')),
          iconSize:parseFloat(toolbarStyle.getPropertyValue('--vitrina-bookmark-icon-size')),
          rowGap:parseFloat(tabStyle.rowGap),columnGap:parseFloat(tabStyle.columnGap),rowHeight:parseFloat(toolbarStyle.getPropertyValue('--vitrina-bookmark-row-height'))},
        bottom:[...tabs.children].filter((e,i)=>i%arguments[0]===arguments[0]-1).slice(0,2).map(e=>{
          const r=e.getBoundingClientRect(),t=document.elementFromPoint(r.x+r.width/2,r.bottom-2);
          return {id:e.id,rect:r.toJSON(),edgeHit:t===e||e.contains(t),hit:t?.id,
            context:e.getAttribute('context')};})};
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
            receipt['runtime'] = pages.install(ui, package)
            ui.wait("return !!document.getElementById('vitrina-bookmarks-page-0')")
            inserted = ui.m.execute_async_script("""
              const done=arguments[arguments.length-1];
              (async()=>{
                const {PlacesUtils}=ChromeUtils.importESModule('resource://gre/modules/PlacesUtils.sys.mjs');
                const guids=[];
                for(let i=0;i<3;i++)guids.push((await PlacesUtils.bookmarks.insert({
                  parentGuid:PlacesUtils.bookmarks.toolbarGuid,title:'Selector edge fixture '+i,
                  url:'https://example.test/selector-edges/'+i})).guid);
                return guids;
              })().then(done,e=>done({error:String(e)}));
            """)
            pages.require(isinstance(inserted, list) and len(inserted) == 3, f'Native fixture insertion failed: {inserted}')
            ui.wait("return arguments[0].every(g=>window.__bookmarkPagesProbe.order().includes(g))", [inserted])
            receipt['engine'] = ui.js('return {version:Services.appinfo.version,buildID:Services.appinfo.appBuildID}')
            popup = ui.js("return WebExtensionPolicy.getByID('vitrina@local').getURL('popup/popup.html')")
            ui.m.set_context('content')
            ui.m.navigate(popup)
            ui.wait("return document.documentElement.dataset.vitrinaPopupReady==='true'")
            for theme in ('ink', 'gloss'):
                ui.m.find_element('id', 'theme-' + theme).click()
                ui.m.set_context('chrome')
                ui.wait("return getComputedStyle(document.documentElement).getPropertyValue('--vitrina-theme').trim()===arguments[0]", [theme])
                for rows, count, constrained in ((1, 2, False), (1, 12, False), (1, 12, True), (3, 12, False)):
                    # Smaller themed selectors fit naturally at twelve pages.
                    # Constrain only the native test window to exercise overflow.
                    ui.m.set_window_rect(width=600 if constrained else 1366, height=768)
                    ui.js("""
                      const p=window.__bookmarkPagesProbe,s={version:2,rowCount:arguments[0],pageCount:arguments[1],
                        activePage:arguments[1]-1,rows:{},columns:{},pages:{}};
                      p.order().forEach((g,i)=>{s.rows[g]=0;s.columns[g]=i;});
                      Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',JSON.stringify(s));
                    """, [rows, count])
                    ui.wait("return document.querySelectorAll('#vitrina-bookmarks-page-tabs > toolbarbutton').length===arguments[0]", [count])
                    ui.settle()
                    ui.park_pointer()
                    data = {'theme': theme, 'rows': rows, 'count': count, 'constrained': constrained, **measure(ui, rows)}
                    receipt['cases'].append(data)
                    ui.capture(f'{theme}-{rows}-rows-{count}-pages' + ('-overflow' if constrained else ''))
                    # The left plus is only 6px from the toolbar edge while
                    # selector zero is the first 18px control. Start parked,
                    # then prove a trusted selector click is not intercepted.
                    ui.park_pointer()
                    ui.click('vitrina-bookmarks-page-0')
                    ui.wait("return window.__bookmarkPagesProbe.state().activePage===0")
                    if count > 1:
                        ui.click(f'vitrina-bookmarks-page-{count - 1}')
                        ui.wait("return window.__bookmarkPagesProbe.state().activePage===arguments[0]", [count - 1])
                    for selector in ('vitrina-bookmarks-page-0', f'vitrina-bookmarks-page-{count - 1}'):
                        ui.reveal_plus('vitrina-bookmarks-add-page')
                        ui.click(selector, preserve_pointer=True)
                        ui.wait('return window.__bookmarkPagesProbe.state().activePage===arguments[0]',
                                [int(selector.rsplit('-', 1)[1])])
                        ui.reveal_plus('vitrina-bookmarks-add-page')
                        ui.open_page_menu(selector, preserve_pointer=True)
                        ui.close_page_menu()
                    receipt.setdefault('selectorEdgeClicks', []).append({
                        'theme': theme, 'rows': rows, 'count': count,
                        'selector': 'vitrina-bookmarks-page-0', 'startedParked': True,
                    })
                    pages.require(data['actions']['display'] == 'contents' and
                                  data['selectorStyle']['display'] == 'grid' and
                                  data['selectorStyle']['flow'] == 'column' and
                                  data['selectorStyle']['align'] == 'center' and
                                  data['selectorStyle']['pageSize'] == data['selectorStyle']['iconSize'] and
                                  data['selectorStyle']['iconSize'] in (16, 18) and
                                  data['selectorStyle']['rowGap'] == 0 and data['selectorStyle']['columnGap'] == 4 and
                                  data['selectorStyle']['rowHeight'] == 28,
                                  f'{theme}: selector grid/action edge contract changed')
                    pages.require(abs(data['toolbar']['height'] - rows * 28) < .5,
                                  f'{theme}: selectors or actions increased bookmark toolbar height')
                    if rows == 1 and count == 2:
                        valid = data['actions']['display'] == 'contents' and len(data['actions']['children']) == 1 and \
                            data['actions']['children'][0]['id'] == 'vitrina-bookmarks-add-page' and \
                            data['pagePlus']['position'] == 'absolute' and data['pagePlus']['visibleWidth'] >= 3 and \
                            abs(data['pagePlus']['rect']['bottom'] - (data['toolbar']['bottom'] - 2)) < .5 and \
                            data['pageMenu']['tag'] == 'menuitem' and data['pageMenu']['label'] == 'Remove empty bookmark page' and \
                            data['pageMenu']['parent'] == data['pageMenu']['context'] and data['pageMenu']['outsideToolbar']
                        if not valid:
                            receipt['errors'].append(f'{theme}: one-row edge plus/context-menu contract failed')
                        else:
                            ui.click('vitrina-bookmarks-remove-page')
                            ui.wait("return window.__bookmarkPagesProbe.state().pageCount===1")
                            ui.click('vitrina-bookmarks-add-page')
                            ui.wait("return window.__bookmarkPagesProbe.state().pageCount===2")
                    else:
                        tabs = data['tabs']
                        if constrained:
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


# Run with: python -m unittest tests/native-bookmark-selector-edges.py -v
import unittest
import inspect
from types import SimpleNamespace


class TrustedInputHelperTests(unittest.TestCase):
    def helper(self, control_id):
        ui = pages.UI.__new__(pages.UI)
        steps = []
        find_calls = []
        ui.receipt = {'pointerInputs': []}
        ui.park_pointer = lambda: steps.append(('park', control_id))
        ui.reveal_plus = lambda value: steps.append(('reveal', value))
        ui.open_page_menu = lambda: (steps.append(('menu', control_id)) or
                                     {'disabled': False, 'raw': 'before',
                                      'documentHit': {'hit': False}})
        ui.settle = lambda: steps.append(('settle', control_id))
        ui.wait = lambda *args, **kwargs: True
        ui.m = SimpleNamespace(actions=SimpleNamespace(
            perform=lambda value: steps.append(('pointer', value))),
            find_element=lambda *args: (find_calls.append(args) or SimpleNamespace(
                click=lambda: steps.append(('native-menu-click', control_id)))))
        ui.find_calls = find_calls

        def js(script, values=()):
            if 'events.slice' in script:
                return [{'id': control_id, 'type': 'command', 'trusted': True}]
            if 'events.length' in script:
                steps.append(('hit', control_id))
                return {'x': 12, 'y': 14, 'width': 24, 'height': 24, 'display': 'flex',
                        'visibility': 'visible', 'disabled': False, 'hit': True, 'start': 0}
            if 'events' in script:
                return []
            steps.append(('hit', control_id))
            return {'x': 12, 'y': 14, 'width': 24, 'height': 24, 'display': 'flex',
                    'visibility': 'visible', 'disabled': False, 'hit': True, 'start': 0}

        ui.js = js
        return ui, steps

    def test_each_plus_is_revealed_before_its_hit_point_is_measured(self):
        for control_id in ('vitrina-bookmarks-add-page', 'vitrina-bookmarks-add-row'):
            with self.subTest(control=control_id):
                ui, steps = self.helper(control_id)
                ui.click(control_id)
                self.assertEqual(steps[0], ('reveal', control_id))
                self.assertEqual(steps[1], ('hit', control_id))
                self.assertTrue(ui.receipt['pointerInputs'][0]['events'][0]['trusted'])

    def test_first_selector_click_is_parked_before_hit_testing(self):
        control_id = 'vitrina-bookmarks-page-0'
        ui, steps = self.helper(control_id)
        ui.click(control_id)
        self.assertEqual(steps[0], ('park', control_id))
        self.assertEqual(steps[1], ('hit', control_id))
        self.assertTrue(ui.receipt['pointerInputs'][0]['events'][0]['trusted'])

    def test_page_removal_opens_native_context_menu_before_measuring_menuitem(self):
        control_id = 'vitrina-bookmarks-remove-page'
        ui, steps = self.helper(control_id)
        ui.click(control_id)
        self.assertEqual(steps[0], ('menu', control_id))
        self.assertEqual(steps[1], ('native-menu-click', control_id))
        self.assertEqual(steps[2], ('settle', control_id))
        self.assertFalse(ui.receipt['pointerInputs'][0]['popupDocumentHit']['hit'])
        self.assertEqual(ui.find_calls, [('id', control_id)])
        source = inspect.getsource(pages.UI.open_page_menu)
        self.assertIn("'button': 2", source)
        self.assertIn("menu.state!=='open'", source)

    def test_probe_retains_menuitem_activation_evidence(self):
        self.assertIn("'menuitem'", pages.PROBE)


def fixture_rect(x, y, width, height):
    return {'x': x, 'y': y, 'left': x, 'right': x + width, 'top': y,
            'bottom': y + height, 'width': width, 'height': height}


class GeometryHelperTests(unittest.TestCase):
    def helper(self, data):
        ui = pages.UI.__new__(pages.UI)
        ui.receipt = {}
        ui.js = lambda *args: data
        ui.park_pointer = lambda: None
        ui.reveal_plus = lambda *args: {'rect': fixture_rect(0, 86, 24, 24),
                                      'position': 'absolute', 'bottom': '2px', 'border': '0px', 'hit': True}
        return ui

    def test_row_plus_is_a_rounded_edge_overlay_not_an_upward_tab(self):
        data = {'rect': fixture_rect(976, 86, 24, 24), 'size': 24, 'rowHeight': 28,
                'toolbar': fixture_rect(0, 0, 1000, 112), 'grid': fixture_rect(976, 0, 24, 112),
                'minus': [], 'rows': '4', 'hit': True, 'position': 'absolute', 'bottom': '2px',
                'clipPath': 'none', 'pointerEvents': 'none', 'transform': 'none',
                'fontSize': 18, 'labelTop': '-1px', 'labelTransform': 'none', 'toolbarHeight': 112,
                'controls': [
                    {'id': 'vitrina-bookmarks-add-page', 'rect': fixture_rect(-21, 86, 24, 24),
                     'hit': True, 'position': 'absolute', 'visibleWidth': 3, 'pointerEvents': 'none',
                     'background': 'rgb(19, 19, 24)', 'fontSize': 18, 'labelTop': '-1px', 'labelTransform': 'none'},
                    {'id': 'vitrina-bookmarks-add-row', 'rect': fixture_rect(997, 86, 24, 24),
                     'hit': True, 'position': 'absolute', 'visibleWidth': 3, 'pointerEvents': 'none',
                     'background': 'rgb(19, 19, 24)', 'fontSize': 18, 'labelTop': '-1px', 'labelTransform': 'none'},
                ]}
        self.helper(data).row_add_geometry('edge overlay')

    def test_selectors_match_icon_size_and_full_height_row_centers_without_action_rail(self):
        data = {'container': fixture_rect(8, 0, 40, 112), 'parent': fixture_rect(8, 0, 992, 112),
                'grid': fixture_rect(56, 0, 920, 112), 'tabs': fixture_rect(8, 0, 40, 112),
                'toolbar': fixture_rect(0, 0, 1000, 112), 'actions': fixture_rect(0, 0, 0, 0),
                'display': 'grid', 'flow': 'column', 'align': 'center', 'size': 18, 'iconSize': 18,
                'rowHeight': 28, 'rowGap': 0, 'columnGap': 4, 'actionSize': 24,
                'actionsDisplay': 'contents', 'actionIds': ['vitrina-bookmarks-add-page'],
                'pagePlus': {'rect': fixture_rect(-21, 86, 24, 24), 'position': 'absolute', 'visibleWidth': 3},
                'menu': {'tag': 'menuitem', 'parent': 'vitrina-bookmarks-page-menu', 'context': 'vitrina-bookmarks-page-menu', 'outsideToolbar': True},
                'controls': [{'id': f'vitrina-bookmarks-page-{i}',
                              'rect': fixture_rect(8 + (i // 4) * 22, 5 + (i % 4) * 28, 18, 18),
                              'hit': True, 'border': '1px', 'context': 'vitrina-bookmarks-page-menu'}
                             for i in range(6)]}
        self.helper(data).selector_geometry(4, 6)


if __name__ == '__main__':
    main()
