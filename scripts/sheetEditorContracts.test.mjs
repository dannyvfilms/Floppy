import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test, { after } from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';
import { installFakeDom } from './test-support/fakeDom.mjs';

const root = resolve(import.meta.dirname, '..');

async function loadRenderer() {
  const dir = await mkdtemp(join(tmpdir(), 'sheet-editor-contracts-'));
  after(() => rm(dir, { recursive: true, force: true }));
  const outfile = join(dir, 'contracts.cjs');
  await build({
    stdin: { resolveDir: root, contents: `
      export { default as React, act } from 'react';
      export { createRoot } from 'react-dom/client';
      export { renderToStaticMarkup } from 'react-dom/server';
      export { Button } from './frontend/ui/Button.native.jsx';
      export { Button as WebButton } from './frontend/ui/Button.web.jsx';
      export { Spinner } from './frontend/ui/Spinner.jsx';
      export { ListForm } from './frontend/ui/ListFormView.jsx';
      export { CollectionCopyDialog } from './frontend/ui/CollectionCopies.jsx';
      export { ConfirmDialog } from './frontend/settings/ConfirmDialog.jsx';
      export { RailModalProvider as WebRailModalProvider, RailModalHost as WebRailModalHost, Modal as WebModal } from './frontend/ui/Modal.web.jsx';
      export { SelectField } from './frontend/ui/SelectField.jsx';
      export { renderSelectRowPicker } from './expo/app/surfaces/SelectRowPicker.jsx';
      export { RatingCriteriaSheet } from './frontend/ui/RatingCriteriaSheet.jsx';
      export { RatingScaleEditor } from './frontend/ui/RatingScaleEditor.jsx';
    ` },
    outfile, bundle: true, platform: 'node', format: 'cjs', logLevel: 'error',
    resolveExtensions: ['.web.jsx', '.web.js', '.jsx', '.js', '.mjs', '.ts', '.tsx'],
    alias: {
      react: join(root, 'node_modules/react'),
      'react-native': join(root, 'node_modules/react-native-web'),
      'expo-image': join(root, 'scripts/test-support/expoImageStub.mjs'),
      'react-native-svg': join(root, 'scripts/test-support/reactNativeSvgStub.mjs'),
    },
    define: { 'process.env.NODE_ENV': '"development"', __DEV__: 'false' },
  });
  return (await import(pathToFileURL(outfile))).default;
}

const {
  React, act, createRoot, renderToStaticMarkup, Button, WebButton, Spinner, ListForm, CollectionCopyDialog,
  ConfirmDialog, WebRailModalProvider, WebRailModalHost, SelectField, renderSelectRowPicker, RatingCriteriaSheet, RatingScaleEditor,
} = await loadRenderer();

const RATING_PALETTE = {
  background: '#18181b', text: '#fafafa', textSecondary: '#d4d4d8', textMuted: '#a1a1aa',
  surface: '#27272a', surfaceStrong: '#3f3f46', surfaceMuted: '#52525b', border: '#3f3f46',
  accent: '#6366f1', accentStrong: '#4f46e5', accentText: '#ffffff', danger: '#ef4444', focusStyle: {},
};

function* walk(node) {
  if (typeof node === 'string') { yield node; return; }
  if (!node || typeof node !== 'object') return;
  if (Array.isArray(node)) {
    for (const child of node) yield* walk(child);
    return;
  }
  yield node;
  yield* walk(node.props?.children);
}
const findAll = (node, pred) => [...walk(node)].filter(n => n && typeof n === 'object' && pred(n));
const textsOf = node => [...walk(node)].filter(n => typeof n === 'string');

