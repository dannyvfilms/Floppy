import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';
import { build } from 'esbuild';

test('mobile navigation leaves the Android status bar outside its modal window', async () => {
  const root = resolve(import.meta.dirname, '..');
  const dir = await mkdtemp(join(tmpdir(), 'mobile-nav-'));
  try {
    const outfile = join(dir, 'shell.cjs');
    await build({
      stdin: { resolveDir: root, contents: "export { MobileNav } from './frontend/ui/Shell';" },
      outfile, bundle: true, format: 'cjs', platform: 'node', jsx: 'automatic', logLevel: 'error',
      resolveExtensions: ['.native.jsx', '.native.js', '.jsx', '.js', '.mjs'],
      alias: { 'react-native': join(root, 'scripts/test-support/reactNativeStub.mjs') },
      define: { 'process.env.NODE_ENV': '"test"' },
    });
    const { MobileNav } = (await import(pathToFileURL(outfile))).default;
    const close = () => {};
    const modal = MobileNav({ open: true, onClose: close });
    assert.equal(modal.props.visible, true);
    assert.equal(modal.props.onRequestClose, close);
    const nativeHost = modal.type(modal.props);
    assert.equal(nativeHost.props.statusBarTranslucent, false);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});
