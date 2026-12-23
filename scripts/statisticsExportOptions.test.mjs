import assert from 'node:assert/strict';
import test from 'node:test';
import {
  exportActionsFor, exportDoneLabel, exportLabels, exportOptionsFor,
} from '../frontend/ui/statisticsExportOptions.js';

test('the menu offers Share as Text and Share as CSV, each with its preview title', () => {
  const options = exportOptionsFor(['shareText', 'shareCsv'], { shareCsv: 'Als CSV teilen' });
  assert.deepEqual(options.map(o => [o.value, o.format, o.label, o.title]), [
    ['text', 'text', 'Share as Text', exportLabels.previewText],
    ['csv', 'csv', 'Als CSV teilen', exportLabels.previewCsv],
  ]);
});

test('the preview actions carry their action and label', () => {
  const actions = exportActionsFor(['copy', 'download'], { download: 'Herunterladen' });
  assert.deepEqual(actions.map(a => [a.value, a.action, a.label]), [
    ['copy', 'copy', 'Copy'],
    ['download', 'download', 'Herunterladen'],
  ]);
});

test('a finished export says what happened, and a cancelled one says nothing', () => {
  assert.equal(exportDoneLabel('copied'), exportLabels.copied);
  assert.equal(exportDoneLabel('downloaded'), exportLabels.downloaded);
  assert.equal(exportDoneLabel('shared'), exportLabels.shared);
  assert.equal(exportDoneLabel('cancelled'), '');
});
