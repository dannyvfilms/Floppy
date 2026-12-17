import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { test } from 'node:test';
import { design } from './ui_design.mjs';
import { parseRegistry, runPlan } from './ui_patterns.mjs';
import { designReview, parseContracts, reviewScope } from './ui_review.mjs';

const read = path => readFileSync(path, 'utf8');
const { patterns, web_adapters: webAdapters } = parseRegistry(read('docs/ui/architecture-registry.json'));
const loaded = design();
const { index, contracts } = loaded;
const cli = (...args) => spawnSync(process.execPath, ['scripts/ui_patterns.mjs', ...args], { encoding: 'utf8' });
const find = query => execFileSync(process.execPath, ['scripts/ui_patterns.mjs', ...query.split(' ')], { encoding: 'utf8' });
const layouts = ['detail', 'browse', 'dashboard', 'reading', 'settings', 'editor'];
const sections = ['S-HEAD', 'S-HEAD-SELECT', 'S-SHELF', 'S-IDENTITY', 'S-INSIGHT', 'S-METRIC-DETAIL', 'S-ROWS', 'S-FACTS', 'S-OPTIONAL'];

test('every contract has one definition and a card, and every cited identifier resolves', () => {
  const top = [...contracts.keys()].filter(id => !id.includes('.'));
  for (const id of top) {
    const { card } = contracts.get(id);
    assert.ok(card.Use || card.Goal, id + ' has no Use or Goal line');
    assert.ok(card.Must || card.Default || card.Choose, id + ' has no guidance');
  }
  assert.deepEqual(top.filter(id => id.startsWith('S-')), sections);
  assert.equal(top.filter(id => id.startsWith('A-')).length, 6);
  const cited = [...index.docs, 'docs/ui/design-index.json', 'docs/architecture/ui-modernization.md', 'AGENTS.md']
    .flatMap(path => read(path).match(/\b[FCLSA]-[A-Z]{2,}(?:-[A-Z]+)*(?:\.\d+)?\b/g) || []);
  assert.deepEqual([...new Set(cited)].filter(id => !contracts.has(id)), []);
  assert.throws(() => parseContracts('## C-ROW — A\n\n## C-ROW — B\n', 'doc.md'), /defined twice/);
});

