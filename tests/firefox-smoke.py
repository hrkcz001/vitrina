"""Native chrome acceptance against an isolated Firefox Marionette profile."""
import argparse
from marionette_driver.marionette import Marionette

parser = argparse.ArgumentParser()
parser.add_argument('--port', type=int, default=2829)
parser.add_argument('--case', choices=['bookmarks', 'downloads', 'lifecycle'], default='downloads')
args = parser.parse_args()
m = Marionette(port=args.port)
m.start_session()
try:
    m.set_context('chrome')
    if args.case == 'bookmarks':
        result = m.execute_async_script('''
          const done = arguments[arguments.length - 1];
          (async () => {
            const guid = (await PlacesUtils.bookmarks.insert({
              parentGuid: PlacesUtils.bookmarks.toolbarGuid,
              title: 'Vitrina native acceptance bookmark',
              url: 'https://example.test/vitrina-native-acceptance'
            })).guid;
            try {
              await new Promise(resolve => setTimeout(resolve, 500));
              const items = document.getElementById('PlacesToolbarItems');
              const item = [...(items?.children || [])].find(el => el._placesNode?.bookmarkGuid === guid);
              const plus = document.getElementById('vitrina-bookmarks-add-row');
              done({
                guid,
                rows: items?.getAttribute('data-vitrina-bookmark-rows'),
                rowCount: items?.style.getPropertyValue('--vitrina-bookmark-rows'),
                itemRow: item?.style.getPropertyValue('grid-row'),
                nativeOrder: item?._placesNode?.bookmarkGuid === guid,
                plus: !!plus,
                plusOutsideItems: !!plus && !items.contains(plus)
              });
            } finally {
              await PlacesUtils.bookmarks.remove(guid);
            }
          })().catch(error => done({error: String(error)}));
        ''')
        assert result.get('rows') == 'true' and result.get('rowCount') == '2', result
        assert result.get('nativeOrder') and result.get('itemRow') == '1', result
        assert result.get('plus') and result.get('plusOutsideItems'), result
        print('PASS bookmarks: native Places item rendered in explicit rows with separate add control')
        raise SystemExit(0)
    if args.case == 'lifecycle':
        result = m.execute_async_script('''
          const done = arguments[arguments.length - 1];
          const {AddonManager} = ChromeUtils.importESModule('resource://gre/modules/AddonManager.sys.mjs');
          AddonManager.getAddonByID('vitrina@local').then(addon => {
            const theme = getComputedStyle(document.documentElement).getPropertyValue('--vitrina-theme').trim();
            window.windowUtils.removeSheetUsingURIString(`chrome://vitrina/content/${theme}.css?v=${addon.version}`, window.windowUtils.USER_SHEET);
            window.dispatchEvent(new Event('focus'));
            setTimeout(() => done({theme, restored:getComputedStyle(document.documentElement).getPropertyValue('--vitrina-theme').trim()}), 250);
          });
        ''')
        assert result['theme'] and result['restored'] == result['theme'], result
        print('PASS lifecycle: focus restores a deliberately removed USER_SHEET')
        raise SystemExit(0)
    result = m.execute_script('''
      const button = document.getElementById('downloads-button');
      return {parent: button?.parentNode.id, native: !!button?.querySelector('#downloads-indicator-anchor')};
    ''')
    assert result['parent'] == 'min-right-flyout', result
    assert result['native'], result
    m.execute_script("document.getElementById('PanelUI-menu-button').dispatchEvent(new MouseEvent('mousedown', {button:0, bubbles:true}));")
    result = m.execute_async_script('''
      const done = arguments[arguments.length - 1];
      setTimeout(() => {
        const button = document.getElementById('downloads-button');
        const r = button.getBoundingClientRect();
        done({width:r.width, height:r.height, hidden:button.hidden, open:document.documentElement.getAttribute('right-menu-open')});
      }, 250);
    ''')
    assert result['open'] == 'true' and result['width'] > 0 and result['height'] > 0, result
    result = m.execute_async_script('''
      const done = arguments[arguments.length - 1];
      document.getElementById('downloads-button').dispatchEvent(new MouseEvent('mousedown', {button:0, bubbles:true}));
      setTimeout(() => {
        document.dispatchEvent(new MouseEvent('mousemove', {clientX:1000, clientY:240, bubbles:true}));
        setTimeout(() => done({panel:document.getElementById('downloadsPanel')?.state, menu:document.documentElement.getAttribute('right-menu-open')}), 50);
      }, 350);
    ''')
    assert result['panel'] == 'open' and result['menu'] == 'true', result
    m.execute_script("window.DownloadsPanel.hidePanel();")
    print('PASS downloads: native panel opens and keeps the flyout anchor visible')
finally:
    m.delete_session()
