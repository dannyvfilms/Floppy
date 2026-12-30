import test from 'node:test';
import assert from 'node:assert/strict';
import { parse } from '@babel/parser';
import { fingerprint } from './ui_patterns.mjs';
import { typeFindings, typeObservations } from './ui_type_checks.mjs';
import { textRoleTable } from '../frontend/ui/textRoles.js';

const run = (source, file = 'frontend/Example.jsx') => typeFindings(parse(source, {
  sourceType: 'module', plugins: ['jsx', 'typescript']
}).program, file, fingerprint);
const imports = `import {Text as T, View, ScrollView, StyleSheet} from 'react-native';
import {textRoles as R, textRoleTable} from './textRoles';`;
for (const [name, source, expected, file] of [
  ['disabled scaling', '<T allowFontScaling={false}>Form</T>', ['Text scaling is disabled']],
  ['enabled scaling', '<T allowFontScaling>Form</T>', []],
  ['body cap', '<T maxFontSizeMultiplier={1.5} style={R.body}>Body</T>', ['Text scaling is capped outside permitted chrome']],
  ['unlimited body', '<T maxFontSizeMultiplier={0} style={R.body}>Body</T>', []],
  ['chip cap', '<Chip><T maxFontSizeMultiplier={1.5} style={R.label}>Chip</T></Chip>', []],
  ['title in chip is not chrome', '<Chip><T maxFontSizeMultiplier={1.5} style={R.pageTitle}>Title</T></Chip>', ['Text scaling is capped outside permitted chrome']],
  ['form inside chip is not chrome', '<Chip><Form><T maxFontSizeMultiplier={1.5} style={R.label}>Field</T></Form></Chip>', ['Text scaling is capped outside permitted chrome']],
  ['heading in chip is not chrome', '<Chip><T accessibilityRole="header" maxFontSizeMultiplier={1.5} style={R.label}>Title</T></Chip>', ['Text scaling is capped outside permitted chrome']],
  ['fixed ancestor', '<View style={{height: 40}}><View><T style={R.body}>Body</T></View></View>', ['Text has a fixed-height container']],
  ['equal min and max', '<View style={{minHeight: 30, maxHeight: 30}}><T style={R.body}>Body</T></View>', ['Text has a fixed-height container']],
  ['minimum grows', '<View style={{minHeight: 30}}><T style={R.body}>Body</T></View>', []],
  ['scrollport grows content', '<ScrollView style={{height: 100}}><T style={R.body}>Body</T></ScrollView>', []],
  ['spread override', '<T style={[R.body, {fontSize: 15}]}>Body</T>', ['Text fontSize overrides the platform role']],
  ['literal style needs semantic review', '<T style={styles.label}>Body</T>; const styles = StyleSheet.create({label: {fontSize: 15}})', []],
  ['visible text is not a glyph', '<T allowFontScaling={false}>✓ Done</T>', ['Text scaling is disabled']],
  ['visible accessible-hidden text still scales', '<T accessibilityElementsHidden allowFontScaling={false}>Visible</T>', ['Text scaling is disabled']],
  ['hidden sizing text', '<T style={{opacity: 0}} allowFontScaling={false}>Sizing</T>', []],
  ['symbol text', '<T allowFontScaling={false}>✓</T>', []],
  ['commented chart axis', '<T style={{/* chart axis */ fontSize: 9}}>Axis</T>', []],
  ['text mentioning heatmap is not a comment', '<T accessibilityRole="header" style={{fontSize: 9}}>Heatmap</T>', ['Literal text size needs a semantic role']],
  ['explicit other platform', '<T style={textRoleTable.body.ios}>Body</T>', ['Text uses another platform typography ramp'], 'frontend/Example.android.jsx'],
  ['correct platform', '<T style={textRoleTable.body.android}>Body</T>', [], 'frontend/Example.android.jsx'],
  ['style array last wins', '<T style={[{fontSize: 15}, R.body]}>Body</T>', []],
  ['inherited role size override', '<T style={R.body}><T style={{fontSize: 15}}>Nested</T></T>', ['Text fontSize overrides the platform role']],
  ['nested emphasis', '<T style={R.body}><T style={{fontWeight: "700"}}>Bold</T></T>', []],
  ['unknown spread invalidates old height', '<View style={{height: 40, ...dynamic}}><T style={R.body}>Body</T></View>', []],
  ['non text owner', '<View style={{fontSize: 15}}/>', []],
]) test(name, () => assert.deepEqual(run(imports + source, file).map(f => f.reason), expected));

test('formatting does not change the debt key', () => {
  const a = run(imports + '<T allowFontScaling={false}>Body</T>');
  const b = run(imports + '<T\n allowFontScaling={false}>Body</T>');
  assert.equal(a[0].key, b[0].key);
});

test('ambiguous literal and dynamic values remain reviewable', () => {
  const program = parse(imports + '<T style={[dynamic, {fontSize: 15}]}>Body</T>', {
    sourceType: 'module', plugins: ['jsx', 'typescript']
  }).program;
  const {review} = typeObservations(program, 'frontend/Example.jsx', fingerprint);
  assert.deepEqual(review.map(f => f.reason), ['Literal text size needs a semantic role', 'Dynamic text style or scaling needs rendered evidence']);
});

test('fixed icon and initial candidates remain advisory while titles are proven', () => {
  const source = `${imports}<View style={{height: 24}}><T>{content.glyph}</T><T>{title}</T></View>`;
  const program = parse(source, {sourceType: 'module', plugins: ['jsx']}).program;
  const {findings, review} = typeObservations(program, 'frontend/Example.jsx', fingerprint);
  assert.deepEqual(findings.map(f => f.reason), ['Text has a fixed-height container']);
  assert.deepEqual(review.map(f => f.reason), ['Fixed-height text role needs review']);
});

test('unknown cap ownership and chart cell geometry remain advisory', () => {
  const program = parse(imports + '<View style={{height: 26}}><T maxFontSizeMultiplier={1.5}>{cell.score}</T></View>', {
    sourceType: 'module', plugins: ['jsx']
  }).program;
  const {findings, review} = typeObservations(program, 'frontend/Example.jsx', fingerprint);
  assert.deepEqual(findings, []);
  assert.deepEqual(review.map(f => f.reason), ['Text scaling cap ownership needs review', 'Fixed-height text role needs review']);
});

test('every platform role rejects size and weight changes', () => {
  for (const [role, platforms] of Object.entries(textRoleTable)) for (const [platform, expected] of Object.entries(platforms)) {
    const file = `frontend/Example.${platform}.jsx`;
    const source = `${imports}<T style={textRoleTable.${role}.${platform}}>Text</T>`;
    assert.deepEqual(run(source, file), []);
    for (const [field, value] of [['fontSize', expected.fontSize + 1], ['fontWeight', '900']]) {
      const altered = `${imports}<T style={[textRoleTable.${role}.${platform}, {${field}: ${JSON.stringify(value)}}]}>Text</T>`;
      assert.ok(run(altered, file).some(f => f.reason === `Text ${field} overrides the platform role`), `${role} ${platform} ${field}`);
    }
    const other = platform === 'ios' ? 'android' : 'ios';
    assert.ok(run(`${imports}<T style={textRoleTable.${role}.${other}}>Text</T>`, file)
      .some(f => f.reason === 'Text uses another platform typography ramp'));
  }
});
