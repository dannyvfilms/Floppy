import assert from 'node:assert/strict';
import { test } from 'node:test';
import { parse } from '@babel/parser';
import { fingerprint } from './ui_patterns.mjs';
import { rowFindings } from './ui_row_checks.mjs';

const scan = (source, file = 'frontend/pages/Example.jsx') =>
  rowFindings(parse(source, { sourceType: 'module', plugins: ['jsx'] }).program, file, fingerprint);

test('switches require a row-level press target', () => {
  for (const source of [
    "import { Switch } from 'react-native'; const X = () => <View><Text>Auto</Text><Switch /></View>;",
    "import { Switch, Pressable } from 'react-native'; const X = () => <View><Text>Auto</Text><Pressable onPress={toggle}><Switch /></Pressable></View>;",
    "import { Switch as Toggle } from 'react-native'; const X = () => <View><Text>Auto</Text><Toggle style={{ width: 30 }} /></View>;",
    "import * as RN from 'react-native'; const Toggle = RN.Switch; const X = () => <View><Text>Auto</Text><Toggle /></View>;",
    "const { Switch: Toggle } = require('react-native'); const X = () => <View><Text>Auto</Text><Toggle /></View>;",
  ]) {
    const hits = scan(source);
    assert.equal(hits.length, 1);
    assert.equal(hits[0].id, 'group');
    assert.equal(hits[0].reason, 'Make the whole labelled switch row pressable.');
    assert.equal(hits[0].key, scan('\n' + source)[0].key);
  }
});

test('row targets and standalone switches are accepted', () => {
  for (const source of [
    "import { Switch, Pressable } from 'react-native'; const X = () => <Pressable onPress={toggle}><Text>Auto</Text><Switch /></Pressable>;",
    "import { Switch, Pressable } from 'react-native'; const X = () => <GroupedRow label='Test' onPress={toggle}><Switch /></GroupedRow>;",
    "import { Switch as Toggle, TouchableOpacity as Row } from 'react-native'; const X = () => <Row {...{ onPress: toggle }}><Text>Auto</Text><View><Toggle /></View></Row>;",
  ]) {
    assert.deepEqual(scan(source), []);
  }
  assert.deepEqual(scan("import { Switch } from 'react-native'; const X = () => <Switch accessibilityLabel='Standalone' />;"), []);
  assert.deepEqual(scan("import { Switch } from './custom'; const X = () => <Switch />;"), []);
});

test('native picker adapters must accept disabled state', () => {
  const path = 'expo/app/surfaces/SelectRowPicker.ios.jsx';
  for (const source of [
    'export function renderSelectRowPicker({ value, onChange }) { return <Menu />; }',
    'export function renderSelectRowPicker({ label = "A", options }) { return <Picker />; }',
    'export function renderSelectRowPicker({ value }) { return <CustomSearchPicker />; }',
    'export function renderSelectRowPicker({ disabled }) { return <Menu />; }',
    'export function renderSelectRowPicker({ disabled }) { return flag ? <Menu disabled={disabled} /> : <CustomSearchPicker />; }',
  ]) {
    assert.equal(scan(source, path)[0].reason, 'Forward disabled to the native picker control.');
  }
  for (const source of [
    'export function renderSelectRowPicker({ disabled, value }) { return <Menu disabled={disabled} />; }',
    'export function renderSelectRowPicker({ value, ...props }) { return <Menu {...props} />; }',
    'export function renderSelectRowPicker({ disabled }) { if (disabled) return null; return <Menu />; }',
  ]) assert.deepEqual(scan(source, path), []);
});

test('grouped row passes disabled to the custom picker', () => {
  const path = 'frontend/ui/GroupedRows.jsx';
  for (const source of [
    'const x = renderPicker({ value: select.value });',
    'const x = renderPicker({ onChange: select.onChange });',
    'const x = renderPicker({ label, options });',
    'const x = renderPicker({ disabled: false });',
    'const x = renderPicker({ ...select, disabled: false });',
  ]) assert.equal(scan(source, path)[0].reason, 'Forward select.disabled to renderPicker.');
  for (const source of [
    'const x = renderPicker({ disabled: select.disabled, value: select.value });',
    'const x = renderPicker({ ...select, value: select.value });',
  ]) assert.deepEqual(scan(source, path), []);
});