test('the design documents link only to files that exist', () => {
  for (const doc of index.docs) {
    for (const [, link] of read(doc).matchAll(/\]\(([^)#]+)(?:#[^)]*)?\)/g)) {
      assert.ok(existsSync(join(dirname(doc), link)), `${doc}: ${link}`);
    }
  }
});

test('the index names real owners, every family and every layout', () => {
  assert.deepEqual(Object.keys(index.families).sort(), Object.keys(patterns).sort());
  assert.deepEqual(Object.keys(index.layouts), layouts);
  assert.deepEqual(Object.keys(index.sections), sections);
  const ids = [
    ...Object.values(index.families).flatMap(f => [...f.contracts, ...f.foundations]),
    ...Object.values(index.records).flatMap(r => [...r.contracts, ...r.foundations]),
    ...Object.values(index.layouts).flatMap(l => [l.archetype, ...l.contracts, ...l.sections]),
    ...Object.values(index.sections).flat(), ...index.composition,
    ...index.capabilities.flatMap(c => c.contracts),
  ];
  assert.deepEqual(ids.filter(id => !contracts.has(id)), []);
  for (const [id, record] of Object.entries(index.records)) {
    for (const [file, names] of Object.entries(record.owners)) {
      const source = read(file);
      for (const name of names) {
        assert.match(source, new RegExp(`export\\s+(?:default\\s+)?(?:async\\s+)?(?:function|const|class)\\s+${name}\\b`),
          `${id}: ${file} does not export ${name}`);
      }
    }
  }
  for (const [name, layout] of Object.entries(index.layouts)) {
    for (const family of layout.families) assert.ok(patterns[family], `${name}: ${family}`);
    for (const file of layout.files) assert.ok(existsSync(file), `${name}: ${file}`);
  }
  for (const c of index.capabilities) {
    assert.ok(['implemented', 'proposed'].includes(c.status), c.id);
    if (c.status === 'proposed') assert.ok(c.minimum, c.id);
    else assert.ok(read(c.evidence.file).includes(c.evidence.text), c.id + ' is marked implemented without evidence');
  }
});

test('every role in the F-TYPE table has per-platform values in textRoles', async () => {
  const doc = read('docs/architecture/ui-design-components.md');
  const table = doc.slice(doc.indexOf('### F-TYPE.2'), doc.indexOf('### F-TYPE.3'));
  const roles = [...table.matchAll(/^\| `(\w+)` \|/gm)].map(match => match[1]);
  assert.ok(roles.length >= 13, roles.join());
  const { textRoleTable, rolesFor } = await import('../frontend/ui/textRoles.js');
  for (const platform of ['web', 'ios', 'android']) {
    for (const role of roles) assert.ok(textRoleTable[role]?.[platform]?.fontSize, `${platform} ${role}`);
  }
  assert.equal(rolesFor('android').titleSizes.sheet.fontWeight, '400');
});

test('grouped rows take their look from the platform, not the caller', async () => {
  const { groupedVariantFor } = await import('../frontend/ui/groupedVariant.js');
  const resolve = platform => [undefined, 'web', 'inset'].map(groupedVariantFor(platform));
  assert.deepEqual(resolve('web'), ['web', 'web', 'inset']);
  assert.deepEqual(resolve('ios'), ['inset', 'inset', 'inset']);
  assert.deepEqual(resolve('android'), ['android', 'android', 'android']);
});

test('the presentation searches return owners and acceptance, not a pointer', () => {
  for (const [query, owner, contract] of [
    ['typography', 'Title', 'F-TYPE'], ['toolbar', 'FilterToolbar', 'C-TOOLBAR'],
    ['heading', 'PageSection', 'C-HEADING'], ['badge', 'Badge', 'C-LABEL'],
    ['statistics', 'StatisticsSummaryCards', 'C-STATS'], ['icons', 'IconButton', 'F-ICON'],
    ['chip', 'ToggleChip', 'C-SELECT'], ['artwork', 'CardScrim', 'C-ARTWORK'],
    ['content-row', 'HistoryRow', 'C-CONTENT-ROW'], ['surface', 'FrostedSurface', 'F-SURFACE'],
  ]) {
    const out = find(query);
    assert.ok(out.includes(owner), `${query}: owner ${owner}`);
    assert.ok(out.includes(contract), `${query}: ${contract}`);
    assert.match(out, /Must: /, query);
    assert.match(out, /F-PLAT/, query);
  }
  assert.match(find('badge'), /Not implemented yet \(icon-slots\)/);
});

test('grouped form and metadata editing guidance is discoverable', () => {
  for (const query of ['metadata', 'form', 'help', 'explanation', 'inline editor', 'grouped rows']) {
    const out = find(query);
    assert.match(out, /grouped-form —/, query);
    assert.match(out, /GroupedTextRow/, query);
    assert.match(out, /C-ROW/, query);
  }
  const plan = runPlan(['editor'], patterns).output;
  assert.match(plan, /RowGroup/);
  assert.match(plan, /GroupNote/);
  assert.match(runPlan(['tracking'], patterns).output, /Metadata tab/);
});

test('family results keep their interaction advice and add the visual contract', () => {
  const out = find('action');
  for (const value of [patterns.action.choose, patterns.action.check, 'Reference fingerprint', 'C-ACTION', 'Must: ', 'Choose: by prominence']) {
    assert.ok(out.includes(value), value);
  }
  assert.doesNotMatch(out, /\nsheet —/);
  assert.match(find('save'), /action —/);
  const missing = cli('no-such-control');
  assert.equal(missing.status, 1);
  assert.match(missing.stderr, /ui:plan -- novel/);
});

test('a contract identifier prints its own definition', () => {
  assert.match(find('c-row'), /## C-ROW — Grouped rows and fields/);
  const part = find('C-ROW.3');
  assert.match(part, /Switch colours/);
  assert.doesNotMatch(part, /C-ROW\.4/);
  assert.match(find('F-PLAT.7'), /Web is a platform of origin/);
  assert.match(find('S-SHELF'), /Media shelves/);
  assert.match(find('capabilities'), /3\. width-classes[\s\S]*4\. icon-slots[\s\S]*semantic-type-roles[\s\S]*platform-defaults/);
  const unknown = cli('C-NOPE');
  assert.equal(unknown.status, 1);
  assert.match(unknown.stderr, /C-ACTION/);
});

test('layouts and sections plan independently of the task', () => {
  for (const name of layouts) {
    const { output } = runPlan(['--layout', name], patterns);
    const id = index.layouts[name].archetype;
    for (const value of [id, 'Goal: ', 'Zones: ', 'Responsive: ', 'Composition principles', 'Component contracts',
      'Anti-patterns', 'Acceptance', 'Platform chrome', 'F-PLAT.4', 'brand layer']) {
      assert.ok(output.includes(value), `${name}: ${value}`);
    }
  }
  for (const id of sections) {
    const { output } = runPlan(['--compose', id.toLowerCase()], patterns);
    assert.ok(output.startsWith('## ' + id + ' —'), id);
    assert.ok(output.includes('F-PLAT.4'), id);
    assert.ok(!output.includes('Layout '), id);
  }
  const both = runPlan(['browse', '--layout', 'detail'], patterns).output;
  assert.match(both, /Does the user scan peers/);
  assert.match(both, /Layout detail · A-DETAIL/);
});

test('plain task plans keep working and bad arguments fail', () => {
  const preference = runPlan(['preference'], patterns).output;
  assert.match(preference, /GroupedSelectRow/);
  assert.match(preference, /--layout settings/);
  assert.match(preference, /F-PLAT\.4/);
  for (const name of layouts) assert.match(runPlan(['novel'], patterns).output, new RegExp('--layout ' + name));
  assert.match(runPlan([], patterns).output, /dashboard[\s\S]*S-INSIGHT/);
  for (const args of [['nope'], ['--layout', 'card'], ['--layout'], ['--compose', 'S-NOPE'],
    ['browse', '--compose', 'S-HEAD'], ['browse', 'detail'], ['--wrong']]) {
    assert.ok(runPlan(args, patterns).error, args.join(' '));
  }
  assert.equal(cli('--plan', 'nope').status, 1);
  assert.equal(cli('--plan').status, 0);
});

test('review guidance follows the changed files and never changes acceptance', () => {
  const lines = files => designReview(loaded, patterns, webAdapters, files).join('\n');
  assert.equal(lines(['src/app/models.py', 'scripts/ui_patterns.mjs', 'frontend/ui/Badge.test.mjs']), '');
  const badge = lines(['frontend/ui/Badge.jsx']);
  assert.match(badge, /C-LABEL[\s\S]*Accept: [\s\S]*Look for: /);
  assert.doesNotMatch(badge, /A-DASH|C-ROW/);
  assert.match(badge, /Design contracts: C-LABEL/);
  assert.match(lines(['frontend/ui/Modal.ios.jsx']), /Android counterpart/);
  assert.match(lines(['frontend/ui/BulkActionBar.web.jsx']), /F-PLAT\.7/);
  assert.match(lines(['frontend/ui/BulkActionBar.native.jsx']), /iOS and Android/);
  assert.match(lines(['frontend/ui/SomethingNew.jsx']), /No contract is mapped/);

  // The contracts are protected, and guidance adds no scope of its own.
  const registry = { patterns };
  for (const file of [...index.docs, 'docs/ui/design-index.json', 'scripts/ui_design.mjs']) {
    assert.deepEqual(reviewScope(registry, registry, [file], '', ''), ['policy'], file);
  }
  assert.deepEqual(reviewScope(registry, registry, ['frontend/ui/SomethingNew.jsx'], '', ''), []);
});

test('the proposed sheet navigation and metric contracts are found by the planning tools', () => {
  assert.match(find('S-METRIC-DETAIL'), /primary metric/);
  assert.match(find('C-SHEET-NAV'), /Back pops one level/);
  assert.match(find('sheet'), /C-SHEET-NAV/);
});