// The fake DOM has no event dispatch, so interactions call the props React
// attached to the rendered DOM nodes (the same props a real event would run).
function* domWalk(node) {
  yield node;
  for (const child of node.childNodes || []) yield* domWalk(child);
}
const domNodes = rootEl => [...domWalk(rootEl)];
const reactProps = node => {
  const key = node && Object.keys(node).find(k => k.startsWith('__reactProps$'));
  return key ? node[key] : null;
};
const findByLabel = (rootEl, label) => domNodes(rootEl).find(n => n.attributes?.['aria-label'] === label);
const setInputValue = (rootEl, label, value) => {
  const input = findByLabel(rootEl, label);
  assert.ok(input, `input ${label} is rendered`);
  const props = reactProps(input);
  if (props.onChangeText) props.onChangeText(value);
  else props.onChange({
    target: { value }, currentTarget: { value },
    nativeEvent: { text: value, target: { value } },
    preventDefault() {}, stopPropagation() {},
  });
};
const clickNode = node => {
  const props = reactProps(node);
  assert.ok(props, 'node carries React props');
  const event = { preventDefault() {}, stopPropagation() {}, button: 0, detail: 1, type: 'click', currentTarget: node, target: node, nativeEvent: { button: 0, detail: 1, preventDefault() {}, stopPropagation() {} } };
  if (props.onClick) props.onClick(event);
  else if (props.onPress) props.onPress(event);
  else assert.fail('node has no click/press handler');
};

test('Button pending shows a spinner beside the label on both adapters and keeps the resting name', () => {
  const onPress = () => {};
  const nativeOuter = Button({ label: 'Save', busy: true, pendingLabel: 'Saving…', onPress, palette: {} });
  const native = nativeOuter.type(nativeOuter.props);
  assert.ok(findAll(native, n => n.type === Spinner).length, 'native busy renders the shared Spinner');
  assert.ok(textsOf(native).includes('Saving…'), 'native busy shows the pending label');
  const target = native.props;
  assert.equal(target.disabled, true);
  assert.equal(target.onPress, undefined);
  assert.equal(target.accessibilityLabel, 'Save');
  assert.deepEqual(target.accessibilityState, { disabled: true, busy: true });

  const restingOuter = Button({ label: 'Save', onPress, palette: {} });
  const resting = restingOuter.type(restingOuter.props);
  assert.equal(findAll(resting, n => n.type === Spinner).length, 0);
  assert.ok(textsOf(resting).includes('Save'));

  const web = WebButton({ label: 'Save', busy: true, pendingLabel: 'Saving…', onPress, palette: {} });
  assert.equal(web.props.disabled, true);
  assert.equal(web.props.onClick, undefined);
  assert.equal(web.props['aria-busy'], true);
  assert.equal(web.props['aria-label'], 'Save', 'web busy keeps the resting accessible name');
  assert.ok(findAll(web, n => n.type === Spinner).length, 'web busy renders the shared Spinner');
  assert.ok(textsOf(web).includes('Saving…'));
});

test('a confirmation inside the web rail host renders in the host overlay', async t => {
  const doc = installFakeDom();
  const host = doc.createElement('div');
  const rootEl = createRoot(host);
  t.after(async () => { await act(() => rootEl.unmount()); });
  const tree = React.createElement(WebRailModalProvider, { enabled: true },
    React.createElement(React.Fragment, null,
      React.createElement(ConfirmDialog, {
        visible: true, title: 'Delete', message: 'Delete this list? This cannot be undone.',
        confirmLabel: 'Delete list', cancelLabel: 'Cancel', onCancel() {}, onConfirm() {},
      }),
      React.createElement(WebRailModalHost)));
  await act(async () => rootEl.render(tree));
  const text = doc.body.textContent || host.textContent;
  assert.match(text, /Delete this list\? This cannot be undone\./);
  assert.match(text, /Delete list/);
});

test('list editor guards dirty dismissal and restores cleanliness when reverted', async t => {
  const doc = installFakeDom();
  const host = doc.createElement('div');
  const rootEl = createRoot(host);
  t.after(async () => { await act(() => rootEl.unmount()); });
  let captured;
  let closes = 0;
  const renderSheet = sheet => { captured = sheet; return sheet.children; };
  await act(async () => rootEl.render(React.createElement(ListForm, {
    mode: 'edit', renderSheet, canDelete: true,
    list: { name: 'Films', visibility: 'private', tags: ['a'], members: [{ id: 'sam', name: 'Sam', handle: '@sam', role: 'owner' }] },
    onClose: () => { closes += 1; }, onSubmit() {}, onDelete() {},
  })));
  assert.equal(captured.dismissGuarded, false);
  await act(async () => captured.onClose());
  assert.equal(closes, 1, 'clean draft closes immediately');

  await act(async () => setInputValue(host, 'Name', 'Films 2'));
  assert.equal(captured.dismissGuarded, true, 'edited draft is guarded');
  await act(async () => captured.onClose());
  assert.equal(closes, 1, 'dirty close is held for confirmation');
  const discard = findAll(captured.children, n => n.type === ConfirmDialog && n.props.visible)[0];
  assert.ok(discard, 'discard confirmation is presented');
  assert.equal(discard.props.confirmLabel, 'Discard Changes');
  await act(async () => discard.props.onCancel());
  assert.equal(closes, 1, 'Keep Editing writes nothing and keeps the draft');
  await act(async () => setInputValue(host, 'Name', 'Films'));
  assert.equal(captured.dismissGuarded, false, 'reverting to the initial value is clean again');
});

