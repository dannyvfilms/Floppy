// The Components view: what it counts as an override, and that every live example has an owner.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { parse } from '@babel/parser';
import { componentUse, library } from './ui_library.mjs';
import { loadDesign } from './ui_review.mjs';

const read = path => readFileSync(path, 'utf8');
const { patterns } = JSON.parse(read('docs/ui/architecture-registry.json'));
const design = loadDesign(read);

test('a look set by the screen is counted, a choice the component offers is not', () => {
  const sources = {
    'frontend/ui/Button.jsx': 'export function Button() {}',
    'frontend/ui/index.js': "export { Button as Action } from './Button';",
    'frontend/lists/A.jsx': "import { Action } from '../ui'; const v = <><Action tone=\"primary\" size=\"lg\"/><Action palette={p} tone=\"ghost\"/></>;",
    'frontend/lists/B.jsx': "import { Button } from '../ui/Button'; const v = <Button style={s} titleColor=\"red\"/>;",
    'frontend/lists/Own.jsx': "import { Button } from './Button'; const v = <Button palette={p}/>;",
    'frontend/lists/Broken.jsx': 'const = ;',
  };
  assert.deepEqual(componentUse(sources).map(({ name, path, look }) => [name, path, look]), [
    ['Button', 'frontend/lists/A.jsx', []], ['Button', 'frontend/lists/A.jsx', ['palette']],
    ['Button', 'frontend/lists/B.jsx', ['style', 'titleColor']],
  ]);
  const { entries } = library(sources, patterns, design);
  const button = entries.find(entry => entry.id === 'action').components.find(item => item.name === 'Button');
  assert.deepEqual([button.uses, button.overridden, button.files.length], [3, 2, 2]);
  assert.deepEqual(button.files.map(file => file.lines), [[1], [1]]);
});

test('appearance is styling on Badge and an ordinary choice elsewhere', () => {
  const sources = {
    'frontend/ui/Badge.jsx': 'export function Badge() {}', 'frontend/ui/Tabs.jsx': 'export function Tabs() {}',
    'frontend/lists/A.jsx': "import { Badge } from '../ui/Badge'; import { Tabs } from '../ui/Tabs'; const v = <><Badge appearance={{ color: 'red' }}/><Tabs appearance/></>;",
  };
  assert.deepEqual(componentUse(sources).map(({ name, look }) => [name, look]), [['Badge', ['appearance']], ['Tabs', []]]);
});

test('a restyled shared component that no contract names is reported as a gap', () => {
  const use = "import { Card } from '../ui/Card'; const v = <Card palette={p}/>;";
  const { unruled } = library({ 'frontend/ui/Card.jsx': 'export const Card = 1;', 'frontend/lists/A.jsx': use, 'frontend/lists/B.jsx': use }, patterns, design);
  assert.deepEqual(unruled.map(item => [item.name, item.overridden]), [['Card', 2]]);
});

test('every family shows a rule, and live examples match the catalog', () => {
  const { entries } = library({}, patterns, design);
  for (const entry of entries) assert.ok(entry.rules.length, entry.id + ' has no rule');
  const source = read('frontend/ui/InteractionGallery.jsx');
  const galleries = parse(source, { sourceType: 'module', plugins: ['jsx'] }).program.body
    .flatMap(node => node.declarations || []).find(node => node.id.name === 'galleries');
  const live = new Set(galleries.init.properties.map(item => item.key.name));
  for (const [id, pattern] of Object.entries(patterns)) if (pattern.gallery) assert.ok(live.has(pattern.gallery), id);
  for (const id of live) assert.ok(patterns[id]?.gallery === id || design.index.records[id], id + ' is not in the catalog');
});
