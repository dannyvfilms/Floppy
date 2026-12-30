import { strict as assert } from 'node:assert';
import { execFileSync as runNode } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { build } from 'esbuild';
import { inspectUniversal, inspectWebAdapter, isNativeAppShellPresentation, legacyStatements, validateRegistry } from './check_ui_architecture.mjs';

const native = "import React from 'react'; import {View, Text} from 'react-native'; export function Card(){ return <View><Text>ok</Text></View>; }";
const evidence = Object.fromEntries(['web', 'ios', 'android'].map(p => [p, { status: 'unverified', evidence: 'Not exercised.' }]));

test('accepts native primitives, component state and comments mentioning web concepts', () => {
  assert.deepEqual(inspectUniversal(`${native}\n// document and fetch are not executable here`), []);
  assert.deepEqual(inspectUniversal("import React, {useState} from 'react'; import {Text} from 'react-native'; export function A(){const [n,setN]=useState(0);return <Text onPress={()=>setN(n+1)}>{n}</Text>}"), []);
});

test('provider feature rows and setup steps use Android-compatible list roles', () => {
  for (const component of ['controls/FeatureList', 'SetupGuide']) {
    const source = readFileSync(new URL(`../frontend/ui/${component}.jsx`, import.meta.url), 'utf8');
    assert.doesNotMatch(source, /\baccessibilityRole=["']listitem["']/, component);
    assert.match(source, /\brole=["']list["']/, component);
    assert.match(source, /\brole=["']listitem["']/, component);
  }
});

test('data layers may fetch but cannot render or access browser globals', () => {
  assert.deepEqual(inspectUniversal('export function load(){return fetch("/api")}', 'client.js', { logic: true, dataLayer: true }), []);
  assert.ok(inspectUniversal('export function load(){return document.body}', 'client.js', { logic: true, dataLayer: true }).length);
  assert.ok(inspectUniversal('export function load(){return <div/>}', 'client.js', { logic: true, dataLayer: true }).length);
});

test('native alpha masks stay in the reviewed native presentation adapter', () => {
  const source = "import React from 'react'; import {View} from 'react-native'; import MaskedView from '@react-native-masked-view/masked-view'; export function A(){return <MaskedView maskElement={<View/>}><View/></MaskedView>}";
  assert.deepEqual(inspectUniversal(source, 'art.native.jsx', { nativeAdapter: true }), []);
  assert.match(inspectUniversal(source, 'art.jsx').join(), /unapproved import/);
  assert.match(inspectUniversal(source.replace('@react-native-masked-view/masked-view', '@react-native-masked-view/unknown'), 'art.native.jsx', { nativeAdapter: true }).join(), /unapproved native dependency/);
});

test('rejects DOM, browser APIs, transport, CSS and web dependencies', () => {
  for (const fragment of ['<div/>', '<View className="p-2"/>', '<View href="/"/>', 'document.title', 'window.location', 'fetch("/api")', 'React.createElement("div")', 'require("axios")', '<Text style={{fontSize: "1rem"}}/>', '"{% csrf_token %}"']) {
    assert.ok(inspectUniversal(`${native}\n${fragment};`).length, fragment);
  }
  for (const declaration of ["import x from 'react-dom';", "import x from './x.css';", "export {x} from 'react-native-webview';"]) assert.ok(inspectUniversal(`${native}\n${declaration}`).length, declaration);
  assert.ok(inspectUniversal("import {View} from 'react-native'; export const Placeholder = () => null;").some(e => e.includes('empty placeholders')));
  assert.ok(inspectUniversal(`'use dom'; ${native}`).some(e => e.includes('Expo DOM')));
});

test('requires registration and prohibits expanding or changing a frozen baseline', () => {
  const path = 'frontend/Old.jsx';
  const old = 'const one = 1; const two = 2;';
  const baseline = { sha256: createHash('sha256').update(old).digest('hex'), statements: legacyStatements(old) };
  const base = { legacy: { [path]: baseline }, universal: {} };
  assert.deepEqual(validateRegistry(base, base, [path], () => old), []);
  assert.deepEqual(validateRegistry(base, base, [path], () => 'const two = 2;'), []);
  assert.match(validateRegistry(base, base, [path], () => old, undefined, () => 'const two = 2;').join(), /legacy declaration changed/);
  assert.match(validateRegistry(base, base, [path], () => 'const one = 3; const two = 2;').join(), /legacy declaration changed/);
  assert.match(validateRegistry({ legacy: { [path]: 'new' } }, base, [path], () => old).join(), /adding or changing/);
  assert.match(validateRegistry({ legacy: {} }, base, [path], () => native).join(), /register universal/);
  assert.match(validateRegistry({ legacy: {} }, null, ['frontend/New.mjs'], () => native).join(), /register universal/);
});

test('accepts an explicitly registered platform pair and rejects missing native counterpart', () => {
  const web = 'frontend/Camera.web.jsx';
  const ios = 'frontend/Camera.native.jsx';
  const entry = { kind: 'presentation', register: 'ARTWORK', components: ['Camera'], purpose: 'Camera uses platform APIs', verification: evidence };
  const registry = { legacy: {}, universal: {}, platform: { [web]: entry, [ios]: entry } };
  const docs = { register: '### ARTWORK — Camera', map: `\`${web}\` \`${ios}\`` };
  const camera = "import React from 'react'; import {View} from 'react-native'; export function Camera(){return <View/>}";
  assert.deepEqual(validateRegistry(registry, null, [web, ios], path => path === web ? 'export function Camera(){return <div />}' : camera, docs), []);
  assert.match(validateRegistry({ ...registry, platform: { [web]: entry } }, null, [web], () => '', docs).join(), /requires web and native/);
  assert.match(validateRegistry(registry, null, [web, ios], path => path === ios ? `${camera}; <div />` : '', docs).join(), /HTML element/);
});

test('accepts non-rendering platform service adapters', () => {
  const web = 'frontend/Camera.web.js';
  const nativeFile = 'frontend/Camera.native.js';
  const entry = { kind: 'adapter', register: 'ARTWORK', components: ['Camera'], purpose: 'Camera APIs', verification: evidence };
  const registry = { legacy: {}, universal: {}, platform: { [web]: entry, [nativeFile]: entry } };
  const docs = { register: '### ARTWORK — Camera', map: `\`${web}\` \`${nativeFile}\`` };
  const sources = { [web]: 'export function Camera(){return navigator.mediaDevices}', [nativeFile]: "import * as CameraModule from 'expo-camera'; export function Camera(){return CameraModule}" };
  assert.deepEqual(validateRegistry(registry, null, [web, nativeFile], path => sources[path], docs), []);
  assert.match(validateRegistry(registry, null, [web, nativeFile], path => path === web ? 'export function Camera(){return <div/>}' : sources[path], docs).join(), /cannot render JSX/);
});

test('web mount adapters may integrate DOM but cannot introduce HTML presentation', () => {
  assert.deepEqual(inspectWebAdapter("import React from 'react'; export function mount(host){ return <Card host={host}/> }", 'mountCard.jsx'), []);
  for (const code of ['<div/>', 'host.innerHTML = "<b>hello</b>"', 'document.createElement("div")']) {
    assert.ok(inspectWebAdapter(code, 'mountCard.jsx').length, code);
  }
  assert.deepEqual(inspectWebAdapter('const x = <a href="/genres"><SharedBadge /></a>;', 'BadgeTheme.web.jsx', ['SharedBadge']), []);
  assert.deepEqual(inspectWebAdapter('const x = <a href="/genres" style={{textDecoration:"none"}}><SharedBadge /></a>;', 'BadgeTheme.web.jsx', ['SharedBadge']), []);
  assert.ok(inspectWebAdapter('const x = <a href="/genres" style={{color:"red"}}><SharedBadge /></a>;', 'BadgeTheme.web.jsx', ['SharedBadge']).length);
  assert.ok(inspectWebAdapter('const x = <a href="/genres">text</a>;', 'BadgeTheme.web.jsx', ['SharedBadge']).length);
  assert.ok(inspectWebAdapter('const x = <a href="/genres"><Unregistered /></a>;', 'BadgeTheme.web.jsx', ['SharedBadge']).length);
});

test('cannot reclassify a universal component as platform-specific', () => {
  const path = 'frontend/Camera.web.jsx';
  const registry = { legacy: {}, universal: {}, platform: { [path]: { kind: 'presentation', register: 'ARTWORK', components: ['Camera'], purpose: 'camera', verification: evidence } } };
  assert.match(validateRegistry(registry, { legacy: {}, universal: { [path]: {} } }, [path], () => '').join(), /cannot be downgraded/);
});

test('each registered presentation export must render, even beside a real component', () => {
  const path = 'frontend/ui/ExampleCard.jsx';
  const source = "import {View} from 'react-native'; export function ExampleCard(){return null} export function ExampleLabel(){return <View/>}";
  const registry = { legacy: {}, universal: { [path]: { register: 'MEDIA-CARD', components: ['ExampleCard', 'ExampleLabel'], verification: evidence } } };
  assert.match(validateRegistry(registry, null, [path], () => source).join(), /ExampleCard.*renders an element/);
});

test('a legacy export may redirect only its existing component to registered shared presentation', () => {
  const oldPath = 'frontend/Old.jsx';
  const sharedPath = 'frontend/Shared.jsx';
  const old = 'export function Spinner(){ return <span/> }; export function Other(){ return <div/> }';
  const shared = 'import {View} from "react-native"; export function Spinner(){return <View/>}';
  const baseline = { sha256: createHash('sha256').update(old).digest('hex'), statements: legacyStatements(old) };
  const base = { legacy: { [oldPath]: baseline }, universal: {} };
  const registry = { legacy: base.legacy, universal: { [sharedPath]: { register: 'SPINNER', components: ['Spinner'], verification: evidence } } };
  const docs = { register: '### SPINNER — Spinner', map: `\`${sharedPath}\`` };
  const run = source => validateRegistry(registry, base, [oldPath, sharedPath], path => path === oldPath ? source : shared, docs, path => path === oldPath ? old : undefined).join();
  assert.equal(run('export { Spinner } from "./Shared"; export function Other(){ return <div/> }'), '');
  for (const source of [
    'export { Other } from "./Shared"; export function Spinner(){ return <span/> }',
    'export { Spinner } from "./Shared"; export function Other(){ return <button/> }',
    'export { Spinner } from "./Unregistered"; export function Other(){ return <div/> }',
    'export { Spinner as Other } from "./Shared"; export function Spinner(){ return <span/> }',
    'export { Spinner } from "./Shared"; export function Other(){ return <div/> }; const added = 1',
  ]) assert.match(run(source), /legacy declaration changed/);
});

test('a legacy re-export through a web adapter must lead to the registered component', () => {
  const oldPath = 'frontend/Old.jsx', adapterPath = 'frontend/Spinner.web.jsx', sharedPath = 'frontend/Shared.jsx';
  const old = 'export function Spinner(){return <span/>}';
  const baseline = { sha256: createHash('sha256').update(old).digest('hex'), statements: legacyStatements(old) };
  const base = { legacy: { [oldPath]: baseline }, universal: {} };
  const registry = { legacy: base.legacy, universal: { [sharedPath]: { register: 'SPINNER', components: ['Spinner'], verification: evidence } }, web_adapters: { [adapterPath]: { register: 'SPINNER', purpose: 'Resolve colors' } } };
  const docs = { register: '### SPINNER — Spinner', map: `\`${sharedPath}\` \`${adapterPath}\`` };
  const shared = 'import {View} from "react-native"; export function Spinner(){return <View/>}';
  const run = adapter => validateRegistry(registry, base, [oldPath, adapterPath, sharedPath], path => path === oldPath ? 'export {Spinner} from "./Spinner.web"' : path === adapterPath ? adapter : shared, docs, path => path === oldPath ? old : undefined).join();
  assert.equal(run('import {Spinner as Shared} from "./Shared"; export function Spinner(){return <Shared/>}'), '');
  assert.match(run('export function Spinner(){return <Other/>}'), /legacy declaration changed/);
  assert.match(run('import {Spinner as Shared} from "./Shared"; export function Spinner(){return <div/>}'), /cannot define HTML/);
});


test('native application shell screens are allowed outside frontend but still checked', () => {
  assert.equal(isNativeAppShellPresentation('expo/app/screens/HomeScreen.jsx'), true);
  assert.equal(isNativeAppShellPresentation('expo/app/components/Note.tsx'), true);
  assert.equal(isNativeAppShellPresentation('expo/App.js'), false);
  assert.equal(isNativeAppShellPresentation('src/HomeScreen.jsx'), false);
  assert.deepEqual(inspectUniversal(native, 'expo/app/screens/HomeScreen.jsx', { nativeAdapter: true, shell: true }), []);
  assert.deepEqual(inspectUniversal("import React from 'react'; import {Screen} from './Screen'; export default function Home(){return <Screen/>}", 'expo/app/screens/HomeScreen.jsx', { nativeAdapter: true, shell: true }), []);
  assert.ok(inspectUniversal(`${native}; <div/>`, 'expo/app/screens/HomeScreen.jsx', { nativeAdapter: true, shell: true }).length);
});

// The island dispatch already supports these roots; a missing host selector
// leaves server fallbacks mounted forever and browser interactions time out.
test('every island renderer branch is discoverable by the host selector', () => {
  const source = readFileSync(new URL('../frontend/settings/index.js', import.meta.url), 'utf8');
  const selector = source.match(/const selector = '([^']+)'/)?.[1];
  const dispatch = source.split('const kind = host.matches(')[1]?.split('    try {')[0];
  assert.ok(selector, 'missing browser island host selector');
  assert.ok(dispatch, 'missing browser island renderer dispatch');
  const roots = new Set(selector.split(',').map(item => item.trim()));
  const dispatched = [...dispatch.matchAll(/host\.matches\('([^']+)'\)/g)]
    .flatMap(([, selectors]) => selectors.split(',').map(item => item.trim()));
  assert.ok(dispatched.length > 60, 'expected the full island dispatcher');
  for (const root of dispatched) {
    assert.ok(roots.has(root), `island renderer cannot discover ${root}`);
  }
});


test('browser artwork and edition adapters resolve their shared presentation without a self-import', async () => {
  const adapter = 'frontend/ui/ArtworkPicker.web.jsx';
  const { metafile } = await build({
    entryPoints: [adapter], bundle: true, write: false, metafile: true,
    format: 'esm', jsx: 'automatic',
    resolveExtensions: ['.web.tsx', '.web.ts', '.web.jsx', '.web.js',
      '.tsx', '.ts', '.jsx', '.js', '.css', '.json'],
    alias: { 'react-native': 'react-native-web' },
    define: { 'process.env.NODE_ENV': '"production"', global: 'globalThis' },
  });
  assert.equal(metafile.inputs[adapter].imports.some(input => input.path === adapter), false,
    'the browser adapter must not recursively render itself as shared presentation');
  assert.ok(metafile.inputs['frontend/ui/ArtworkPicker.jsx'],
    'both picker adapters must bundle the shared React Native presentation');
});


test('native error-report adapter resolves shared presentation without a self-import', async () => {
  const adapter = 'frontend/errors/ErrorReportPanel.native.jsx';
  const { metafile } = await build({
    entryPoints: [adapter], bundle: true, write: false, metafile: true,
    format: 'esm', jsx: 'automatic', packages: 'external',
    resolveExtensions: ['.ios.tsx', '.ios.ts', '.ios.jsx', '.ios.js',
      '.native.tsx', '.native.ts', '.native.jsx', '.native.js',
      '.tsx', '.ts', '.jsx', '.js', '.json'],
  });
  assert.equal(metafile.inputs[adapter].imports.some(input => input.path === adapter), false,
    'the native adapter must not recursively render itself as shared presentation');
  assert.ok(metafile.inputs['frontend/errors/ErrorReportPanel.jsx'],
    'the native adapter must bundle the shared traceback panel');
});

import { addedConstructions, addedTemplateControls, describe, designDecisionErrors, inspectInteractions, parseRegistry, selectionEvidence, validatePatterns, verifySelection } from './ui_patterns.mjs';

test('presentation findings name their registered record owners', () => {
  assert.match(describe('frontend/Test.jsx', { line: 4, id: 'typography', reason: 'Text scaling is disabled' }, {}),
    /frontend\/Test\.jsx:4: Text scaling is disabled\. Reuse or extend Title, textRoles, textRoleTable/);
});

test('color and navigation checks retain their contracts in the architecture gate', () => {
  const file = 'frontend/providers/Example.jsx';
  const color = "import {Text} from 'react-native'; function Page(){return <Text style={{color:'#fff'}}>Hello</Text>}";
  assert.deepEqual(addedConstructions('', color, file).map(f => f.id), ['F-COLOR.1']);
  assert.deepEqual(addedConstructions(color, color.replace('>Hello', ' accessibilityLabel="Greeting">Hello'), file), []);
  assert.match(describe(file, { line: 1, id: 'F-COLOR.1', reason: 'Raw paint' }, {}), /Follow F-COLOR\.1/);
  const nav = "import {Tabs} from '../ui/controls/Navigation'; import {GroupSurface} from '../ui/GroupedRows'; import {View} from 'react-native'; function Page(){return <GroupSurface><View role='navigation'><Tabs selected={model.tab} onSelect={selectTab}/></View>{model.tab === 'connection' ? <Connection/> : <Overview/>}</GroupSurface>}";
  assert.deepEqual(addedConstructions('', nav, file).map(f => f.id), ['navigation']);
  assert.deepEqual(addedConstructions(nav, nav.replace('onSelect={selectTab}', 'onSelect={selectTab} accessibilityHint="Choose"'), file), []);
});

test('typography and canonical group findings ratchet only new violations', () => {
  const file = 'frontend/pages/Example.jsx';
  const imports = "import {Text} from 'react-native'; import {RowGroup, GroupHeading} from '../ui/GroupedRows';";
  const clean = imports + ' const X = () => <RowGroup title="Settings"><Text>Value</Text></RowGroup>;';
  const bad = imports + ' const X = () => <RowGroup title="Settings"><GroupHeading title="Again"/><Text allowFontScaling={false}>Value</Text></RowGroup>;';
  assert.deepEqual(addedConstructions(clean, bad, file).map(f => f.id).sort(), ['group', 'typography']);
  assert.deepEqual(addedConstructions(bad, '\n' + bad, file), []);
  const oldText = "import {Text} from 'react-native'; function Page(){return <Text accessibilityRole='header' accessibilityLabel='Old' style={{fontSize: 15, color: 'red'}}>Title</Text>}";
  const restyled = oldText.replace("'Old'", "'New'").replace("'red'", "'blue'");
  assert.deepEqual(addedConstructions(oldText, restyled, file), []);
  assert.equal(addedConstructions(oldText, restyled.replace('fontSize: 15', 'fontSize: 16'), file).length, 1);
});

const controlDebt = (after, before = '', file = 'expo/app/screens/Example.jsx') =>
  addedConstructions(before, after, file).map(f => f.id);

test('reviewed checks block only added deterministic findings and keep advice separate', () => {
  const file = 'frontend/pages/Example.jsx';
  const toolbar = '<View accessibilityRole="toolbar" variant="view"><Button label="A"/><Button label="B"/><Button label="C"/><Button label="D"/></View>';
  const choice = '<ViewToggle options={[{value:"a"},{value:"b"}]} value="c"/>';
  const surface = '<RowGroup><View><GroupSurface/></View></RowGroup>';
  assert.ok(controlDebt(toolbar, '', file).includes('selection'));
  assert.ok(controlDebt(choice, '', file).includes('selection'));
  assert.ok(controlDebt(surface, '', file).includes('group'));
  assert.deepEqual(controlDebt('\n' + toolbar, toolbar, file), []);
  const uncertain = toolbar.replace(' variant="view"', '').replaceAll('<Button ', '<IconButton ');
  assert.deepEqual(controlDebt(uncertain, '', file), []);
  const result = inspectInteractions(uncertain, file, {});
  assert.ok(result.candidates.some(c => /ownership needs review/.test(c.reason)));
  assert.deepEqual(result.findings, []);
});

test('design ownership follows aliases, factories, wrappers and platform files', () => {
  const forms = [
    "export {Modal as Overlay} from 'react-native'",
    "import { Modal as Pop } from 'react-native'; export const Wrap = () => <Pop/>",
    "import * as RN from 'react-native'; const Pop = RN.Modal; const v = <Pop/>",
    "const {Modal: Pop} = require('react-native'); const v = <Pop/>",
    "import React from 'react'; import * as RN from 'react-native'; React.createElement(RN.Modal)",
    "import {Modal as Host} from '../ui/Modal'; function Local() { return <Host/> }",
  ];
  for (const file of ['frontend/ui/Other.jsx','frontend/ui/Other.web.jsx','expo/app/screens/Other.ios.jsx']) {
    for (const src of forms) assert.deepEqual(controlDebt(src,'',file), ['sheet']);
  }
  assert.deepEqual(controlDebt('const v = <AdaptivePresentationSheet><View><Pressable onPress={open}><Text>Item</Text></Pressable></View></AdaptivePresentationSheet>'), []);
});

test('ratchet is per file and occurrence, insensitive to comments and formatting', () => {
  const old = 'const v = <Switch value={a}/>';
  assert.deepEqual(controlDebt('// old\nconst v=<Switch value={a} />', old), []);
  assert.deepEqual(controlDebt(old + ';const extra=<Switch value={a}/>', old), ['group']);
  assert.deepEqual(controlDebt('const v = <Switch value={b}/>', old), ['group']);
  assert.deepEqual(controlDebt('', old), []);
  assert.deepEqual(controlDebt(old, '', 'frontend/ui/CollectionCopies.jsx'), []);
});

test('menus follow their trigger instead of a fixed screen offset', () => {
  const invalid = [
    'const v=<View role="menu" style={{position:"absolute",top:120}}><Item/></View>',
    'import {StyleSheet as S} from "react-native"; const styles=S.create({menuBackdrop:{paddingTop:120}}); const alias=styles.menuBackdrop; const v=<Pressable style={alias}><View>{rows.map(r=><Pressable role="menuitem"/>)}</View></Pressable>',
    'const offset=80; const base={marginTop:offset}; const v=<View accessibilityLabel="Menu overlay" style={[base]}><View><Item role="menuitem"/></View></View>',
  ];
  const valid = [
    'const v=<View role="menu" style={{position:"absolute",top:anchor.y+anchor.height,right:16}}><Item/></View>',
    'const v=<View role="menu" style={[{top:140},{top:anchor.bottom}]}><Item/></View>',
    'const v=<View role="menu" style={{paddingTop:4,top:anchor.bottom}}><Item/></View>',
    'const v=<View role="menu" style={{paddingTop:4}}><Item role="menuitem" style={{paddingTop:8}}/></View>',
    'const v=<View style={{paddingTop:120}}><View role="menu"><Item role="menuitem"/></View></View>',
    'const v=<DropdownMenu anchor={trigger} open={open}><DropdownItem label="Import"/></DropdownMenu>',
  ];
  for (const source of invalid) assert.ok(controlDebt(source).includes('selection'), source);
  for (const source of valid) assert.deepEqual(controlDebt(source), [], source);
  assert.deepEqual(controlDebt(invalid[0], invalid[0]), []);
  assert.ok(controlDebt(invalid[0] + ';' + invalid[0].replace('const v=', 'const w='), invalid[0]).includes('selection'));
});

test('editor commits belong to the sheet toolbar or footer', () => {
  const placement = (after, before = '') => addedConstructions(before, after, 'expo/app/screens/Example.jsx')
    .filter(f => f.reason.includes('editor commit inside'));
  const invalid = [
    'const v=<AdaptivePresentationSheet><ScrollView><View><Button label="Save" onPress={save}/></View></ScrollView></AdaptivePresentationSheet>',
    'import {Button as Action} from "ui"; const v=<EditorSheet><View><Action label={"Sa"+"ve"} onPress={save}/></View></EditorSheet>',
    'const SaveAction=Button; const label=busy ? labels.saving : labels.save; const body=<View><SaveAction label={label} onPress={save}/></View>; const v=<ModalSheet><ScrollView>{body}</ScrollView></ModalSheet>',
    'const v=<RatingSheet><View><Pressable onPress={handleSubmit}><Text>Save changes</Text></Pressable></View></RatingSheet>',
  ];
  const valid = [
    'const v=<AdaptivePresentationSheet primaryAction={save}><ScrollView><Field/></ScrollView></AdaptivePresentationSheet>',
    'const v=<EditorSheet><ScrollView><Field/></ScrollView><Footer><Button label="Save" onPress={save}/><Button label="Cancel" onPress={close}/></Footer></EditorSheet>',
    'const v=<EditorSheet><Toolbar><Button label="Save" onPress={save}/></Toolbar><View><Button label="Cancel" onPress={close}/></View><ConfirmDialog><Button tone="danger" label="Delete" onPress={remove}/></ConfirmDialog></EditorSheet>',
    'const v=<RatingSheet><View><Button label="Save to Files" onPress={exportData}/><Button label="Apply coupon" onPress={apply}/></View></RatingSheet>',
    'const v=<View><Button label="Save" onPress={save}/></View>',
  ];
  for (const source of invalid) assert.equal(placement(source).length, 1, source);
  for (const source of valid) assert.equal(placement(source).length, 0, source);
  assert.equal(placement(invalid[0], invalid[0]).length, 0);
  assert.equal(placement(invalid[0] + ';' + invalid[0].replace('const v=', 'const w='), invalid[0]).length, 1);
});

test('reject music tracking, picker, footer and confirmation duplicates', () => {
  assert.deepEqual(controlDebt('function Another({score,notes,status}) {return <View><RatingStars/><MarkdownNotes/></View>}'), ['tracking']);
  assert.deepEqual(controlDebt('const v=<DateTimePicker trackTime={false}/>'), ['date']);
  assert.deepEqual(controlDebt('const v=<View><Button tone="surface"/><Button busy={saving} disabled={saving}/></View>'), ['action']);
  assert.deepEqual(controlDebt('const v=<><Button/><Button tone="danger-solid"/></>'), ['confirmation']);
  assert.deepEqual(controlDebt("import {Pressable as Option} from 'react-native'; const v=<Option accessibilityState={{selected}}/>"), ['selection']);
  assert.deepEqual(controlDebt('const v=<Button tone="primary" size="sm"/>'), ['action']);
  assert.deepEqual(controlDebt('const v=<Button style={css}/>'), ['action']);
  assert.deepEqual(controlDebt('const v=<TrackDialog renderSheet={renderSheet}/>'), []);
});

test('web and server controls follow the same interaction contract', () => {
  assert.deepEqual(controlDebt('const v=<input type="date"/>'), ['date']);
  assert.deepEqual(controlDebt('window.confirm(message)'), ['confirmation']);
  const old = '<button>Old</button>';
  assert.deepEqual(addedTemplateControls(old, old + '<!-- <select> --><input type="hidden">'), []);
  assert.deepEqual(addedTemplateControls(old, old + old + '<dialog></dialog>').map(([id]) => id), ['action','sheet']);
  const shaped = '<button class="px-4 rounded-md">Save</button>';
  assert.deepEqual(addedTemplateControls(shaped, shaped.replace('rounded-md', 'ui-corner')), []);
  assert.equal(addedTemplateControls(shaped, shaped.replace('px-4', 'px-8')).length, 1);
});

test('catalog ownership, consumer references and explicit PR selection are required', () => {
  const {patterns} = parseRegistry(readFileSync('docs/ui/architecture-registry.json','utf8'));
  assert.deepEqual(validatePatterns(patterns, patterns), []);
  assert.deepEqual(verifySelection('UI families: sheet, tracking', patterns), []);
  assert.ok(verifySelection('UI families: history', patterns, ['tracking']).length);
  for (const body of ['', 'UI families: made-up']) assert.ok(verifySelection(body, patterns).length);
  const copy = structuredClone(patterns);
  delete copy.group;
  copy.sheet.owners['frontend/ui/Button.jsx'] = ['Button'];
  copy.clone = copy.markdown;
  copy.date.example = 'frontend/ui/Spinner.jsx';
  const errors = validatePatterns(copy, patterns).join('\n');
  for (const problem of ['group: canonical','sheet: canonical','duplicate canonical','evaluated families','catalog example']) assert.match(errors,new RegExp(problem));
});

test('registry never silently loses an owner or platform record to a duplicate key', () => {
  assert.throws(() => parseRegistry('{"universal":{"Button":1,"Button":2}}'), /Duplicate registry key "Button"/);
  assert.throws(() => parseRegistry('{"web":1,"\\u0077eb":2}'), /Duplicate registry key "web"/);
  assert.deepEqual(parseRegistry('{"a":{"web":1},"b":{"web":2}}'), {a:{web:1},b:{web:2}});
});

test('retire the unused MusicView modal API while retaining live album and relation parts', () => {
  const page = readFileSync('frontend/pages/MusicView.jsx', 'utf8');
  for (const symbol of ['SheetModal','NotesModal','TrackingModal','DateEntryModal',
    'ArtistPage','AlbumPage','TrackPage','ShowPage']) {
    assert.ok(!page.includes('function ' + symbol + '('), 'duplicate MusicView.' + symbol);
  }
  for (const grid of ['MusicAlbumGrid','MusicRelationGrid']) assert.ok(page.includes('<' + grid));
  assert.deepEqual(controlDebt("import { MusicView } from '../pages/MusicView'"), []);
  assert.deepEqual(controlDebt("import { TrackingModal as Edit } from '../pages/MusicView'"), ['tracking']);
  assert.deepEqual(controlDebt("export { DateEntryModal as Picker } from './MusicView.jsx'"), ['date']);
  assert.deepEqual(controlDebt("export * from './MusicView'"), ['tracking']);
  assert.deepEqual(controlDebt('const v=<Button tone="ghost" palette={palette}/>'), []);
  for (const tone of ['ghost', 'text', 'text-quiet']) assert.deepEqual(controlDebt(`const v=<Button tone="${tone}"/>`), []);
  assert.deepEqual(controlDebt('const v=<Button tone="loud"/>'), ['action']);
  assert.deepEqual(controlDebt('const v=<Button tone="purple" palette={palette}/>'), ['action']);
  const step = 'const v=<Pressable accessibilityRole="button" style={{backgroundColor:color}}/>';
  assert.deepEqual(controlDebt(step,'','frontend/ui/DateTimePicker.jsx'), []);
  assert.deepEqual(controlDebt(step,'','expo/app/screens/DateTimePicker.jsx'), ['action']);
});

test('selection requires a changed render site bound to the catalog module', () => {
  const patterns = parseRegistry(readFileSync('docs/ui/architecture-registry.json','utf8')).patterns;
  const prefix = "import {Button as Save} from './Button'; ";
  const changes = (code, before = '') => selectionEvidence(before, code, 'frontend/ui/Editor.jsx', patterns);
  for (const source of [
    "import {Button as Save} from './Other'; export const Editor = () => <Save/>",
    prefix + "export const Editor = () => null",
    prefix + "export const Editor = () => false && <Save/>",
    prefix + "export const Editor = () => true || <Save/>",
    prefix + "export const Editor = () => (<Save/>, null)",
    prefix + "export function Editor(){ return null; return <Save/> }",
    prefix + "export const Editor = () => <View onPress={() => <Save/>}/>",
    prefix + "export const Editor = Save => <Save/>",
    prefix + "export function Editor(){const x = <Save/>; return null}",
    prefix + "function Unused(){return <Save/>} export const Editor = () => null",
    prefix + "export const Editor = () => fake.createElement(Save)",
  ]) assert.deepEqual(changes(source), [], source);
  const actual = prefix + "export const Editor = () => <Save/>";
  assert.deepEqual(changes(actual + '; export const x = 1', actual), []);
  for (const source of [
    actual,
    prefix + "export function Editor(){const x = <Save/>; return x}",
    "import * as UI from './Button'; export const Editor = () => <UI.Button/>",
    prefix + "import {createElement as h} from 'react'; export const Editor = () => h(Save)",
  ]) assert.deepEqual(changes(source), ['action']);
  const check = body => verifySelection(body, patterns, ['action','group'], ['action','group']);
  for (const body of ['UI families: action', 'UI families: action, group, date',
    '<!--\nUI families: action, group\n-->', 'UI composition: this is ordinary layout']) assert.ok(check(body).length);
  assert.deepEqual(check('UI families: group, action'), []);
  assert.deepEqual(verifySelection('UI composition: rearranged heading and image only', patterns, [], []), []);
});

test('literal spread overrides do not bypass the interaction contract', () => {
  assert.deepEqual(controlDebt('<Button {...{tone:"neon"}}/>'), ['action']);
});

test('PR selection must be visible as a complete declaration', () => {
  const patterns = { action: {} };
  const line = 'UI families: action';
  for (const body of ['UI fam<!-- hidden -->ilies: action', '<!--\n' + line,
    '~~~~md\n~~~\n' + line + '\n~~~~', '```\n' + line, '<!--\n' + line + '\n-->']) {
    assert.ok(verifySelection(body, patterns, ['action'], ['action']).length);
  }
  assert.deepEqual(verifySelection('<!-- template --!>\n' + line, patterns, ['action'], ['action']), []);
  assert.deepEqual(verifySelection('<!-- template -->\r\n' + line, patterns, ['action'], ['action']), []);
});

test('one hand-built tab with selected state is one navigation candidate', () => {
  assert.deepEqual(controlDebt('const x=<Pressable accessibilityRole="tab" accessibilityState={{selected}}/>'), ['navigation']);
  assert.deepEqual(controlDebt('const x=<Pressable accessibilityRole="radio" accessibilityState={{checked}}/>'), ['selection']);
});

test('each shared control must account for all and only the families in its implementation', () => {
  const file = 'frontend/ui/Editor.js';
  const { patterns } = parseRegistry(readFileSync('docs/ui/architecture-registry.json','utf8'));
  const check = families => designDecisionErrors(file, { families, kind: 'composition', reuse: 'Button saves the grouped editor' },
    patterns, ['group', 'action']);
  assert.deepEqual(check(['action','group']), []);
  assert.match(check(['action'])[0], /rendered family group/);
  assert.match(check(['action','group','rating'])[0], /declared rating/);
  assert.ok(check([]).length);
});

import { planInteraction } from './ui_patterns.mjs';
import { designAccepted, referenceStatus, reviewScope } from './ui_review.mjs';

test('registered controls can still form a poor interaction', () => {
  for (const [jsx, family] of [
    ['<View><Button/><Button tone="primary"/></View>', 'action'],
    ['<Button palette={{primary:{background:"#4338ca"}}}/>', 'action'],
    ['<Button icon={saveIcon} onPress={save}/>', 'action'],
    ['<Button tone="danger-solid" autoFocus/>', 'confirmation'],
    ['<RowGroup><RowGroup><GroupedRow/></RowGroup></RowGroup>', 'group'],
    ['<GroupedRow onPress={edit}><Button onPress={erase}/></GroupedRow>', 'group'],
    ['<GroupedSwitchRow onPress={save}/>', 'group'],
    ['<GroupedSwitchRow variant="web" />', 'group'],
    ['<GroupedSelectRow onValueChange={setChoice}/>', 'selection'],
    ['<ScrollView><ScrollView/></ScrollView>', 'sheet'],
  ]) {
    assert.deepEqual(controlDebt('const task=' + jsx), [family], jsx);
    assert.deepEqual(controlDebt('const task=' + jsx, 'const task=' + jsx), []);
  }
  const alias = "import {Button as Send} from './Button'; export const X=()=>";
  assert.deepEqual(controlDebt(alias + '<View><Send/><Send/></View>'), ['action']);
  assert.deepEqual(controlDebt(alias + '<Send {...{icon:saveIcon}}/>'), ['action']);
  assert.deepEqual(controlDebt('<GroupedSwitchRow variant="web"/>','','frontend/ui/Field.web.jsx'), []);
  assert.deepEqual(controlDebt('<RowGroup variant="web"/>','','frontend/ui/mountCollectionCopyFields.jsx'), []);
  assert.deepEqual(controlDebt('<ScrollView><ScrollView horizontal /></ScrollView>'), []);
  assert.deepEqual(controlDebt('<Button icon={edit} accessibilityLabel={labels.edit}/>'), []);
  assert.deepEqual(controlDebt('<Button label="Save" busy={pending} onPress={save}/>'), []);
  assert.deepEqual(controlDebt('<Button busy={pending} disabled={pending || invalid} palette={theme}/>'), []);
  assert.deepEqual(controlDebt('<RowGroup><GroupedSwitchRow value={enabled} onValueChange={setEnabled}/></RowGroup>'), []);
  // Intent cannot be inferred from valid JSX. Review the outcome of this callback.
  assert.deepEqual(controlDebt('<Button label="Keep" onPress={eraseAll}/>'), []);
});

test('a new design decision must identify the reused API and new families need an actual owner', () => {
  const { patterns } = parseRegistry(readFileSync('docs/ui/architecture-registry.json','utf8'));
  const check = (reuse, kind = 'composition') => designDecisionErrors('frontend/ui/Feature.jsx',
    { families: ['action'], kind, reuse, gap: 'different screen' }, patterns, ['action']);
  for (const text of ['yes', 'Button', 'looks good to me', 'TODO Button is here']) assert.ok(check(text).length);
  assert.ok(check('Button commits the playlist draft','new').length);
  assert.deepEqual(check('Button commits the playlist draft'), []);
});

test('review uses base ownership including platform siblings and separates sign-off from verification', () => {
  const reg = { patterns: { action: { owners: { 'frontend/ui/Button.jsx': ['Button'] }, example: 'Screen.jsx' } } };
  const inspect = (files, next = reg, ledger = '') => reviewScope(reg, next, files, '', ledger);
  assert.deepEqual(inspect(['frontend/ui/Button.native.jsx','frontend/ui/Button.web.jsx']), ['action']);
  assert.deepEqual(inspect(['frontend/ui/Modal.ios.jsx']), ['foundation']);
  assert.deepEqual(inspect(['frontend/ui/Favorite.jsx'], { ...reg, universal: {
    'frontend/ui/Favorite.jsx': { verification: { web: {status:'verified'} }, design: {kind:'composition'} },
  }}), []);
  assert.deepEqual(inspect([], {patterns:{}}), ['action']);
  assert.deepEqual(inspect([], {patterns:{ ...reg.patterns, alternate: reg.patterns.action }}), ['alternate']);
  assert.deepEqual(inspect([], {patterns:{action:{...reg.patterns.action,example:'Alternate.jsx'}}}), ['action']);
  assert.deepEqual(inspect([],reg,'- Sign-off: owner'), ['sign-off']);
  assert.deepEqual(inspect(['scripts/ui_review.mjs']), ['policy']);
});

test('design acceptance follows who authored the change', () => {
  const context = { author:'contributor', head:'def', owner:'owner',
    permissions:{ writer:'write', reader:'read', contributor:'read' } };
  const review = (login, patch = {}) => ({ user:{login,type:'User'}, commit_id:'def', state:'APPROVED', body:'looks good', ...patch });
  const accepted = (reviews, patch = {}) => designAccepted({ ...context, reviews, ...patch }).accepted;
  // Maintainer-authored PRs need no further ceremony: marking ready is the
  // maintainer's acceptance, so authorization or ownership passes as-is.
  assert.equal(accepted([], { author:'writer' }), true);
  assert.equal(accepted([], { author:'owner', permissions:{} }), true);
  // Contributor PRs: a normal approving review from a maintainer, with no
  // machine-generated text, on the exact head commit.
  assert.equal(accepted([review('writer')]), true);
  assert.equal(accepted([review('owner')]), true); // The owner needs no permission lookup.
  for (const bad of [review('reader'), review('unknown'), review('contributor'),
    review('writer', { user:{login:'writer',type:'Bot'} }), review('writer', { commit_id:'abc' }),
    review('writer', { state:'COMMENTED' }), review('writer', { state:'DISMISSED' })]) {
    assert.equal(accepted([bad]), false);
  }
  // No approval at all stays pending, and a maintainer asking for changes
  // blocks acceptance until they re-review this revision.
  assert.equal(accepted([]), false);
  assert.equal(accepted([review('writer'), review('owner', { state:'CHANGES_REQUESTED' })]), false);
});

test('an ordinary sign-off does not approve a family and same-day changes invalidate references', () => {
  const p = { owners:{ 'Button.jsx':['Button'] }, example:'Editor.jsx' };
  const files = ['Button.jsx','Button.web.jsx','Editor.jsx'];
  const lookup = (text, changed) => referenceStatus('action',p,files,path=>path===changed?'new':'old',text);
  const ledger = '- Sign-off: test fixture. Covers `Button.jsx`, `Editor.jsx`.';
  assert.equal(lookup(ledger).status,'implementation only');
  const reviewed = ledger + ' Design reference: action@' + lookup(ledger).digest + '.';
  assert.equal(lookup(reviewed).status,'owner reference');
  for(const path of files) assert.equal(lookup(reviewed,path).status,'review again');
});

test('task guidance follows installed APIs without teaching a pending implementation as precedent', () => {
  const {patterns} = parseRegistry(readFileSync('docs/ui/architecture-registry.json','utf8'));
  assert.match(planInteraction('preference',patterns),/GroupedSelectRow/);
  assert.match(planInteraction('management',patterns,()=>''),/ManagementRow is absent/);
  assert.match(planInteraction('management',patterns,()=> 'export function ManagementRow(){}'),/Inspect ManagementRow/);
  assert.match(planInteraction('novel',patterns),/alternatives/);
});

test('the inventory CLI shares design advice and catches composition defects', () => {
  const file = 'frontend/ui/NewEditor.jsx';
  const result = JSON.parse(runNode(process.execPath, ['scripts/ui_patterns.mjs','--inventory'], {
    input: JSON.stringify({ [file]: 'const v=<RowGroup><RowGroup/></RowGroup>' }), encoding:'utf8',
  }));
  assert.match(result.files[file].findings[0].reason, /nested group/);
  assert.match(result.patterns.group.choose, /GroupedSwitchRow/);
});

test('a staged preference and a management migration can compose the selected families', () => {
  const {patterns} = parseRegistry(readFileSync('docs/ui/architecture-registry.json','utf8'));
  const file = 'frontend/ui/Task.jsx';
  const examples = [
    {
      families: ['group','action'], reuse: 'GroupedSelectRow selects one audience. FormSaveBar commits the draft.',
      source: `import {RowGroup, GroupedSelectRow} from './GroupedRows';
        import {FormSaveBar} from './FormSaveBar';
        export function Task({audience, options, update, dirty, pending, save, error}) {
          return <View><RowGroup title="Sharing">
            <GroupedSelectRow label="Default audience" value={audience} options={options}
              disabled={pending} onChange={event => update(event.target.value)}/>
          </RowGroup><FormSaveBar dirty={dirty} saving={pending} error={error} onSave={save}/></View>
        }`,
    },
    {
      families: ['group','selection'], reuse: 'GroupedRow opens an episode. DropdownMenu keeps alternatives separate.',
      source: `import {GroupedRow, RowGroup} from './GroupedRows';
        import {DropdownMenu, DropdownItem} from './DropdownMenu';
        export function Task({title, runtime, edit, menuTrigger, anchor, close, requestRemoval}) {
          return <RowGroup><View style={{flexDirection:'row', alignItems:'center'}}>
            <View style={{flex:1}}><GroupedRow label={title} value={runtime} onPress={edit}/></View>
            {menuTrigger}
            <DropdownMenu open={!!anchor} anchor={anchor} onClose={close} closeLabel="Close">
              <DropdownItem label="Remove episode" danger onPress={requestRemoval}/>
            </DropdownMenu></View></RowGroup>
        }`,
    },
  ];
  for (const {families, reuse, source} of examples) {
    const evidence = selectionEvidence('',source,file,patterns);
    assert.deepEqual(addedConstructions('',source,file), []);
    assert.deepEqual(designDecisionErrors(file,{kind:'composition',families,reuse},patterns,evidence), []);
    assert.deepEqual(verifySelection('UI families: '+families.join(', '),patterns,evidence,evidence), []);
  }
  assert.ok(designDecisionErrors(file,{kind:'composition',families:['action'],reuse:'FormSaveBar submits this task'},
    patterns,['action'],['Button']).length);
});

test('the inventory reports bare raw primitives as heuristic candidates, apart from deterministic findings', () => {
  const owner = 'frontend/ui/Button.jsx';
  const file = 'frontend/ui/NewEditor.jsx';
  const source = `import { Pressable, Alert } from 'react-native';
const v = <Pressable onPress={() => Alert.alert('Delete?')} />;`;
  const result = JSON.parse(runNode(process.execPath, ['scripts/ui_patterns.mjs', '--inventory'], {
    input: JSON.stringify({ [file]: source, [owner]: source }), encoding: 'utf8',
  }));
  assert.deepEqual(result.files[file].candidates.map(c => [c.id, c.reason]),
    [['action', 'bare Pressable'], ['confirmation', 'bare Alert.alert']]);
  assert.deepEqual(result.files[file].findings, [], 'a candidate is not a rule violation');
  assert.deepEqual(result.files[owner].candidates, [], 'a canonical owner is never its own debt');
  assert.ok(result.references.action, 'each family reports its design reference status');
});

test('ui:inventory answers per file with canonical use, debt, replacement and platform reach', () => {
  const file = 'expo/app/screens/ListDetailScreen.jsx';
  const out = JSON.parse(runNode('python3', ['scripts/expo_dashboard.py', '--worktree', '--inventory', '--json', '--file', file], { encoding: 'utf8' }));
  assert.deepEqual(out.rows.map(r => r.path), [file]);
  assert.ok(out.families.action.canonical > 0, 'canonical usage is counted');
  assert.match(out.families.action.replacement, /Button/);
  assert.equal(out.opportunities, out.rows[0].findings.length, 'every finding counts once');
  assert.ok(out.rows[0].findings.every(f => f.line > 0 && f.id && f.reason));
  const catalog = runNode('python3', ['scripts/expo_dashboard.py', '--worktree', '--catalog', '--family', 'action'], { encoding: 'utf8' });
  assert.match(catalog, /canonical\s+frontend\/ui\/Button\.jsx/);
  assert.match(catalog, /platform variant\s+frontend\/ui\/Button\.web\.jsx/);
});

test('a button that stops choosing its own look does not make its dialog a new one', () => {
  const dialog = (save, cancel = 'tone="surface"') => `import { Modal } from 'react-native'; import { Button } from './Button';
    const v = <Modal><Button label="Cancel" ${cancel} /><Button label="Save" ${save} /></Modal>;`;
  const before = dialog('palette={buttons}', 'tone="surface" palette={buttons}');
  assert.deepEqual(controlDebt(dialog(''), before), []);
  assert.deepEqual(controlDebt(dialog('size="base"'), before), []);
  assert.notDeepEqual(controlDebt(dialog('onPress={other}'), before), []);
  assert.ok(controlDebt(dialog('tone="danger-solid"'), before).includes('confirmation'));
});

test('a page cannot draw its own Back beside the one the device shows', () => {
  const own = jsx => `import { Pressable } from 'react-native'; import { Button } from './Button'; const v = ${jsx};`;
  for (const jsx of ['<Button label="Back" />', '<Button label={text.back} />', '<Pressable accessibilityLabel="Back" />']) {
    assert.ok(controlDebt(own(jsx), '').includes('navigation'), jsx);
  }
  assert.deepEqual(controlDebt(own('<PageBack label={text.back} />'), ''), []);
  assert.ok(!controlDebt(own('<Button label="Back to Ratings" />'), '').includes('navigation'));
});