test('member role picker moves a membership in place through the submit payload', async t => {
  const doc = installFakeDom();
  const host = doc.createElement('div');
  const rootEl = createRoot(host);
  t.after(async () => { await act(() => rootEl.unmount()); });
  let captured;
  let submitted;
  await act(async () => rootEl.render(React.createElement(ListForm, {
    mode: 'edit', renderSheet: sheet => { captured = sheet; return sheet.children; },
    list: {
      name: 'Films', visibility: 'private',
      members: [
        { id: 'sam', name: 'Sam', handle: '@sam', role: 'owner' },
        { id: 'mina', name: 'Mina', handle: '@mina', role: 'collaborator' },
      ],
    },
    onClose() {}, onSubmit: values => { submitted = values; }, onDelete() {},
  })));
  // Drive the canonical select through its own onChange contract (the same
  // shape GroupedSelectRow uses); portal presentation is verified on real
  // platforms, the fake DOM cannot run RNW's press responder sequence.
  const trigger = domNodes(host).find(n => n.attributes?.['aria-label'] === 'Mina Role' && n.attributes?.role === 'button')
    || findByLabel(host, 'Mina Role');
  assert.ok(trigger, 'collaborator row carries the canonical role select trigger');
  const fiberKey = Object.keys(trigger).find(k => k.startsWith('__reactFiber$'));
  assert.ok(fiberKey, 'trigger fiber is reachable');
  let pickerFiber;
  for (let fiber = trigger[fiberKey]; fiber; fiber = fiber.return) {
    if (fiber.type === SelectField) { pickerFiber = fiber; break; }
  }
  assert.ok(pickerFiber, 'collaborator row carries the canonical role select');
  assert.deepEqual(pickerFiber.memoizedProps.options.map(o => o.value), ['collaborator', 'viewer']);
  await act(async () => pickerFiber.memoizedProps.onChange({ target: { value: 'viewer' } }));
  await act(async () => captured.primaryAction.onPress());
  assert.equal(submitted.members.find(m => m.id === 'mina').role, 'viewer');
  assert.equal(submitted.members.filter(m => m.id === 'mina').length, 1, 'still one membership per identity');
});

test('pending save and delete are distinct toolbar and confirmation states', () => {
  let captured;
  renderToStaticMarkup(React.createElement(ListForm, {
    mode: 'edit', renderSheet: sheet => { captured = sheet; return sheet.children; },
    pendingAction: 'delete', canDelete: true,
    list: { name: 'Films', visibility: 'private', members: [] },
    onClose() {}, onSubmit() {}, onDelete() {},
  }));
  assert.equal(captured.primaryAction.busy, false, 'save does not appear busy during delete');
  assert.equal(captured.primaryAction.disabled, true, 'save is blocked while delete runs');
  assert.equal(captured.dismissGuarded, true, 'dismissal is guarded while delete runs');
  const del = findAll(captured.children, n => n.props?.label === 'Delete' && n.props?.pendingLabel === 'Deleting…')[0];
  assert.ok(del, 'delete trigger carries its pending label');
  assert.equal(del.props.busy, true);
  const confirm = findAll(captured.children, n => n.type === ConfirmDialog && n.props.confirmLabel === 'Delete list')[0];
  assert.ok(confirm, 'delete confirmation is in the sheet tree');
  assert.equal(confirm.props.busy, true, 'confirmation busy matches the delete mutation');
});

