import test from 'node:test';
import assert from 'node:assert/strict';
import { parse } from '@babel/parser';
import { fingerprint } from './ui_patterns.mjs';
import { navigationFindings } from './ui_navigation_checks.mjs';

const imports = `import {Tabs as Destinations} from '../ui/controls/Navigation';
import {GroupSurface} from '../ui/GroupedRows';
import {StyleSheet, View} from 'react-native';`;
const nav = '<View role="navigation"><Destinations selected={model.tab} onSelect={selectTab}/></View>';
const body = "{model.tab === 'connection' ? <Connection/> : <Overview/>}";
const run = src => navigationFindings(parse(imports + src, {
  sourceType: 'module', plugins: ['jsx', 'typescript']
}).program, 'frontend/providers/Example.jsx', fingerprint);
for (const [name, source, count] of [
  ['group surface contains navigation and changed body', `<GroupSurface>${nav}${body}</GroupSurface>`, 1],
  ['painted local style contains navigation and changed body', `<View style={styles.card}>${nav}${body}</View>; const styles=StyleSheet.create({card:{backgroundColor:colors.surface}})`, 1],
  ['nested transparent wrapper in painted surface', `<GroupSurface><View>${nav}</View><View>${body}</View></GroupSurface>`, 1],
  ['tabs outside replaced group', `<View>${nav}<GroupSurface>${body}</GroupSurface></View>`, 0],
  ['transparent shared page parent', `<View>${nav}${body}</View>`, 0],
  ['section selector with no destination navigation', `<GroupSurface><Destinations selected={model.tab}/>${body}</GroupSurface>`, 0],
  ['unrelated conditional body', `<GroupSurface>${nav}{other === 'a' ? <A/> : <B/>}</GroupSurface>`, 0],
  ['page paint is not a replaced surface', `<View style={{backgroundColor:colors.page}}>${nav}${body}</View>`, 0],
  ['unknown spread can replace paint', `<View style={{backgroundColor:colors.surface,...unknown}}>${nav}${body}</View>`, 0],
  ['later paint wins over unknown spread', `<View style={{...unknown,backgroundColor:colors.surface}}>${nav}${body}</View>`, 1],
  ['transparent hex is not paint', `<View style={{backgroundColor:'#00000000'}}>${nav}${body}</View>`, 0],
  ['unknown component is not canonical tabs', `<GroupSurface><View role="navigation"><Other selected={model.tab}/></View>${body}</GroupSurface>`, 0],
]) test(name, () => assert.equal(run(source).length, count));

test('stable keys ignore formatting', () => {
  const a=run(`<GroupSurface>${nav}${body}</GroupSurface>`);
  const b=run(`<GroupSurface>\n${nav}\n${body}\n</GroupSurface>`);
  assert.equal(a[0].key,b[0].key);
});

test('unrelated tab properties do not create new debt', () => {
  const a=run(`<GroupSurface>${nav}${body}</GroupSurface>`);
  const b=run(`<GroupSurface>${nav.replace('onSelect={selectTab}', 'onSelect={selectTab} accessibilityHint="Choose section"')}${body}</GroupSurface>`);
  assert.equal(a[0].key,b[0].key);
});
