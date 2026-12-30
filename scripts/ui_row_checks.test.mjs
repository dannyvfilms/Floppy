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

test('group headings, dividers and explanations have one owner', () => {
  const imports = "import { RowGroup as Group, GroupHeading, RowDivider, GroupNote, GroupedRow } from './GroupedRows';";
  const cases = [
    ['<Group title="Settings"><GroupHeading title="Settings" /><GroupedRow label="Auto" /></Group>', 'Keep one heading for the row group.'],
    ['<Group title="Settings"><><View><GroupHeading title="Advanced" /></View></><GroupedRow label="Auto" /></Group>', 'Keep one heading for the row group.'],
    ['<Group><GroupHeading title="Appearance" /><GroupHeading title="Display" /><GroupedRow label="Theme" /></Group>', 'Keep one heading for the row group.'],
    ['<Group title="Settings"><GroupedRow label="Auto" /><RowDivider /><GroupedRow label="Alerts" /></Group>', 'RowGroup already inserts dividers between its rows.'],
    ['<Group title="Settings"><GroupedRow label="Auto" /><GroupNote>Help</GroupNote></Group>', 'Place the group explanation below the row group.'],
  ];
  for (const [jsx, reason] of cases) assert.equal(scan(imports + ' const X = () => ' + jsx + ';')[0].reason, reason);
  for (const jsx of [
    '<Group title="Settings" note="Help"><GroupedRow label="Auto" /><GroupedRow label="Alerts" /></Group>',
    '<Group title="Settings"><GroupedRow label="Heading" /></Group>',
    '<Group title="Settings"><GroupHeading>Ignored child</GroupHeading><GroupedRow label="Auto" /></Group>',
    '<Group title="Settings"><Group title="Advanced"><GroupedRow label="Auto" /></Group></Group>',
    '<Group title="Settings"><><GroupedRow label="A" /><RowDivider /><GroupedRow label="B" /></></Group>',
  ]) assert.deepEqual(scan(imports + ' const X = () => ' + jsx + ';'), []);
  assert.deepEqual(scan("import { RowGroup, GroupHeading } from './Other'; const X = () => <RowGroup title='A'><GroupHeading title='B' /></RowGroup>;"), []);
});

test('iOS select rows require their system picker when omission is certain', () => {
  const path = 'expo/app/surfaces/Example.ios.jsx';
  const imports = "import { GroupedSelectRow as Select } from '../../../frontend/ui/GroupedRows';";
  for (const props of ['', 'renderPicker={undefined}', 'renderPicker={null}', '{...{renderPicker: null}}', '{...props} renderPicker={null}']) {
    assert.equal(scan(imports + ' const X = () => <Select label="Type" ' + props + ' />;', path)[0].reason,
      'Use the iOS system picker for the select row.');
  }
  for (const props of ['renderPicker={renderSelectRowPicker}', '{...pickerProps}', 'renderPicker={null} {...pickerProps}',
    '{...{renderPicker: null, ...pickerProps}}', '{...{renderPicker: renderSelectRowPicker}}']) {
    assert.deepEqual(scan(imports + ' const X = () => <Select label="Type" ' + props + ' />;', path), []);
  }
  assert.deepEqual(scan(imports + ' const X = () => <Select label="Type" />;'), []);
  assert.deepEqual(scan("import { GroupedSelectRow } from './Other'; const X = () => <GroupedSelectRow />;", path), []);
  const wrong = imports + " import { renderBrowseSheet as sheet } from '../components/AdaptivePresentationSheet';";
  assert.equal(scan(wrong + ' const X = () => <Select renderPicker={sheet} />;', path)[0].reason,
    'Use the iOS system picker for the select row.');
  assert.deepEqual(scan(wrong + ' const X = () => <Select renderPicker={sheet} {...props} />;', path), []);
});

test('labelled raw switch in a canonical group needs a row target', () => {
  const source = "import {RowGroup} from './GroupedRows'; import {Text, Switch} from 'react-native';";
  assert.equal(scan(source + ' const X = () => <RowGroup title="Appearance"><Text>Dark mode</Text><Switch accessibilityLabel="Dark mode" /></RowGroup>;')[0].id, 'group');
});