test('collection editor uses the toolbar contract and guards dirty dismissal in a sheet', async t => {
  const doc = installFakeDom();
  const host = doc.createElement('div');
  const rootEl = createRoot(host);
  t.after(async () => { await act(() => rootEl.unmount()); });
  let captured;
  let closes = 0;
  function Probe() {
    const [values, setValues] = React.useState({ location: 'Shelf 4' });
    return React.createElement(CollectionCopyDialog, {
      visible: true, canMutate: true,
      item: { title: 'Pilot' }, fields: [{ name: 'location', label: 'Location', type: 'text' }],
      values, onChange: (key, value) => setValues(current => ({ ...current, [key]: value })),
      renderSheet: sheet => { captured = sheet; return sheet.children; },
      onClose: () => { closes += 1; }, onSave() {},
    });
  }
  await act(async () => rootEl.render(React.createElement(Probe)));
  assert.equal(captured.editor, true);
  assert.equal(captured.primaryAction.label, 'Add Copy');
  assert.equal(captured.dismissGuarded, false);
  await act(async () => setInputValue(host, 'Location', 'Shelf 5'));
  assert.equal(captured.dismissGuarded, true, 'edited copy values are guarded');
  await act(async () => captured.onClose());
  assert.equal(closes, 0, 'dirty close is held for confirmation');
  const discard = findAll(captured.children, n => n.type === ConfirmDialog && n.props.visible)[0];
  assert.ok(discard, 'discard confirmation is presented in the sheet');
  await act(async () => discard.props.onConfirm());
  assert.equal(closes, 1, 'Discard Changes closes without persisting');
});

test('rating criteria sheet guards dirty dismissal and never restores after Done', async t => {
  const doc = installFakeDom();
  const host = doc.createElement('div');
  const rootEl = createRoot(host);
  t.after(async () => { await act(() => rootEl.unmount()); });
  const scale = { id: 2, name: 'Film score', tiers: 1,
    criteria: [{ id: 1, name: 'Story', min: 0, max: 10, weight: 1 }] };
  const calls = [];
  let captured;
  let setExternalValues;
  function Probe() {
    const [values, setValues] = React.useState({});
    setExternalValues = setValues;
    return React.createElement(RatingCriteriaSheet, {
      open: true, scale, values, palette: RATING_PALETTE,
      onChange: (key, value) => setValues(current => ({ ...current, [key]: value })),
      onClose: () => calls.push('done'),
      onCancel: () => { calls.push('cancel'); setValues({}); },
      renderSheet: sheet => { captured = sheet; return sheet.children; },
    });
  }
  await act(async () => rootEl.render(React.createElement(Probe)));
  assert.equal(captured.editor, true);
  assert.equal(captured.primaryAction.label, 'Done');
  assert.equal(captured.dismissGuarded, false);
  await act(async () => setExternalValues({ 'criterion:1': '9' }));
  assert.equal(captured.dismissGuarded, true, 'edited criteria are guarded');
  await act(async () => captured.onRequestClose());
  assert.deepEqual(calls, [], 'dirty close is held for confirmation');
  const discard = findAll(captured.children, n => n.type === ConfirmDialog && n.props.visible)[0];
  assert.ok(discard, 'discard confirmation is presented');
  assert.equal(discard.props.confirmLabel, 'Discard Changes');
  await act(async () => discard.props.onCancel());
  assert.deepEqual(calls, [], 'Keep Editing writes nothing and keeps the draft');
  await act(async () => discard.props.onConfirm());
  assert.deepEqual(calls, ['cancel'], 'Discard Changes restores through onCancel');
  await act(async () => setExternalValues({ 'criterion:1': '9' }));
  await act(async () => captured.primaryAction.onPress());
  assert.deepEqual(calls, ['cancel', 'done']);
  await act(async () => captured.onRequestClose());
  assert.deepEqual(calls, ['cancel', 'done'], 'a dismissal after Done must not restore the previous rating');
});

