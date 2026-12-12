"""Bookmark-page acceptance against an explicit XPI in isolated Firefox chrome.

Usage: python native-bookmark-pages.py --browser PATH/firefox.exe --xpi PATH.xpi
       [--previous-xpi OLD.xpi] --output NEW_DIRECTORY

Requires Windows and marionette_driver. Never builds/downloads packages or touches
an existing profile. Uses native-deployment.py for hard-link isolation, permanent
file installation, runtime hashes and the global Firefox snapshot. A six-minute
work deadline leaves time for browser shutdown within an eight-minute run.
Screenshots are evidence for separate visual review, not an automatic pixel pass.
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time

SPEC = importlib.util.spec_from_file_location(
    "native_bookmark_pages_deployment", Path(__file__).with_name("native-deployment.py")
)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Cannot load the native-deployment.py isolation helpers")
native = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(native)
PREF = "extensions.vitrina.bookmarks.rows"


def require(condition, message):
    # Remain fail-closed even when the caller uses python -O.
    if not condition:
        raise AssertionError(message)


def remaining(deadline, maximum=20):
    value = deadline - time.monotonic()
    if value < 1:
        raise TimeoutError("Bookmark-page acceptance exceeded its six-minute work deadline")
    return max(1, min(maximum, int(value)))


# Read-only instrumentation, except for test-owned listeners/references. No
# dispatched DOM events, replacement Places nodes or production-module patches.
PROBE = r"""
const old=window.__bookmarkPagesProbe;
if(old) old.dispose();
const p=window.__bookmarkPagesProbe={events:[],changes:[],refs:null};
p.items=()=>document.getElementById('PlacesToolbarItems');
p.view=()=>document.getElementById('personal-bookmarks')?._placesView || document.getElementById('PlacesToolbar')?._placesView;
p.root=()=>{const r=p.view()?._resultNode;if(!r)throw new Error('Authoritative native Places result unavailable');return r;};
p.order=()=>{const r=p.root();return Array.from({length:r.childCount},(_,i)=>r.getChild(i).bookmarkGuid);};
p.nodes=()=>[...p.items().children].filter(e=>e._placesNode);
p.button=g=>p.nodes().find(e=>e._placesNode.bookmarkGuid===g);
p.raw=()=>Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows','');
p.state=()=>JSON.parse(p.raw());
p.listener=e=>{
  const control=e.composedPath().find(n=>['toolbarbutton','menuitem'].includes(n?.localName) && n.id?.startsWith('vitrina-bookmarks-'));
  if(p.events.length<2000)p.events.push({type:e.type,trusted:e.isTrusted,id:control?.id||null,time:performance.now(),
    guid:e.target?._placesNode?.bookmarkGuid||null});
};
p.types=['mousemove','contextmenu','pointerdown','pointerup','click','command','dragstart','dragover','drop','wheel'];
for(const type of p.types)document.addEventListener(type,p.listener,true);
p.observer={observe(){p.changes.push({time:performance.now(),raw:p.raw()});}};
Services.prefs.addObserver('extensions.vitrina.bookmarks.rows',p.observer);
p.dispose=()=>{
  for(const type of p.types)document.removeEventListener(type,p.listener,true);
  Services.prefs.removeObserver('extensions.vitrina.bookmarks.rows',p.observer);
};
p.snapshot=()=>{
  const items=p.items(),nodes=p.nodes(),state=p.state();
  const buttons=[...document.querySelectorAll('#vitrina-bookmarks-page-tabs > toolbarbutton')];
  return {raw:p.raw(),state,order:p.order(),dom:nodes.map(e=>e._placesNode.bookmarkGuid),
    rowCount:items.style.getPropertyValue('--vitrina-bookmark-rows'),
    identities:p.refs ? nodes.every(e=>p.refs.get(e._placesNode.bookmarkGuid)===e && e.isConnected) : null,
    selectors:buttons.filter(e=>/^vitrina-bookmarks-page-\d+$/.test(e.id)).map(e=>({id:e.id,active:e.getAttribute('aria-pressed')})),
    nodes:nodes.map(e=>{const s=getComputedStyle(e),r=e.getBoundingClientRect();return {
      guid:e._placesNode.bookmarkGuid,display:s.display,inactive:e.hasAttribute('data-vitrina-bookmark-inactive'),
      row:s.gridRowStart,column:s.gridColumnStart,width:r.width,height:r.height};})};
};
"""


class UI:
    def __init__(self, browser, output, receipt, deadline):
        self.browser, self.m = browser, browser.marionette
        self.output, self.receipt, self.deadline = output, receipt, deadline
        self.order = None
        self.m.timeout.script = 20
        self.m.execute_script(PROBE)

    def js(self, script, values=()):
        remaining(self.deadline)
        return self.m.execute_script(script, list(values))

    def wait(self, script, values=(), timeout=12):
        end = time.monotonic() + min(timeout, remaining(self.deadline, timeout))
        last = None
        while time.monotonic() < end:
            last = self.js(script, values)
            if last:
                return last
            time.sleep(.05)
        raise AssertionError(f"Chrome condition timed out: {script}; last={last!r}")

    def settle(self):
        remaining(self.deadline)
        self.m.execute_async_script("""
          const done=arguments[arguments.length-1];
          requestAnimationFrame(()=>requestAnimationFrame(()=>done(true)));
        """)

    def snapshot(self):
        return self.js("return window.__bookmarkPagesProbe.snapshot()")

    def invariant(self, snapshot):
        if self.order is not None:
            require(snapshot['order'] == self.order, "Native Places result order changed")
            require(snapshot['dom'] == self.order, "Indexed Places DOM children changed order/count")
            require(snapshot['identities'] is True, "Page/row interaction replaced a native Places button")

    def state(self, expected, label, exact_raw=None):
        self.wait("""
          const p=window.__bookmarkPagesProbe,s=p.snapshot(),expected=arguments[0];
          const page=expected.activePage||0,count=expected.pageCount||1;
          const equal=(a,b)=>{
            if(a===b)return true;
            if(!a||!b||typeof a!=='object'||typeof b!=='object')return false;
            const keys=Object.keys(a);
            return keys.length===Object.keys(b).length && keys.every(k=>Object.hasOwn(b,k)&&equal(a[k],b[k]));
          };
          if(!equal(s.state,expected) || s.rowCount!==String(expected.rowCount) || s.selectors.length!==count)return false;
          if(!s.selectors.every((b,i)=>b.id==='vitrina-bookmarks-page-'+i && b.active===String(i===page)))return false;
          return s.nodes.every(n=>{
            const inactive=(expected.pages?.[n.guid]||0)!==page;
            return n.inactive===inactive && (inactive ? n.display==='none' :
              n.display!=='none' && n.width>0 && n.height>0 && n.row===String((expected.rows[n.guid]||0)+1) && n.column===String(expected.columns[n.guid]+1));
          });
        """, [expected])
        saved = self.snapshot()
        require(saved['state'] == expected, f"{label}: unexpected persisted state: {saved['state']}")
        if exact_raw is not None:
            require(saved['raw'] == exact_raw, f"{label}: exact preference bytes changed")
        self.invariant(saved)
        self.receipt['checks'].append(label)
        return saved

    def move_pointer(self, x, y):
        self.m.actions.perform([{'type': 'pointer', 'id': 'mouse', 'parameters': {'pointerType': 'mouse'},
                                'actions': [{'type': 'pointerMove', 'duration': 0, 'origin': 'viewport',
                                             'x': round(x), 'y': round(y)}]}])

    def park_pointer(self):
        point = self.js("""
          const r=document.getElementById('PersonalToolbar').getBoundingClientRect();
          return {x:r.x+r.width/2,y:r.y+Math.min(14,r.height/2)};
        """)
        self.move_pointer(point['x'], point['y'])
        self.wait("""
          return ['vitrina-bookmarks-add-page','vitrina-bookmarks-add-row'].every(id=>{
            const e=document.getElementById(id),s=getComputedStyle(e),m=new DOMMatrixReadOnly(s.transform);
            const peek=parseFloat(s.getPropertyValue('--vitrina-bookmark-plus-peek'));
            return !e.hasAttribute('data-near') && !e.matches(':hover,:focus-visible') &&
              Math.abs(Math.abs(m.m41)-(e.getBoundingClientRect().width-peek))<.1 &&
              !e.getAnimations().some(a=>a.pending||a.playState==='running');
          });
        """)

    def reveal_plus(self, control_id):
        require(control_id in ('vitrina-bookmarks-add-page', 'vitrina-bookmarks-add-row'),
                f'Not an edge plus: {control_id}')
        # Start away from either edge so even repeated adds require a real move.
        self.park_pointer()
        point = self.js("""
          const toolbar=document.getElementById('PersonalToolbar'),r=toolbar.getBoundingClientRect(),s=getComputedStyle(toolbar);
          const distance=parseFloat(s.getPropertyValue('--vitrina-bookmark-reveal-distance'));
          const size=parseFloat(s.getPropertyValue('--vitrina-bookmark-control-width'));
          if(!(distance>0&&size>0))throw new Error('Missing bookmark proximity tokens');
          const edgeOffset=Math.min(distance/2,size/2);
          const x=arguments[0]==='vitrina-bookmarks-add-page' ? r.left+edgeOffset : r.right-edgeOffset;
          return {x,y:r.bottom-2-size/2,distance,size,edgeOffset,
            withinReveal:x>=r.left&&x<=r.left+distance || x<=r.right&&x>=r.right-distance,
            start:window.__bookmarkPagesProbe.events.length};
        """, [control_id])
        require(point['edgeOffset'] > 0 and point['withinReveal'],
                f'Edge-plus approach point is outside the trusted reveal zone: {control_id}: {point}')
        self.move_pointer(point['x'], point['y'])
        revealed = self.wait("""
          const e=document.getElementById(arguments[0]),s=getComputedStyle(e),m=new DOMMatrixReadOnly(s.transform);
          if(e.getAttribute('data-near')!=='true' || Math.abs(m.m41)>.1 || Math.abs(m.m42)>.1 ||
            e.getAnimations().some(a=>a.pending||a.playState==='running'))return false;
          const r=e.getBoundingClientRect(),x=e.id==='vitrina-bookmarks-add-page' ? r.left+2 : r.right-2;
          const t=document.elementFromPoint(x,r.y+r.height/2);
          return {rect:r.toJSON(),position:s.position,bottom:s.bottom,border:s.borderTopWidth,hit:t===e||e.contains(t)};
        """, [control_id])
        center = self.js("""
          const e=document.getElementById(arguments[0]),r=e.getBoundingClientRect();
          // Selectors retain priority over the overlapping part of the left
          // overlay. Use its exposed outer edge, not the selector's center.
          const x=e.id==='vitrina-bookmarks-add-page' ? r.left+2 : r.right-2;
          return {x,y:r.y+r.height/2};
        """, [control_id])
        # Enter the exposed native target only after the edge reveal finishes.
        self.move_pointer(center['x'], center['y'])
        revealed = self.wait("""
          const e=document.getElementById(arguments[0]),s=getComputedStyle(e),m=new DOMMatrixReadOnly(s.transform);
          if(!(e.matches(':hover,:focus-visible') || e.getAttribute('data-near')==='true') ||
            Math.abs(m.m41)>.1 || Math.abs(m.m42)>.1 || e.getAnimations().some(a=>a.pending||a.playState==='running'))return false;
          const r=e.getBoundingClientRect(),x=e.id==='vitrina-bookmarks-add-page' ? r.left+2 : r.right-2;
          const t=document.elementFromPoint(x,r.y+r.height/2);
          return {rect:r.toJSON(),position:s.position,bottom:s.bottom,border:s.borderTopWidth,hit:t===e||e.contains(t)};
        """, [control_id])
        events = self.js('return window.__bookmarkPagesProbe.events.slice(arguments[0])', [point['start']])
        require(any(e['type'] == 'mousemove' and e['trusted'] for e in events),
                f'Edge plus reveal has no observed trusted pointer movement: {control_id}: {events}')
        require(revealed['hit'], f'Revealed edge plus is occluded: {control_id}: {revealed}')
        self.receipt.setdefault('plusReveals', []).append({'id': control_id, 'point': point, 'center': center,
                                                        'revealed': revealed, 'events': events})
        return revealed

    def open_page_menu(self, selector_id=None, preserve_pointer=False):
        if not preserve_pointer:
            self.park_pointer()
        hit = self.js("""
          const e=arguments[0] ? document.getElementById(arguments[0]) :
            document.querySelector('#vitrina-bookmarks-page-tabs > toolbarbutton[aria-pressed="true"]');
          if(!e)throw new Error('Missing page context target');
          e.scrollIntoView({block:'nearest',inline:'nearest'});
          const r=e.getBoundingClientRect(),x=Math.round(r.x+r.width/2),y=Math.round(r.y+r.height/2);
          const t=document.elementFromPoint(x,y);
          return {id:e.id,x,y,hit:t===e||e.contains(t),context:e.getAttribute('context'),
            raw:window.__bookmarkPagesProbe.raw(),start:window.__bookmarkPagesProbe.events.length};
        """, [selector_id])
        require(hit['hit'] and hit['context'] == 'vitrina-bookmarks-page-menu',
                f'Page has no hit-testable native context menu: {hit}')
        self.m.actions.perform([{'type': 'pointer', 'id': 'mouse', 'parameters': {'pointerType': 'mouse'},
                                'actions': [
                                    {'type': 'pointerMove', 'duration': 0, 'origin': 'viewport', 'x': hit['x'], 'y': hit['y']},
                                    {'type': 'pointerDown', 'button': 2}, {'type': 'pointerUp', 'button': 2}]}])
        menu = self.wait("""
          const menu=document.getElementById('vitrina-bookmarks-page-menu');
          if(menu.state!=='open')return false;
          const e=document.getElementById('vitrina-bookmarks-remove-page');
          return {state:menu.state,trigger:menu.triggerNode?.closest('toolbarbutton')?.id,
            tag:e.localName,label:e.getAttribute('label'),hidden:e.hidden,disabled:e.disabled,
            outsideToolbar:!document.getElementById('PersonalToolbar').contains(e),
            raw:window.__bookmarkPagesProbe.raw()};
        """)
        menu['documentHit'] = self.js("""
          const e=document.getElementById('vitrina-bookmarks-remove-page'),r=e.getBoundingClientRect();
          const t=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
          return {rect:r.toJSON(),hit:t===e||e.contains(t),visibility:getComputedStyle(e).visibility,
            display:getComputedStyle(e).display};
        """)
        events = self.js('return window.__bookmarkPagesProbe.events.slice(arguments[0])', [hit['start']])
        require(any(e['type'] == 'contextmenu' and e['trusted'] and e['id'] == hit['id'] for e in events),
                f'Page menu has no observed trusted context click: {events}')
        require(menu['trigger'] == hit['id'] and menu['tag'] == 'menuitem' and menu['outsideToolbar'] and
                menu['label'] == 'Remove empty bookmark page' and menu['raw'] == hit['raw'],
                f'Context menu did not target the clicked page without changing state: {menu}')
        self.receipt.setdefault('contextMenus', []).append({'hit': hit, 'menu': menu, 'events': events})
        self.capture(f"bookmark-page-menu-open-{len(self.receipt['contextMenus'])}")
        return menu

    def close_page_menu(self):
        self.m.actions.perform([{'type': 'key', 'id': 'page-menu-keyboard', 'actions': [
            {'type': 'keyDown', 'value': '\ue00c'}, {'type': 'keyUp', 'value': '\ue00c'}]}])
        self.wait("return document.getElementById('vitrina-bookmarks-page-menu').state==='closed'")

    def expire_page_menu(self, selector_id, expected):
        menu = self.open_page_menu(selector_id)
        require(not menu['disabled'], f'Expiry fixture page unexpectedly disabled: {menu}')
        start = len(self.js('return window.__bookmarkPagesProbe.events'))
        changed = self.js("""
          const p=window.__bookmarkPagesProbe,s=p.state(),raw=JSON.stringify(s,null,2)+'\\n';
          Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',raw);
          return raw;
        """)
        expired = self.wait("""
          const menu=document.getElementById('vitrina-bookmarks-page-menu'),e=document.getElementById('vitrina-bookmarks-remove-page');
          if(menu.state!=='closed' || !e.hidden)return false;
          const s=window.__bookmarkPagesProbe.state();
          return {raw:window.__bookmarkPagesProbe.raw(),pageCount:s.pageCount,activePage:s.activePage};
        """)
        events = self.js('return window.__bookmarkPagesProbe.events.slice(arguments[0])', [start])
        require(expired['raw'] == changed and expired['pageCount'] == expected['pageCount'] and
                expired['activePage'] == expected['activePage'] and
                not any(e['type'] == 'command' for e in events),
                f'Preference change did not expire the explicit page-menu target: {expired}, events={events}')
        self.receipt.setdefault('checks', []).append('preference change clears page-menu target without active-page fallback')
        self.receipt.setdefault('pageMenuExpiry', []).append({'selector': selector_id, 'menu': menu,
                                                               'expired': expired, 'events': events})

    def click(self, control_id, disabled=False, preserve_pointer=False):
        if control_id in ('vitrina-bookmarks-add-page', 'vitrina-bookmarks-add-row'):
            self.reveal_plus(control_id)
        elif control_id == 'vitrina-bookmarks-remove-page':
            menu = self.open_page_menu()
            require(menu['disabled'] is disabled, f'Unexpected page-menu disabled state: {menu}')
            activation_start = len(self.js('return window.__bookmarkPagesProbe.events'))
            self.m.find_element('id', control_id).click()
            self.settle()
            events = self.js('return window.__bookmarkPagesProbe.events.slice(arguments[0])', [activation_start])
            activation = [e for e in events if e['id'] == control_id and e['type'] in ('click', 'command')]
            after = self.js('return window.__bookmarkPagesProbe.raw()')
            if disabled:
                require(not any(e['type'] == 'command' for e in activation) and after == menu['raw'],
                        f'Disabled page menu item changed state: {events}, before={menu["raw"]}, after={after}')
            else:
                require(any(e['trusted'] for e in activation) and any(e['type'] == 'command' and e['trusted'] for e in activation),
                        f'No trusted native page-menu activation: {events}')
                self.wait('return window.__bookmarkPagesProbe.raw()!==arguments[0]', [menu['raw']])
                self.wait("return document.getElementById('vitrina-bookmarks-page-menu').state==='closed'")
            self.receipt['pointerInputs'].append({'id': control_id, 'disabled': disabled,
                                                   'nativeMenuClick': True, 'popupDocumentHit': menu['documentHit'],
                                                   'events': events})
            if disabled:
                self.close_page_menu()
            return
        if re.fullmatch(r'vitrina-bookmarks-page-\d+', control_id):
            # Start outside the edge reveal zone, then expose overflowed tabs
            # before measuring their real trusted pointer target.
            if not preserve_pointer:
                self.park_pointer()
            self.js("document.getElementById(arguments[0]).scrollIntoView({block:'nearest',inline:'nearest'});", [control_id])
        hit = self.js("""
          const e=document.getElementById(arguments[0]);
          if(!e)throw new Error('Missing native control: '+arguments[0]);
          const r=e.getBoundingClientRect(),x=Math.round(
            arguments[0]==='vitrina-bookmarks-add-page' ? r.left+2 :
            arguments[0]==='vitrina-bookmarks-add-row' ? r.right-2 : r.x+r.width/2),y=Math.round(r.y+r.height/2);
          const target=document.elementFromPoint(x,y),s=getComputedStyle(e);
          return {x,y,width:r.width,height:r.height,display:s.display,visibility:s.visibility,
            disabled:!!e.disabled,hit:e===target||e.contains(target),start:window.__bookmarkPagesProbe.events.length};
        """, [control_id])
        require(hit['hit'] and hit['width'] > 0 and hit['height'] > 0 and
                hit['display'] != 'none' and hit['visibility'] == 'visible',
                f"Control is not actually hit-testable: {control_id}: {hit}")
        require(hit['disabled'] is disabled, f"Unexpected disabled state: {control_id}: {hit}")
        self.m.actions.perform([{'type': 'pointer', 'id': 'mouse', 'parameters': {'pointerType': 'mouse'},
                                'actions': [
                                    {'type': 'pointerMove', 'duration': 0, 'origin': 'viewport', 'x': hit['x'], 'y': hit['y']},
                                    {'type': 'pointerDown', 'button': 0}, {'type': 'pointerUp', 'button': 0}]}])
        self.settle()
        events = self.js("return window.__bookmarkPagesProbe.events.slice(arguments[0])", [hit['start']])
        activation = [e for e in events if e['id'] == control_id and e['type'] in ('click', 'command')]
        if disabled:
            require(not any(e['type'] == 'command' for e in activation), f"Disabled control issued a command: {control_id}")
        else:
            require(any(e['trusted'] for e in activation), f"No trusted control activation: {control_id}: {events}")
        self.receipt['pointerInputs'].append({'id': control_id, 'disabled': disabled, 'hit': hit, 'events': events})
        if control_id == 'vitrina-bookmarks-remove-page':
            if disabled:
                self.close_page_menu()
            else:
                self.wait("return document.getElementById('vitrina-bookmarks-page-menu').state==='closed'")

    def capture(self, name):
        path = self.output / (name + '.png')
        self.settle()
        with path.open('wb') as stream:
            self.m.save_screenshot(stream)
        require(path.read_bytes().startswith(b'\x89PNG\r\n\x1a\n'), f"Chrome screenshot is not PNG: {path}")
        self.receipt['screenshots'].append(path.name)

    def row_add_geometry(self, label):
        self.park_pointer()
        data = self.js("""
          const toolbar=document.getElementById('PersonalToolbar');
          const toolbarRect=toolbar.getBoundingClientRect();
          const controls=['vitrina-bookmarks-add-page','vitrina-bookmarks-add-row'].map(id=>{
            const e=document.getElementById(id),s=getComputedStyle(e),r=e.getBoundingClientRect();
            const paint=getComputedStyle(e,'::before'),label=e.querySelector('.toolbarbutton-text');
            // The control center is intentionally outside the viewport while
            // parked. Hit-test the visible sliver, not its off-window center.
            const visibleWidth=Math.max(0,Math.min(r.right,toolbarRect.right)-Math.max(r.left,toolbarRect.left));
            const labelStyle=getComputedStyle(label),target=document.elementFromPoint(
              Math.max(r.left,toolbarRect.left)+visibleWidth/2,r.y+r.height/2);
            return {id,rect:r.toJSON(),hit:target===e||e.contains(target),position:s.position,
              bottom:s.bottom,right:s.right,left:s.left,transform:s.transform,
              near:e.getAttribute('data-near'),visibleWidth,
              clipPath:paint.clipPath,pointerEvents:paint.pointerEvents,background:paint.backgroundColor,
              fontSize:parseFloat(labelStyle.fontSize),labelTop:labelStyle.top,labelTransform:labelStyle.transform};
          });
          const minus=[...document.querySelectorAll('#vitrina-bookmarks-row-controls > .vitrina-bookmarks-remove-row')]
            .filter(n=>getComputedStyle(n).display!=='none').map(n=>{
              const box=n.getBoundingClientRect(),glyph=getComputedStyle(n.querySelector('.toolbarbutton-text'));
              const hit=document.elementFromPoint(box.x+box.width/2,box.y+box.height/2);
              return {row:Number(n.id.split('-').at(-1)),rect:box.toJSON(),hit:hit===n||n.contains(hit),
                fontSize:parseFloat(glyph.fontSize),labelTop:glyph.top,labelTransform:glyph.transform};
            });
          const grid=document.getElementById('vitrina-bookmarks-row-controls');
          return {controls,toolbar:toolbarRect.toJSON(),size:parseFloat(getComputedStyle(toolbar).getPropertyValue('--vitrina-bookmark-control-width')),
            rowHeight:parseFloat(getComputedStyle(toolbar).getPropertyValue('--vitrina-bookmark-row-height')),grid:grid.getBoundingClientRect().toJSON(),minus,
            rows:document.getElementById('PlacesToolbarItems').style.getPropertyValue('--vitrina-bookmark-rows'),
            toolbarHeight:toolbarRect.height};
        """)
        require(data['size'] == 24 and data['rowHeight'] == 28,
                f'{label}: edge-plus tokens changed: {data}')
        require(abs(data['toolbarHeight'] - int(data['rows']) * data['rowHeight']) < .5,
                f'{label}: plus controls changed the fixed toolbar height: {data}')
        for control in data['controls']:
            rect = control['rect']
            require(control['position'] == 'absolute' and control['hit'] and
                    abs(rect['width'] - 24) < .5 and abs(rect['height'] - 24) < .5 and
                    abs(rect['bottom'] - (data['toolbar']['bottom'] - 2)) < .5,
                    f'{label}: edge plus is not a 24px absolute bottom-2 hit target: {control}')
            edge = abs(rect['right'] - data['toolbar']['left']) if control['id'] == 'vitrina-bookmarks-add-page' else abs(rect['left'] - data['toolbar']['right'])
            require(abs(control['visibleWidth'] - 3) < .5 and edge <= 3.5 and control['fontSize'] == 18 and
                    control['labelTop'] == '-1px' and control['labelTransform'] == 'none',
                    f'{label}: edge plus does not retain the 3px peek or optical glyph contract: {control}')
            require(control['pointerEvents'] == 'none' and control['background'] != 'rgba(0, 0, 0, 0)',
                    f'{label}: edge plus paint layer is not pointer-transparent and painted: {control}')
        row_height = data['rowHeight']
        for minus in data['minus']:
            box = minus['rect']
            expected_top = data['grid']['top'] + minus['row'] * row_height + (row_height - data['size']) / 2
            require(abs(box['width'] - data['size']) < .5 and abs(box['height'] - data['size']) < .5 and
                    abs(box['top'] - expected_top) < .5 and minus['hit'],
                    f'{label}: row minus highlight is not centered in its track: {minus}')
            require(minus['fontSize'] == 18 and minus['labelTop'] in ('auto', '0px') and
                    minus['labelTransform'] == 'none', f'{label}: row minus glyph is shifted or oversized: {minus}')
        self.receipt.setdefault('rowAddGeometry', []).append({'label': label, **data})

    def selector_geometry(self, row_count, page_count):
        self.park_pointer()
        data = self.js("""
          const items=document.getElementById('PlacesToolbarItems'),pages=document.getElementById('vitrina-bookmarks-pages');
          const tabs=document.getElementById('vitrina-bookmarks-page-tabs'),actions=document.getElementById('vitrina-bookmarks-page-actions');
          const toolbar=document.getElementById('PersonalToolbar');
          const controls=[...tabs.children].filter(e=>getComputedStyle(e).display!=='none');
          const pagePlus=document.getElementById('vitrina-bookmarks-add-page');
          const menu=document.getElementById('vitrina-bookmarks-page-menu');
          return {container:pages.getBoundingClientRect().toJSON(),parent:items.parentNode.getBoundingClientRect().toJSON(),
            grid:items.getBoundingClientRect().toJSON(),tabs:tabs.getBoundingClientRect().toJSON(),actions:actions.getBoundingClientRect().toJSON(),
            toolbar:toolbar.getBoundingClientRect().toJSON(),
            display:getComputedStyle(tabs).display,flow:getComputedStyle(tabs).gridAutoFlow,
            align:getComputedStyle(tabs).alignItems,rowGap:parseFloat(getComputedStyle(tabs).rowGap),
            columnGap:parseFloat(getComputedStyle(tabs).columnGap),actionsDisplay:getComputedStyle(actions).display,
            size:parseFloat(getComputedStyle(tabs).getPropertyValue('--vitrina-bookmark-page-size')),
            iconSize:parseFloat(getComputedStyle(toolbar).getPropertyValue('--vitrina-bookmark-icon-size')),
            rowHeight:parseFloat(getComputedStyle(toolbar).getPropertyValue('--vitrina-bookmark-row-height')),
            actionSize:parseFloat(getComputedStyle(toolbar).getPropertyValue('--vitrina-bookmark-control-width')),
            pagePlus:{rect:pagePlus.getBoundingClientRect().toJSON(),position:getComputedStyle(pagePlus).position,
              bottom:getComputedStyle(pagePlus).bottom,visibleWidth:Math.max(0,Math.min(pagePlus.getBoundingClientRect().right,toolbar.getBoundingClientRect().right)-Math.max(pagePlus.getBoundingClientRect().left,toolbar.getBoundingClientRect().left))},
            menu:{tag:document.getElementById('vitrina-bookmarks-remove-page').localName,parent:document.getElementById('vitrina-bookmarks-remove-page').parentNode.id,
              context:menu.id,outsideToolbar:!toolbar.contains(document.getElementById('vitrina-bookmarks-remove-page'))},
            controls:controls.map(e=>{const r=e.getBoundingClientRect(),t=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
              return {id:e.id,rect:r.toJSON(),hit:t===e||e.contains(t),border:getComputedStyle(e).borderTopWidth,
                context:e.getAttribute('context')};})};
        """)
        ids = [f'vitrina-bookmarks-page-{i}' for i in range(page_count)]
        require([c['id'] for c in data['controls']] == ids, f"Page controls do not follow selectors: {data}")
        require(data['display'] == 'grid' and data['flow'] == 'column', f"Selector is not a column-flow grid: {data}")
        require(data['align'] == 'center' and data['rowGap'] == 0 and data['columnGap'] == 4 and
                data['actionsDisplay'] == 'contents', f"Selector grid/action wrapper contract changed: {data}")
        first = data['controls'][0]['rect']
        size, gap, action_size = data['size'], data['columnGap'], data['actionSize']
        require(size == data['iconSize'] and data['iconSize'] in (16, 18) and
                data['rowHeight'] == 28 and action_size == 24,
                f"Page and edge-action sizing tokens are unexpected: {data}")
        for index, control in enumerate(data['controls']):
            r = control['rect']
            require(abs(r['width'] - size) < .5 and abs(r['height'] - size) < .5 and control['hit'] and
                    control['border'] == '1px' and control['context'] == 'vitrina-bookmarks-page-menu',
                    f"Page control has wrong size or is not hit-testable: {control}")
            y = first['y'] + (index % row_count) * data['rowHeight']
            x = first['x'] + (index // row_count) * (size + gap)
            require(abs(r['y'] - y) < 1 and abs(r['x'] - x) < 1,
                    f"Selectors do not occupy centered full-height 28px grid rows: {data}")
        page_plus_edge = abs(data['pagePlus']['rect']['right'] - data['toolbar']['left'])
        require(data['pagePlus']['position'] == 'absolute' and
                abs(data['pagePlus']['visibleWidth'] - 3) < .5 and page_plus_edge <= 3.5 and
                abs(data['pagePlus']['rect']['bottom'] - (data['toolbar']['bottom'] - 2)) < .5 and
                data['menu']['tag'] == 'menuitem' and data['menu']['parent'] == data['menu']['context'] and
                data['menu']['outsideToolbar'],
                f"Edge page plus/context menu contract changed: {data}")
        require(abs(data['container']['left'] - data['parent']['left']) <= 8 and
                data['container']['right'] <= data['grid']['left'] + 1 and
                abs(first['top'] - (data['grid']['top'] + (data['rowHeight'] - size) / 2)) < 1,
                f"Page selector is not centered in the first full-height grid row: {data}")
        self.receipt['selectorGeometry'] = data

    def cross_page_drag(self, guid, expected, wheel=False, column=5):
        """Use Gecko EventUtils' real drag session with native Places payload.

        EventUtils internally uses windowUtils, not dispatchEvent. Trust is still
        asserted on observed events. This is not physical OS gesture coverage.
        """
        start = self.js(r"""
          const p=window.__bookmarkPagesProbe,scope={};
          Services.scriptloader.loadSubScript('chrome://remote/content/external/EventUtils.js',scope);
          for(const method of ['startDragSession','synthesizeDragOver','createDragEventObject','sendDragEvent','synthesizeDropAfterDragOver'])
            if(typeof scope[method]!=='function')throw new Error('Native EventUtils seam unavailable: '+method);
          const selector=arguments[1] ? p.items() : document.getElementById('vitrina-bookmarks-page-1');
          const source=p.button(arguments[0]),r=selector.getBoundingClientRect();
          const coords={clientX:arguments[1] ? r.x+176 : r.x+r.width/2,clientY:r.y+14};
          const eventStart=p.events.length,changeStart=p.changes.length;
          scope.startDragSession(window,'move');
          window.__bookmarkPageDrag={scope,eventStart,changeStart,session:window.windowUtils.dragSession};
          const [result,dataTransfer]=scope.synthesizeDragOver(source,selector,null,'move',window,window,coords);
          Object.assign(window.__bookmarkPageDrag,{result,dataTransfer});
          return {page:p.state().activePage,flavors:Array.from(dataTransfer.mozTypesAt(0)),eventStart,changeStart,
            point:{x:Math.round(coords.clientX),y:Math.round(coords.clientY)}};
        """, [guid, wheel])
        try:
            require(start['page'] == 0, f"Drag hover changed page immediately: {start}")
            require(any(f.startswith('text/x-moz-place') for f in start['flavors']), f"No native Places drag payload: {start}")
            wheels = []
            if wheel:
                for delta, page in ((120, 1), (-120, 0), (120, 1)):
                    self.m.actions.perform([{'type':'wheel','id':'held-native-wheel','actions':[{
                        'type':'scroll','origin':'viewport','x':start['point']['x'],'y':start['point']['y'],
                        'deltaX':0,'deltaY':delta,'duration':0}]}])
                    self.settle()
                    status = self.js("""
                      const p=window.__bookmarkPagesProbe,d=window.__bookmarkPageDrag;
                      return {page:p.state().activePage,sameSession:window.windowUtils.dragSession===d.session,
                        effect:d.dataTransfer.dropEffect,
                        wheelEvents:p.events.slice(d.eventStart).filter(e=>e.type==='wheel').length,
                        trusted:p.events.slice(d.eventStart).filter(e=>e.type==='wheel').every(e=>e.trusted)};
                    """)
                    require(status['page'] == page and status['sameSession'] and status['effect'] == 'move' and
                            status['wheelEvents'] == len(wheels) + 1 and status['trusted'],
                            f"Held native drag was lost or wheel chose the wrong page: {status}")
                    expected['activePage'] = page
                    self.state(expected, f'wheel {delta} selects page {page} while retaining the native Places drag session')
                    wheels.append(status)
                hover = None
            else:
                self.wait("return window.__bookmarkPagesProbe.state().activePage===1", timeout=3)
                hover = self.js("""
                  const p=window.__bookmarkPagesProbe,d=window.__bookmarkPageDrag;
                  const over=p.events.slice(d.eventStart).find(e=>e.type==='dragover' && e.id==='vitrina-bookmarks-page-1');
                  const change=p.changes.slice(d.changeStart).find(e=>JSON.parse(e.raw).activePage===1);
                  return {over,change,delay:over&&change ? change.time-over.time : null};
                """)
                require(hover['over'] and hover['over']['trusted'] and hover['delay'] is not None and
                        380 <= hover['delay'] < 2000, f"Page hover did not honor the 400ms native-drag delay: {hover}")
                expected['activePage'] = 1
                self.state(expected, 'native drag hover selects page after 400ms without reordering Places')
            drop = self.js("""
              const p=window.__bookmarkPagesProbe,d=window.__bookmarkPageDrag,items=p.items();
              const r=items.getBoundingClientRect(),s=getComputedStyle(items);
              const width=parseFloat(s.getPropertyValue('--vitrina-bookmark-cell-width'));
              const height=parseFloat(s.getPropertyValue('--vitrina-bookmark-row-height'));
              const coords={clientX:r.x+(arguments[0]+.5)*width,clientY:r.y+.5*height};
              if(!(width>0&&height>0) || coords.clientX>=r.right || coords.clientY>=r.bottom)
                throw new Error('Sparse native drop destination is outside the visible grid');
              const target=document.elementFromPoint(coords.clientX,coords.clientY);
              if(target!==items && !items.contains(target))throw new Error('Sparse grid drop is occluded');
              const event=d.scope.createDragEventObject('dragover',items,window,d.dataTransfer,coords);
              const result=d.scope.sendDragEvent(event,items,window);
              const feedback={row:items.getAttribute('data-vitrina-drop-row'),column:items.getAttribute('data-vitrina-drop-column')};
              const effect=d.scope.synthesizeDropAfterDragOver(result,d.dataTransfer,items,window,coords);
              return {effect,feedback,events:p.events.slice(d.eventStart)};
            """, [column])
            require(drop['feedback'] == {'row': '0', 'column': str(column)} and drop['effect'] == 'move', f"Wrong grid drop: {drop}")
            for kind in (('dragstart', 'dragover', 'wheel', 'drop') if wheel else ('dragstart', 'dragover', 'drop')):
                require(any(e['type'] == kind and e['trusted'] for e in drop['events']),
                        f"Missing observed trusted {kind}: {drop}")
            expected['pages'][guid] = 1
            expected['rows'][guid] = 0
            expected['columns'][guid] = column
            self.state(expected, 'same-row cross-page local drop maps to active page and preserves every global GUID map and Places index')
            self.receipt['nativeWheelDrag' if wheel else 'nativeDrag'] = {'start': start, 'hover': hover, 'wheels': wheels, 'drop': drop}
        finally:
            self.js("""
              const d=window.__bookmarkPageDrag;
              try {window.windowUtils.dragSession?.endDragSession(true,0);}
              finally {delete window.__bookmarkPageDrag;}
            """)


def validate_xpi(path):
    path = path.resolve(strict=True)
    manifest = native.archive_manifest(path)
    require(manifest.get('browser_specific_settings', {}).get('gecko', {}).get('id') == native.ADDON_ID,
            f"Wrong XPI identity: {path}")
    require(isinstance(manifest.get('version'), str) and manifest['version'], f"Missing XPI version: {path}")
    return {'path': str(path), 'version': manifest['version'], 'sha256': native.sha256(path)}


def install(ui, package):
    require(native.sha256(Path(package['path'])) == package['sha256'], 'Input XPI changed before installation')
    ui.wait("return window.gBrowserInit?.delayedStartupFinished===true")
    result = ui.browser.install_manual_xpi(Path(package['path']))
    require(result.get('id') == native.ADDON_ID and result.get('version') == package['version'],
            f'Installer returned the wrong package identity: {result}')
    try:
        state = ui.browser.wait_for_addon(package['version'], remaining(ui.deadline, 45))
    except AssertionError:
        ui.receipt['installationDiagnostics'] = ui.js("""
          return {delayedStartup:!!window.gBrowserInit?.delayedStartupFinished,
            errors:Services.console.getMessageArray().filter(m=>/vitrina|addons|extension/i.test(m.message||''))
              .map(m=>m.message).slice(-30)};
        """)
        raise
    native.assert_runtime_xpi_sha256(state, package['sha256'])
    require(state.get('active') and not state.get('userDisabled') and not state.get('appDisabled'),
            f"Exact package is not active: {state}")
    return state


def exercise(ui, current, previous):
    ui.wait("return !!(document.getElementById('personal-bookmarks')?._placesView || document.getElementById('PlacesToolbar')?._placesView)?._resultNode")
    if previous:
        ui.receipt['previousRuntime'] = install(ui, previous)
        ui.wait("return !!document.getElementById('vitrina-bookmarks-add-row')")
    remaining(ui.deadline)
    guids = ui.m.execute_async_script("""
      const done=arguments[arguments.length-1];
      (async()=>{
        const {PlacesUtils}=ChromeUtils.importESModule('resource://gre/modules/PlacesUtils.sys.mjs');
        const guids=[];
        for(let i=0;i<3;i++)guids.push((await PlacesUtils.bookmarks.insert({parentGuid:PlacesUtils.bookmarks.toolbarGuid,
          title:'Bookmark pages fixture '+i,url:'https://example.test/bookmark-pages/'+i})).guid);
        return guids;
      })().then(done,e=>done({error:String(e)}));
    """)
    require(isinstance(guids, list) and len(guids) == 3, f"Native bookmark insertion failed: {guids}")
    ui.wait("return arguments[0].every(g=>window.__bookmarkPagesProbe.order().includes(g))", [guids])
    legacy = ui.js(r"""
      const p=window.__bookmarkPagesProbe,rows={},columns={};
      p.order().forEach((g,i)=>{rows[g]=2;columns[g]=8+i*2;});
      const [a,b,c]=arguments[0];rows[a]=0;columns[a]=0;rows[b]=0;columns[b]=2;rows[c]=3;columns[c]=3;
      const value={version:1,rowCount:4,rows,columns};
      // Deliberate whitespace detects eager legacy preference rewrites.
      Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',JSON.stringify(value,null,2)+'\n');
      return value;
    """, [guids])
    if previous:
        ui.wait("return window.__bookmarkPagesProbe.nodes().length===window.__bookmarkPagesProbe.order().length && window.__bookmarkPagesProbe.button(arguments[0]).style.gridColumnStart==='3'", [guids[1]])
    before = ui.snapshot()
    ui.receipt['beforeUpgrade'] = before
    ui.receipt['runtime'] = install(ui, current)
    ui.wait("return !!document.getElementById('vitrina-bookmarks-page-0')")
    ui.state(legacy, 'legacy v1 sparse layout is read without a write', before['raw'])
    ui.row_add_geometry('four shared rows after upgrade')
    after = ui.snapshot()
    require(after['order'] == before['order'] and after['dom'] == before['dom'],
            'Installation/upgrade changed exact native Places order')
    require(set(legacy['rows']) == set(after['order']) == set(legacy['columns']),
            'Fixture must explicitly assign rows and columns for ALL native toolbar GUIDs')
    ui.order = after['order']
    ui.js("const p=window.__bookmarkPagesProbe;p.refs=new Map(p.nodes().map(e=>[e._placesNode.bookmarkGuid,e]));")
    ui.receipt['upgrade'] = {'performed': bool(previous), 'exactPreferenceAndOrderPreserved': True}
    ui.capture('bookmarks-page-1')

    expected = copy.deepcopy(legacy)
    expected.update(version=2, pageCount=2, activePage=1, pages={})
    ui.click('vitrina-bookmarks-add-page')
    ui.state(expected, 'trusted add creates an empty page without losing global rows or columns')
    ui.capture('bookmarks-page-empty')
    ui.click('vitrina-bookmarks-page-0')
    expected['activePage'] = 0
    ui.state(expected, 'trusted selector restores original page and unchanged native node identities')
    ui.click('vitrina-bookmarks-page-1')
    expected['activePage'] = 1
    ui.state(expected, 'trusted selector hides inactive native nodes with display:none and inactive markers')

    for delta, page in [(120, 1), (-120, 0), (-120, 0), (120, 1)]:
        ui.js("""
          const e=document.getElementById('PlacesToolbarItems'),r=e.getBoundingClientRect();
          window.__wheelStart=window.__bookmarkPagesProbe.events.length;
        """)
        point=ui.js("const r=document.getElementById('PlacesToolbarItems').getBoundingClientRect();return [Math.round(r.x+100),Math.round(r.y+14)]")
        ui.m.actions.perform([{'type':'wheel','id':'page-wheel','actions':[{
            'type':'scroll','origin':'viewport','x':point[0],'y':point[1],
            'deltaX':0,'deltaY':delta,'duration':0}]}])
        ui.settle()
        expected['activePage']=page
        ui.state(expected, f'trusted wheel {delta} selects page {page} without wrapping')
        require(ui.js("return window.__bookmarkPagesProbe.events.slice(window.__wheelStart).some(e=>e.type==='wheel' && e.trusted)"),
                'Wheel acceptance requires actual trusted wheel input')

    # Six selectors with four rows exercise column wrapping before the controls.
    for count in (3, 4, 5, 6):
        ui.click('vitrina-bookmarks-add-page')
        expected.update(pageCount=count, activePage=count-1)
        ui.state(expected, f'trusted add page {count} retains an empty independent page')
    ui.selector_geometry(4, 6)
    ui.row_add_geometry('six pages with wrapped selectors')
    ui.capture('bookmarks-selector-wrap')
    for count in (5, 4, 3, 2):
        ui.click('vitrina-bookmarks-remove-page')
        expected.update(pageCount=count, activePage=count-1)
        ui.state(expected, f'trusted empty-page removal leaves {count} pages with preserved GUID maps')
        require(ui.js("return !document.getElementById('vitrina-bookmarks-page-'+arguments[0])", [count]),
                'Removed page selector is still present')
    ui.click('vitrina-bookmarks-page-0')
    expected['activePage'] = 0
    ui.state(expected, 'page zero remains intact after empty-page removal')
    # Open the empty non-active page, then make the preference observer expire
    # its explicit target. It must hide the popup instead of falling back to
    # the currently active page.
    ui.expire_page_menu('vitrina-bookmarks-page-1', expected)

    # Seed one real native item into page 1 so its row 1 is globally occupied,
    # while page 0's row 1 remains empty for the disabled-minus acceptance.
    ui.click('vitrina-bookmarks-page-1')
    expected['activePage'] = 1
    ui.js("""
      const p=window.__bookmarkPagesProbe,s=p.state(),guid=arguments[0];
      s.pages[guid]=1;s.rows[guid]=1;
      Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',JSON.stringify(s));
    """, [guids[2]])
    expected['pages'][guids[2]] = 1
    expected['rows'][guids[2]] = 1
    ui.state(expected, 'native page fixture occupies a second-page row without changing Places order')
    ui.click('vitrina-bookmarks-page-0')
    expected['activePage'] = 0

    # Same global row, different page: this must NOT use a native reorder.
    ui.cross_page_drag(guids[1], expected)
    ui.click('vitrina-bookmarks-page-0')
    expected['activePage'] = 0
    ui.cross_page_drag(guids[0], expected, wheel=True, column=7)
    ui.capture('bookmarks-page-2-occupied')
    ui.click('vitrina-bookmarks-page-0')
    expected['activePage'] = 0
    ui.state(expected, 'page switch exposes an empty row whose GUID assignment is on page 1')
    blocked = ui.js("""
      const e=document.getElementById('vitrina-bookmarks-remove-row-1');
      return {hidden:e.hidden,disabled:e.disabled,display:getComputedStyle(e).display,tooltip:e.getAttribute('tooltiptext')};
    """)
    require(not blocked['hidden'] and blocked['disabled'] and blocked['display'] != 'none' and
            'another' in blocked['tooltip'].lower() and 'page' in blocked['tooltip'].lower(),
            f"Globally occupied, actively empty row has no explanatory disabled minus: {blocked}")
    raw = ui.snapshot()['raw']
    ui.click('vitrina-bookmarks-remove-row-1', disabled=True)
    ui.state(expected, 'trusted pointer cannot remove a row occupied on another page', raw)
    ui.receipt['blockedRowMinus'] = blocked
    # Occupied pages keep their context command visible but disabled, without
    # reserving a hidden toolbar slot or changing the selected page.
    ui.click('vitrina-bookmarks-page-1')
    expected['activePage'] = 1
    unavailable = ui.open_page_menu()
    require(unavailable['disabled'] and not unavailable['hidden'] and unavailable['outsideToolbar'],
            f"Occupied page removal must be disabled in its native context menu: {unavailable}")
    ui.close_page_menu()
    ui.state(expected, 'occupied page context menu cannot change the selected page or bookmark layout', unavailable['raw'])
    ui.click('vitrina-bookmarks-page-0')
    expected['activePage'] = 0

    ui.click('vitrina-bookmarks-add-row')
    expected['rowCount'] = 5
    ui.state(expected, 'trusted row add changes the shared row count on the active page')
    ui.row_add_geometry('five shared rows after trusted plus click')
    ui.click('vitrina-bookmarks-page-1')
    expected['activePage'] = 1
    ui.state(expected, 'shared added row exists on the other page without cell changes')
    ui.click('vitrina-bookmarks-remove-row-4')
    expected['rowCount'] = 4
    ui.state(expected, 'trusted globally empty trailing-row removal preserves all pages')
    ui.js("""
      const p=window.__bookmarkPagesProbe,s=p.state();
      s.rows[arguments[0]]=3;
      Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',JSON.stringify(s));
    """, [guids[2]])
    expected['rows'][guids[2]] = 3
    ui.state(expected, 'row compaction fixture leaves a global sparse row between occupied cells')
    ui.click('vitrina-bookmarks-remove-row-1')
    expected['rowCount'] = 3
    expected['rows'] = {g: r-1 if r > 1 else r for g, r in expected['rows'].items()}
    ui.state(expected, 'trusted interior-row removal compacts global rows across both pages only')
    ui.click('vitrina-bookmarks-page-1')
    expected['activePage'] = 1
    final = ui.state(expected, 'other page renders compacted cells with columns and Places indices unchanged')
    ui.row_add_geometry('three shared rows after compaction')
    ui.receipt['finalBeforeRestart'] = final
    # A capped view cannot retain distinct old pages XIII..LXIV. Preserve the
    # exact source preference separately before the first actual user command.
    recovery = ui.js("""
      const p=window.__bookmarkPagesProbe,s=p.state(),[a,b]=arguments[0];
      s.pageCount=64;s.activePage=63;s.pages[a]=12;s.pages[b]=63;
      s.rows[a]=s.rows[b]=0;s.columns[a]=s.columns[b]=4;
      const raw=JSON.stringify(s,null,2)+'\\n';
      Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',raw);
      return raw;
    """, [guids])
    ui.wait("return document.querySelectorAll('#vitrina-bookmarks-page-tabs > toolbarbutton').length===12")
    require(ui.js("return !Services.prefs.prefHasUserValue('extensions.vitrina.bookmarks.rows.beforePageLimit12')"),
            'Setup or rendering eagerly wrote the overflow recovery snapshot')
    ui.click('vitrina-bookmarks-page-0')
    require(ui.js("return Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows.beforePageLimit12')") == recovery,
            'First cap migration did not retain the exact overflow preference')
    ui.invariant(ui.snapshot())
    ui.receipt['overflowRecovery'] = recovery
    ui.js("Services.prefs.setStringPref('extensions.vitrina.bookmarks.rows',arguments[0])", [final['raw']])
    ui.state(expected, 'overflow recovery survives a later layout write without replacing the original snapshot', final['raw'])
    return expected, final['raw'], ui.order


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', type=Path, required=True)
    parser.add_argument('--xpi', type=Path, required=True)
    parser.add_argument('--previous-xpi', type=Path)
    parser.add_argument('--output', type=Path, required=True, help='New isolated fixture/evidence directory')
    args = parser.parse_args()
    if os.name != 'nt':
        raise RuntimeError('This runner requires Windows GlobalFirefoxSnapshot isolation')
    if importlib.util.find_spec('marionette_driver') is None:
        raise RuntimeError('marionette_driver is required; no browser was launched')
    browser = args.browser.resolve(strict=True)
    require(browser.is_file() and browser.name.lower() == 'firefox.exe', '--browser must explicitly name firefox.exe')
    current = validate_xpi(args.xpi)
    previous = validate_xpi(args.previous_xpi) if args.previous_xpi else None
    if previous:
        require(previous['sha256'] != current['sha256'], '--previous-xpi is the current payload, not a prior XPI')
    out = args.output.resolve()
    require(not out.is_relative_to(browser.parent), '--output must not be inside the source browser distribution')
    out.mkdir(parents=True, exist_ok=False)
    receipt = {'passed': False, 'version': current['version'], 'xpiSHA256': current['sha256'],
               'previousXpi': previous, 'checks': [], 'pointerInputs': [], 'screenshots': [],
               'pixelGate': 'not reviewed; inspect chrome PNGs separately', 'globalStateUnchanged': False}
    deadline = time.monotonic() + 360
    snapshot = None
    started = time.monotonic()
    try:
        native.copy_distribution_with_hardlinks(browser.parent, out / 'browser')
        (out / 'browser/distribution/policies.json').write_text(
            json.dumps({'policies': {'DisableAppUpdate': True}}), encoding='utf-8')
        for name, package in [('current', current), ('previous', previous)]:
            if package:
                frozen = out / (name + '.xpi')
                shutil.copy2(package['path'], frozen)
                require(native.sha256(frozen) == package['sha256'], f'{name} frozen XPI hash mismatch')
                package['sourcePath'], package['path'] = package['path'], str(frozen)
        profile = out / 'profile'
        native.write_profile_prefs(profile)
        with (profile / 'user.js').open('a', encoding='utf-8') as stream:
            stream.write('user_pref("browser.toolbars.bookmarks.visibility", "always");\n')
            stream.write('user_pref("browser.shell.checkDefaultBrowser", false);\n')
            stream.write('user_pref("browser.startup.homepage_override.mstone", "ignore");\n')
        native.verify_uninstalled_profile(profile)
        snapshot = native.GlobalFirefoxSnapshot(out)
        with native.NativeFirefox(out / 'browser/firefox.exe', profile, out / 'firefox.log', remaining(deadline, 60)) as instance:
            receipt['engineVersion'] = instance.marionette.execute_script('return Services.appinfo.version')
            ui = UI(instance, out, receipt, deadline)
            try:
                expected, exact_raw, order = exercise(ui, current, previous)
            except BaseException:
                receipt['failureSnapshot'] = ui.snapshot()
                receipt['failureGeometry'] = ui.js("""
                  return ['PersonalToolbar','PlacesToolbar','PlacesToolbarItems','vitrina-bookmarks-pages',
                    'vitrina-bookmarks-page-tabs','vitrina-bookmarks-page-actions',
                    'vitrina-bookmarks-page-0','vitrina-bookmarks-add-page'].map(id=>{
                    const e=document.getElementById(id);if(!e)return {id,absent:true};
                    const s=getComputedStyle(e),r=e.getBoundingClientRect();
                    return {id,rect:r.toJSON(),display:s.display,position:s.position,flexDirection:s.flexDirection,
                      flex:s.flex,alignItems:s.alignItems,gridRows:s.gridTemplateRows,gridColumns:s.gridTemplateColumns,
                      gridFlow:s.gridAutoFlow,hit:document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)?.id};
                  });
                """)
                ui.capture('failure')
                raise
        with native.NativeFirefox(out / 'browser/firefox.exe', profile, out / 'restart.log', remaining(deadline, 60)) as instance:
            ui = UI(instance, out, receipt, deadline)
            runtime = instance.wait_for_addon(current['version'], remaining(deadline, 45))
            native.assert_runtime_xpi_sha256(runtime, current['sha256'])
            engine = ui.js('return Services.appinfo.version')
            require(engine == receipt['engineVersion'], 'Actual engine version changed on restart')
            ui.wait("return !!document.getElementById('vitrina-bookmarks-page-1')")
            ui.js("const p=window.__bookmarkPagesProbe;p.refs=new Map(p.nodes().map(e=>[e._placesNode.bookmarkGuid,e]));")
            ui.order = order
            receipt['restart'] = ui.state(expected, 'restart preserves exact v2 preference bytes, active page, sparse cells and full Places order', exact_raw)
            require(ui.js("return Services.prefs.getStringPref('extensions.vitrina.bookmarks.rows.beforePageLimit12')") == receipt['overflowRecovery'],
                    'Restart lost or replaced the exact overflow recovery snapshot')
            receipt['checks'].append('restart preserves the exact pre-cap overflow recovery preference')
            ui.row_add_geometry('persisted rows after restart')
            receipt['restartRuntime'] = runtime
        remaining(deadline)
        receipt['behaviorPassed'] = True
    except BaseException as error:
        receipt['error'] = f'{type(error).__name__}: {error}'
        raise
    finally:
        try:
            if snapshot is not None:
                snapshot.verify_unchanged()
                receipt['globalStateUnchanged'] = True
            receipt['passed'] = bool(receipt.get('behaviorPassed') and receipt['globalStateUnchanged'])
        except BaseException as error:
            receipt['isolationError'] = f'{type(error).__name__}: {error}'
            receipt['passed'] = False
            raise
        finally:
            receipt['elapsedSeconds'] = round(time.monotonic() - started, 3)
            (out / 'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    print(json.dumps({'passed': receipt['passed'], 'output': str(out), 'engineVersion': receipt['engineVersion'],
                      'xpiSHA256': current['sha256'], 'checks': receipt['checks']}, indent=2))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(f'FAIL: {error}', file=sys.stderr)
        sys.exit(1)
