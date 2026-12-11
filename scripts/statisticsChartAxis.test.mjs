import assert from 'node:assert/strict';
import test from 'node:test';
import { build } from 'esbuild';

const result = await build({
  entryPoints: ['frontend/ui/StatisticsCharts.jsx'],
  bundle: true, write: false, platform: 'node', format: 'esm', jsx: 'automatic',
  alias: { 'react-native': 'react-native-web' },
  logLevel: 'silent',
});
const { niceStep } = await import(`data:text/javascript;base64,${Buffer.from(result.outputFiles[0].contents).toString('base64')}`);

test('small chart scales retain their existing intervals', () => {
  for (const [max, expected] of [[1, 1], [5, 1], [6, 2], [10, 2], [11, 5], [40, 5], [41, 10]]) {
    assert.equal(niceStep(max), expected);
  }
});

test('large scales cover the data with a bounded number of ticks', () => {
  for (const max of [100, 999, 10000, 123456, 10000000]) {
    const step = niceStep(max);
    const intervals = Math.ceil(max / step);
    assert.ok(intervals <= 5, `${max} produces ${intervals + 1} ticks`);
    assert.ok(intervals * step >= max);
  }
});
