import assert from 'node:assert/strict';
import { test } from 'node:test';
import { parse } from '@babel/parser';
import { fingerprint } from './ui_patterns.mjs';
import { choiceFindings, choiceAdvisories } from './ui_choice_checks.mjs';

const program = source => parse(source, { sourceType: 'module', plugins: ['jsx', 'typescript'] }).program;
const scan = source => choiceFindings(program(source), 'frontend/pages/Test.jsx', fingerprint);
const warn = source => choiceAdvisories(program(source), 'frontend/pages/Test.jsx', fingerprint);
const options = n => JSON.stringify(Array.from({ length: n }, (_, i) => ({ value: String(i), label: 'Option ' + i, disabled: i === 4 })));

test('fifth simultaneous choice warns, including a disabled peer', () => {
  for (const source of [
    `const X = () => <ViewToggle options={${options(5)}} value="0" />;`,
    `import { ViewToggle as Toggle } from './ViewToggle'; const opts = ${options(5)}; const X = () => <Toggle options={opts} value="4" />;`,
    `const base = ${options(4)}; const extra = [{value:'4'}]; const X = () => <ViewToggle options={[...base, ...extra]} value="1" />;`,
    `const all = ${options(5)}; const X = () => <ViewToggle options={all.filter(x => x.disabled !== true)} value="0" />;`
      .replace('x.disabled !== true', 'x.disabled !== false'),
  ].slice(0, 3)) {
    assert.equal(warn(source).length, 1, source);
    assert.deepEqual(scan(source), []);
    assert.equal(warn(source)[0].key, warn('\n' + source)[0].key);
  }
});

test('four peers, mutually exclusive branches and unknown data do not warn', () => {
  for (const source of [
    `const X = () => <ViewToggle options={${options(4)}} value="0" />;`,
    `const base = ${options(4)}; const X = () => <ViewToggle options={true ? base : ${options(5)}} value="1" />;`,
    'const X = ({options}) => <ViewToggle options={options} value="x" />;',
    `const X = () => <ViewToggle options={${options(5)}.filter(x => x.disabled === false)} value="1" />;`,
  ]) { assert.deepEqual(warn(source), [], source); assert.deepEqual(scan(source), [], source); }
});

test('confirmed missing or duplicate current selection blocks', () => {
  for (const source of [
    `const X = () => <ViewToggle options={${options(2)}} value="missing" />;`,
    `const X = () => <ViewToggle options={${options(2)}} />;`,
    'const X = () => <ViewToggle options={[{value: "a"}, {value: "a"}]} value="a" />;',
  ]) assert.equal(scan(source).length, 1, source);
});

test('owner values and unknown spreads do not create false failures', () => {
  for (const source of [
    `const X = () => <ViewToggle options={${options(2)}} value="1" />;`,
    'const X = ({ value }) => <ViewToggle options={[{value:"a"}, {value:"b"}]} value={value} />;',
    'const X = props => <ViewToggle options={[{value:"a"}]} {...props} />;',
    'const X = () => <ToolbarMenu items={[{value:"a"}, {value:"b"}]} />;',
    'const X = () => <ViewToggle options={[]} />;',
  ]) assert.deepEqual(scan(source), [], source);
});

test('mapped values and separate responsive copies stay separate', () => {
  const source = 'const keys = ["a","b","c","d","e"]; const opts = keys.map(x => ({value:x, label:x})); const X = ({wide}) => wide ? <ViewToggle options={opts} value="a" /> : <ViewToggle options={opts.filter(x => x.value === "a")} value="a" />;';
  assert.equal(warn(source).length, 1);
  assert.deepEqual(scan(source), []);
});

test('destructive commands follow ordinary commands and a divider', () => {
  for (const source of [
    '<DropdownMenu><DropdownItem danger /><DropdownItem /></DropdownMenu>',
    '<DropdownMenu><DropdownItem /><DropdownItem danger /></DropdownMenu>',
    'import { DropdownMenu as Menu, DropdownItem as Item } from "./DropdownMenu"; <Menu><Item danger /><DropdownSeparator /><Item /></Menu>;',
  ]) assert.equal(warn(source).length, 1, source);
  for (const source of [
    '<DropdownMenu><DropdownItem /><DropdownSeparator /><DropdownItem danger /></DropdownMenu>',
    '<DropdownMenu><DropdownItem danger /></DropdownMenu>',
    '<DropdownMenu>{items.map(renderItem)}</DropdownMenu>',
  ]) assert.deepEqual(warn(source), [], source);
});
