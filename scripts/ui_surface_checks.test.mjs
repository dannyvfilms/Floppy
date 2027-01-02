import assert from 'node:assert/strict';
import { test } from 'node:test';
import { parse } from '@babel/parser';
import { fingerprint } from './ui_patterns.mjs';
import { surfaceFindings, surfaceAdvisories } from './ui_surface_checks.mjs';

const program = source => parse(source, { sourceType: 'module', plugins: ['jsx'] }).program;
const scan = source => surfaceFindings(program(source), 'frontend/pages/Test.jsx', fingerprint);
const advise = source => surfaceAdvisories(program(source), 'frontend/pages/Test.jsx', fingerprint);

test('nested surfaces are found through wrappers and aliases', () => {
  for (const source of [
    "import { RowGroup, GroupSurface } from './GroupedRows'; const X = () => <RowGroup><View><GroupSurface /></View></RowGroup>;",
    "import { SettingsCard as Card } from './SettingsCard'; const X = () => <Card><View><Card /></View></Card>;",
    "import * as UI from './GroupedRows'; const Group = UI.RowGroup; const X = () => <Group><View><UI.RowGroup /></View></Group>;",
    "const X = () => <SettingsCard><View><GroupSurface /></View></SettingsCard>;",
  ]) {
    const hits = scan(source);
    assert.ok(hits.length > 0);
    assert.equal(hits[0].key, scan('\n' + source)[0].key);
  }
});

test('bare content, separate sheets and direct checks are left alone', () => {
  for (const source of [
    "const X = () => <SettingsCard><View><SettingsCard framed={false} /></View></SettingsCard>;",
    "const X = () => <SettingsCard><RatingSheet><RowGroup /></RatingSheet></SettingsCard>;",
    "const X = () => <RowGroup><GroupSurface /></RowGroup>;",
    "const X = () => <SettingsCard><SetupGuide guide={{ bare: true }} /></SettingsCard>;",
    "const X = () => <SettingsCard><View style={{ backgroundColor: 'transparent', borderRadius: 12 }}><Text>Info</Text></View></SettingsCard>;",
    "const X = () => <RowGroup><TextInput /><Switch /></RowGroup>;",
  ]) assert.deepEqual(scan(source), [], source);
});

test('framed settings and guides remain surfaces', () => {
  for (const source of [
    "const X = () => <RowGroup><View><SettingsCard framed /></View></RowGroup>;",
    "const X = () => <SettingsCard><SetupGuide guide={{ bare: false }} /></SettingsCard>;",
    "const X = () => <SettingsCard><MediaCard /></SettingsCard>;",
  ]) {
    assert.equal(scan(source).length, source.includes('SettingsCard><MediaCard') || source.includes('SettingsCard><SetupGuide') ? 0 : 1, source);
  }
});

test('inline painted panels and style overrides are resolved in order', () => {
  for (const source of [
    "const X = () => <SettingsCard><View style={{backgroundColor: 'white', borderRadius: 12, padding: 16}}><Text>Panel</Text></View></SettingsCard>;",
    "const X = () => <SettingsCard><View style={styles.panel}><Text>Panel</Text></View></SettingsCard>; const styles = StyleSheet.create({panel: {backgroundColor: 'white', borderRadius: 12}});",
    "const X = () => <SettingsCard><View style={[styles.transparent, styles.panel]} /></SettingsCard>; const styles = StyleSheet.create({panel: {backgroundColor: 'white', borderRadius: 12}, transparent: {backgroundColor: 'transparent'}});",
  ]) {
    assert.deepEqual(scan(source), []);
    assert.equal(advise(source).length, 1, source);
  }
  assert.deepEqual(scan("const X = () => <SettingsCard><View style={[styles.panel, styles.transparent]} /></SettingsCard>; const styles = StyleSheet.create({panel: {backgroundColor: 'white', borderRadius: 12}, transparent: {backgroundColor: 'transparent'}});"), []);
});

test('controls, alerts, artwork and conditional framing never block', () => {
  for (const source of [
    "const X = () => <SettingsCard><View style={{backgroundColor: 'white', borderRadius: 12, padding: 16}}><TextField /></View></SettingsCard>;",
    "const X = () => <SettingsCard><View style={{backgroundColor: 'white', borderRadius: 12, padding: 16}}><Text>Warning</Text></View></SettingsCard>;",
    "const X = () => <SettingsCard><MediaCard /></SettingsCard>;",
    "const X = () => <SettingsCard framed={!embedded}><RowGroup /></SettingsCard>;",
    "const X = () => <SettingsCard><View style={styles.panel}><Text>Copy code</Text></View></SettingsCard>; const styles = StyleSheet.create({panel: {backgroundColor: 'white', borderRadius: 12}});",
  ]) {
    assert.deepEqual(scan(source), [], source);
    assert.equal(advise(source).length, 1, source);
  }
});
