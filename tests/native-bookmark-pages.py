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
  const control=e.composedPath().find(n=>n?.localName==='toolbarbutton' && n.id?.startsWith('vitrina-bookmarks-'));
  if(p.events.length<500)p.events.push({type:e.type,trusted:e.isTrusted,id:control?.id||null,time:performance.now(),
    guid:e.target?._placesNode?.bookmarkGuid||null});
};
p.types=['pointerdown','pointerup','click','command','dragstart','dragover','drop','wheel'];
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

    def click(self, control_id, disabled=False):
        hit = self.js("""
          const e=document.getElementById(arguments[0]);
          if(!e)throw new Error('Missing native control: '+arguments[0]);
          const r=e.getBoundingClientRect(),x=Math.round(r.x+r.width/2),y=Math.round(r.y+r.height/2);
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
            require(not any(e['type'] == 'command' for e in activation), "Disabled row minus issued a command")
        else:
            require(any(e['trusted'] for e in activation), f"No trusted control activation: {control_id}: {events}")
        self.receipt['pointerInputs'].append({'id': control_id, 'disabled': disabled, 'hit': hit, 'events': events})

    def capture(self, name):
        path = self.output / (name + '.png')
        self.settle()
        with path.open('wb') as stream:
            self.m.save_screenshot(stream)
        require(path.read_bytes().startswith(b'\x89PNG\r\n\x1a\n'), f"Chrome screenshot is not PNG: {path}")
        self.receipt['screenshots'].append(path.name)

    def row_add_geometry(self, label):
        data = self.js("""
          const e=document.getElementById('vitrina-bookmarks-add-row'),s=getComputedStyle(e);
          const r=e.getBoundingClientRect(),paint=getComputedStyle(e,'::before');
          const target=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
          const labelStyle=getComputedStyle(e.querySelector('.toolbarbutton-text'));
          const minus=[...document.querySelectorAll('#vitrina-bookmarks-row-controls > .vitrina-bookmarks-remove-row')]
            .filter(n=>getComputedStyle(n).display!=='none').map(n=>{
              const box=n.getBoundingClientRect(),glyph=getComputedStyle(n.querySelector('.toolbarbutton-text'));
              const hit=document.elementFromPoint(box.x+box.width/2,box.y+box.height/2);
              return {row:Number(n.id.split('-').at(-1)),rect:box.toJSON(),hit:hit===n||n.contains(hit),
                fontSize:parseFloat(glyph.fontSize),labelTop:glyph.top,labelTransform:glyph.transform};
            });
          const grid=document.getElementById('vitrina-bookmarks-row-controls');
          return {rect:r.toJSON(),size:parseFloat(s.getPropertyValue('--vitrina-bookmark-control-width')),
            rowHeight:parseFloat(s.getPropertyValue('--vitrina-bookmark-row-height')),grid:grid.getBoundingClientRect().toJSON(),minus,
            rows:document.getElementById('PlacesToolbarItems').style.getPropertyValue('--vitrina-bookmark-rows'),
            hit:target===e||e.contains(target),clipPath:paint.clipPath,transform:paint.transform,
            fontSize:parseFloat(labelStyle.fontSize),labelTop:labelStyle.top,labelTransform:labelStyle.transform};
        """)
        rect, size = data['rect'], data['size']
        require(size > 0 and abs(rect['width'] - size) < .5 and abs(rect['height'] - size) < .5,
                f'{label}: row plus is not a compact square: {data}')
        require(data['hit'] and data['clipPath'].startswith('path(') and data['transform'] == 'none' and
                data['labelTransform'] == 'none', f'{label}: row plus paint or hit target is invalid: {data}')
        require(data['fontSize'] == 18 and data['labelTop'] == '-1px',
                f'{label}: only the 18px plus glyph should receive the optical correction: {data}')
        row_height = data['rowHeight']
        for minus in data['minus']:
            box = minus['rect']
            expected_top = data['grid']['top'] + minus['row'] * row_height + (row_height - size) / 2
            require(abs(box['width'] - size) < .5 and abs(box['height'] - size) < .5 and
                    abs(box['top'] - expected_top) < .5 and minus['hit'],
                    f'{label}: row minus highlight is not centered in its track: {minus}')
            require(minus['fontSize'] == 18 and minus['labelTop'] in ('auto', '0px') and
                    minus['labelTransform'] == 'none', f'{label}: row minus glyph is shifted or oversized: {minus}')
        require(abs(rect['bottom'] - data['grid']['bottom']) < .5,
                f'{label}: the plus tab must meet the lower bookmark edge: {data}')
        self.receipt.setdefault('rowAddGeometry', []).append({'label': label, **data})

    def selector_geometry(self, row_count, page_count):
        data = self.js("""
          const items=document.getElementById('PlacesToolbarItems'),pages=document.getElementById('vitrina-bookmarks-pages');
          const tabs=document.getElementById('vitrina-bookmarks-page-tabs'),actions=document.getElementById('vitrina-bookmarks-page-actions');
          const controls=[...tabs.children,...actions.children].filter(e=>getComputedStyle(e).display!=='none');
          return {container:pages.getBoundingClientRect().toJSON(),parent:items.parentNode.getBoundingClientRect().toJSON(),
            grid:items.getBoundingClientRect().toJSON(),tabs:tabs.getBoundingClientRect().toJSON(),actions:actions.getBoundingClientRect().toJSON(),
            display:getComputedStyle(tabs).display,flow:getComputedStyle(tabs).gridAutoFlow,
            size:parseFloat(getComputedStyle(tabs).getPropertyValue('--vitrina-bookmark-page-size')),
            gap:parseFloat(getComputedStyle(tabs).gap),
            actionSize:parseFloat(getComputedStyle(actions).getPropertyValue('--vitrina-bookmark-control-width')),
            controls:controls.map(e=>{const r=e.getBoundingClientRect(),t=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
              return {id:e.id,rect:r.toJSON(),hit:t===e||e.contains(t),border:getComputedStyle(e).borderTopWidth};})};
        """)
        ids = [f'vitrina-bookmarks-page-{i}' for i in range(page_count)]
        ids += ['vitrina-bookmarks-add-page', 'vitrina-bookmarks-remove-page']
        require([c['id'] for c in data['controls']] == ids, f"Page controls do not follow selectors: {data}")
        require(data['display'] == 'grid' and data['flow'] == 'column', f"Selector is not a column-flow grid: {data}")
        first = data['controls'][0]['rect']
        size, gap, action_size = data['size'], data['gap'], data['actionSize']
        require(size == 22 and gap >= 4 and action_size == 24,
                f"Page and row-action sizing tokens are unexpected: {data}")
        for index, control in enumerate(data['controls']):
            r = control['rect']
            page = index < page_count
            expected_size = size if page else action_size
            require(abs(r['width'] - expected_size) < .5 and abs(r['height'] - expected_size) < .5 and control['hit'],
                    f"Page control has wrong size or is not hit-testable: {control}")
            y = first['y'] + (index % row_count) * (size + gap) if page else (
                data['grid']['bottom'] - action_size if index == page_count else
                data['grid']['top'] + (28 - action_size) / 2)
            x = first['x'] + (index // row_count) * (size + gap) if page else data['actions']['left'] + (index-page_count)*(action_size+gap)
            require(abs(r['y'] - y) < 1 and abs(r['x'] - x) < 1,
                    f"Selectors and the fixed action rail must share bookmark rows: {data}")
            if not page:
                require(control['border'] == '0px', f"Page action is still framed as a selector: {control}")
        require(data['tabs']['right'] + gap <= data['actions']['left'] + 1 and
                abs(data['actions']['bottom'] - data['grid']['bottom']) < .5,
                f"Page actions must be beside selectors without adding height: {data}")
        require(abs(data['container']['left'] - data['parent']['left']) <= 8 and
                data['container']['right'] <= data['grid']['left'] + 1 and
                abs(first['top'] - data['grid']['top']) < 1,
                f"Page selector is not at the far left of the grid: {data}")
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
    # Return to the occupied page: its remove-page control must be unavailable.
    ui.click('vitrina-bookmarks-page-1')
    expected['activePage'] = 1
    unavailable = ui.js("const e=document.getElementById('vitrina-bookmarks-remove-page'),r=e.getBoundingClientRect();return {hidden:e.hidden,visibility:getComputedStyle(e).visibility,rect:r.toJSON(),hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))}")
    require(unavailable['hidden'] and unavailable['visibility'] == 'hidden' and
            unavailable['rect']['width'] == 24 and not unavailable['hit'],
            f"Occupied page removal must be unavailable while retaining its fixed slot: {unavailable}")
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
