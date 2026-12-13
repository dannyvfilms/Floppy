import { strict as assert } from 'node:assert';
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

import { addedConstructions, addedTemplateControls, designDecisionErrors, parseRegistry, selectionEvidence, validatePatterns, verifySelection } from './ui_patterns.mjs';

const controlDebt = (after, before = '', file = 'expo/app/screens/Example.jsx') =>
  addedConstructions(before, after, file).map(f => f.id);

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

test('reject music tracking, picker, footer and confirmation duplicates', () => {
  assert.deepEqual(controlDebt('function Another({score,notes,status}) {return <View><RatingStars/><MarkdownNotes/></View>}'), ['tracking']);
  assert.deepEqual(controlDebt('const v=<DateTimePicker trackTime={false}/>'), ['date']);
  assert.deepEqual(controlDebt('const v=<View><Button tone="surface"/><Button busy={saving}/></View>'), ['action']);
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
  const patterns = { action: {}, group: {}, rating: {} };
  const check = families => designDecisionErrors(file, { families, kind: 'composition', reuse: 'grouped editor' },
    patterns, ['group', 'action']);
  assert.deepEqual(check(['action','group']), []);
  assert.match(check(['action'])[0], /rendered family group/);
  assert.match(check(['action','group','rating'])[0], /declared rating/);
  assert.ok(check([]).length);
});
