import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test, { after } from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';

const root = resolve(import.meta.dirname, '..');
const dir = await mkdtemp(join(tmpdir(), 'modal-portal-order-'));
after(() => rm(dir, { recursive: true, force: true }));
const outfile = join(dir, 'modal.cjs');
await build({
  stdin: { resolveDir: root, contents: `
    export { default as React } from 'react';
    export { renderToStaticMarkup } from 'react-dom/server';
    export { Modal } from './frontend/ui/Modal.web.jsx';
    export { portalLog } from './scripts/test-support/modalPortalStub.mjs';
  ` },
  outfile, bundle: true, platform: 'node', format: 'cjs', logLevel: 'error',
  resolveExtensions: ['.web.jsx', '.jsx', '.js', '.mjs'],
  alias: { react: join(root, 'node_modules/react'), 'react-native': join(root, 'scripts/test-support/modalPortalStub.mjs') },
  define: { 'process.env.NODE_ENV': '"development"' },
});
const { React, renderToStaticMarkup, Modal, portalLog } = (await import(pathToFileURL(outfile))).default;

// #2477: react-native-web appends a body portal when a Modal first renders, hidden or not, so a select
// opened from inside the Track dialog stacked behind it when its island mounted first.
test('a web Modal creates its portal on first open, not on mount', () => {
  portalLog.length = 0;
  const closed = React.createElement(Modal, { visible: false, label: 'select' }, 'x');
  assert.equal(renderToStaticMarkup(closed), '');
  assert.deepEqual(portalLog, [], 'a closed Modal adds no portal');
  renderToStaticMarkup(React.createElement(Modal, { visible: true, label: 'dialog' }, 'x'));
  renderToStaticMarkup(React.createElement(Modal, { visible: true, label: 'select' }, 'x'));
  assert.deepEqual(portalLog, ['dialog', 'select'], 'portals follow the order modals open');
});
