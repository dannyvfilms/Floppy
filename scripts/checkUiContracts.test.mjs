import assert from 'node:assert/strict';
import test from 'node:test';
import { contractRules, missingLogos } from './check_ui_contracts.mjs';

test('a rule is checked only when it names a real script', () => {
  const doc = '## C-ROW — Rows\n- Must: a. Checked by `npm run check:a`.\n- Default: b.\n- Review: c.\n';
  assert.deepEqual(contractRules(doc, { 'check:a': 'x' }).map(rule => rule.checked), [true, false]);
  assert.throws(() => contractRules(doc, {}), /does not exist/);
});

test('one logo in a group means every row has one', () => {
  const group = body => missingLogos(`const a = <RowGroup>${body}</RowGroup>;`, 'a.jsx').length;
  assert.equal(group('<GroupedRow image={x} /><GroupedRow image={y} />'), 0);
  assert.equal(group('<GroupedRow /><GroupedRow />'), 0);
  assert.equal(group('<GroupedRow image={x} />{list.map(i => <GroupedSwitchRow key={i} />)}'), 1);
  assert.equal(group('{list.length ? list.map(i => <GroupedRow key={i} image={x} />) : <GroupedRow />}'), 0);
  assert.equal(group('<ExpandableRow image={x}><GroupedSwitchRow /></ExpandableRow>'), 1);
});
