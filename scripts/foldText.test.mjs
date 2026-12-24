import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';
import { foldText, matchesText } from '../frontend/ui/foldText.mjs';

test('every spelling from the report finds the title', () => {
  for (const query of ['Última', 'última', 'Ultima', 'ultima', ' ULTIMA ']) {
    assert.ok(matchesText('Última oportunidad', query), query);
  }
  assert.ok(matchesText('Ultima', 'última'));
  assert.ok(!matchesText('Última oportunidad', 'primera'));
});

test('an empty query matches everything and missing text matches nothing', () => {
  assert.ok(matchesText('Rocky', '  '));
  assert.ok(!matchesText(null, 'rocky'));
});

test('marks that spell a different letter are kept', () => {
  assert.notEqual(foldText('が'), foldText('か'));
});

test('the page script follows the same rule', () => {
  const window = {};
  runInNewContext(readFileSync(new URL('../src/static/js/fold-text.js', import.meta.url), 'utf8'), { window });
  for (const text of ['Última', 'Amélie', 'Ёлки', 'が', 'Rocky II', null]) {
    assert.equal(window.floppyFoldText(text), foldText(text));
  }
});