test('rating scale editor guards dirty dismissal, confirms delete, and keeps pending actions distinct', async t => {
  const doc = installFakeDom();
  const host = doc.createElement('div');
  const rootEl = createRoot(host);
  t.after(async () => { await act(() => rootEl.unmount()); });
  const scale = { id: 2, name: 'Film score', tiers: 1,
    criteria: [{ id: 1, name: 'Story', min: 0, max: 10, weight: 1 }] };
  let captured;
  let closes = 0;
  let deletes = 0;
  let setExternalDraft;
  function Probe() {
    const [draft, setDraft] = React.useState(scale);
    setExternalDraft = setDraft;
    return React.createElement(RatingScaleEditor, {
      open: true, draft, palette: RATING_PALETTE,
      onChange: setDraft, onSave() {}, onDelete: () => { deletes += 1; },
      onClose: () => { closes += 1; },
      renderSheet: sheet => { captured = sheet; return sheet.children; },
    });
  }
  await act(async () => rootEl.render(React.createElement(Probe)));
  assert.equal(captured.editor, true);
  assert.equal(captured.primaryAction.label, 'Save');
  assert.equal(captured.primaryAction.pendingLabel, 'Saving…');
  assert.equal(captured.dismissGuarded, false);
  await act(async () => setExternalDraft({ ...scale, name: 'Films 2' }));
  assert.equal(captured.dismissGuarded, true, 'edited draft is guarded');
  await act(async () => captured.onRequestClose());
  assert.equal(closes, 0, 'dirty close is held for confirmation');
  const discard = findAll(captured.children, n => n.type === ConfirmDialog && n.props.visible)[0];
  assert.ok(discard, 'discard confirmation is presented in the sheet');
  assert.equal(discard.props.confirmLabel, 'Discard Changes');
  await act(async () => discard.props.onCancel());
  assert.equal(closes, 0, 'Keep Editing writes nothing and keeps the draft');
  await act(async () => setExternalDraft(scale));
  assert.equal(captured.dismissGuarded, false, 'reverting to the initial draft is clean again');
  const deleteRow = findAll(captured.children, n => n.props?.label === 'Delete Rating Scale' && typeof n.props?.onPress === 'function')[0];
  assert.ok(deleteRow, 'delete row is in the sheet body');
  await act(async () => deleteRow.props.onPress());
  const confirm = findAll(captured.children, n => n.type === ConfirmDialog && n.props.visible && n.props.confirmLabel === 'Delete Rating Scale')[0];
  assert.ok(confirm, 'deletion needs its confirmation step');
  await act(async () => confirm.props.onConfirm());
  assert.equal(deletes, 1);

  let pending;
  renderToStaticMarkup(React.createElement(RatingScaleEditor, {
    open: true, draft: scale, palette: RATING_PALETTE, pendingAction: 'delete',
    onChange() {}, onSave() {}, onDelete() {}, onClose() {},
    renderSheet: sheet => { pending = sheet; return sheet.children; },
  }));
  assert.equal(pending.primaryAction.busy, false, 'save does not appear busy during delete');
  assert.equal(pending.primaryAction.disabled, true, 'save is blocked while delete runs');
  assert.equal(pending.dismissGuarded, true, 'dismissal is guarded while delete runs');
  const deleteConfirm = findAll(pending.children, n => n.type === ConfirmDialog && n.props.confirmLabel === 'Delete Rating Scale')[0];
  assert.equal(deleteConfirm.props.busy, true, 'confirmation busy matches the delete mutation');

  renderToStaticMarkup(React.createElement(RatingScaleEditor, {
    open: true, draft: scale, palette: RATING_PALETTE, pendingAction: 'save',
    onChange() {}, onSave() {}, onDelete() {}, onClose() {},
    renderSheet: sheet => { pending = sheet; return sheet.children; },
  }));
  assert.equal(pending.primaryAction.busy, true, 'save pending shows in the toolbar primary');
  assert.equal(pending.dismissGuarded, true, 'dismissal is guarded while save runs');
});

test('the Android row picker names a choice that only the long list holds', () => {
  const html = renderToStaticMarkup(renderSelectRowPicker({
    label: 'Platform', value: 'Dreamcast', options: [{ value: '', label: 'Select' }],
    customOptions: ['Dreamcast'], palette: RATING_PALETTE, onChange() {},
  }));
  assert.match(html, /aria-label="Platform: Dreamcast"/);
});
