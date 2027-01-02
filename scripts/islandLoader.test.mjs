import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import test from 'node:test';

// The loader names each island three times: its host selector, the file it imports and the
// function it mounts. A lost entry fails silently, because the page keeps its server fallback.
const file = new URL('../frontend/settings/index.js', import.meta.url);
const source = readFileSync(file, 'utf8');
const line = start => source.split('\n').find(text => text.trim().startsWith(start));

test('every island imports a file that exports its mount function', () => {
  const imports = new Map();
  for (const [, kinds, path] of line('renderers[kind] ??=').matchAll(/((?:kind === '\w+'(?: \|\| )?)+) \? import\('([^']+)'\)/g)) {
    for (const [, kind] of kinds.matchAll(/'(\w+)'/g)) imports.set(kind, path);
  }
  const mounts = [...line('roots.set(host,').matchAll(/((?:kind === '\w+'(?: \|\| )?)+) \? renderer\.(\w+)/g)]
    .flatMap(([, kinds, name]) => [...kinds.matchAll(/'(\w+)'/g)].map(([, kind]) => [kind, name]));
  assert.ok(mounts.length > 50 && imports.size > 50);
  for (const [kind, name] of mounts) {
    const module = new URL(imports.get(kind) || './mount.jsx', file);
    assert.ok(existsSync(module), `${kind}: ${module.pathname} is missing`);
    assert.match(readFileSync(module, 'utf8'), new RegExp(`export[^;]*\\b${name}\\b`), `${kind}: its file does not export ${name}`);
  }
});

test('every island selector maps to a kind', () => {
  const hosts = text => new Set([...text.matchAll(/\[(data-[a-z-]+)\]/g)].map(([, name]) => name));
  const mapped = hosts(line('const kind ='));
  const unmapped = [...hosts(line('const selector ='))].filter(name => !mapped.has(name));
  assert.ok(unmapped.length <= 1, `only the default island may have no kind: ${unmapped}`);
});

// The two share a file, so the export check above cannot tell them apart. Mounting the manager
// on a copy form showed "No custom fields" and hid every saved value.
test('custom-field value inputs mount the inputs, not the field manager', () => {
  assert.match(line('roots.set(host,'), /kind === 'collectionFieldValues' \? renderer\.mountCollectionFieldValues /);
});
