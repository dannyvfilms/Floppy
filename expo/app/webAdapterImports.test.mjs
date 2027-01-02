import assert from 'node:assert/strict';
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

// On web, a bare `frontend/ui/Name` import resolves to Name.web.jsx. Some of those files are
// server-page adapters that take `{ host, props }`, not the shared component's props, so the
// app crashes only on web (submitting a search did). The app must name the shared file.
const app = dirname(fileURLToPath(import.meta.url));

function sources(dir) {
  return readdirSync(dir).flatMap(name => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.jsx?$/.test(name) ? [path] : [];
  });
}

test('the app never imports a server-page web adapter by a bare name', () => {
  const found = [];
  for (const file of sources(app)) {
    const text = readFileSync(file, 'utf8');
    for (const [, names, spec] of text.matchAll(/import\s*\{([^}]*)\}\s*from\s*'(\.[^']*frontend\/ui\/[^'.]+)'/g)) {
      const adapter = `${resolve(dirname(file), spec)}.web.jsx`;
      if (!existsSync(adapter)) continue;
      const web = readFileSync(adapter, 'utf8');
      for (const name of names.split(',').map(part => part.trim().split(/\s+as\s+/)[0]).filter(Boolean)) {
        if (new RegExp(`export function ${name}\\(\\{[^})]*\\bprops\\b`).test(web)) {
          found.push(`${relative(app, file)}: ${name}`);
        }
      }
    }
  }
  assert.deepEqual(found, []);
});
