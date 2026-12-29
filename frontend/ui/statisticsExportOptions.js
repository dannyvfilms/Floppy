import { uiLabels } from './uiText.js';
// Statistics export (#2316): the menu entries and the labels they share.
// The menu offers two reports. Choosing one opens a preview of the whole
// document, and the preview offers what the device can do with it. The platform
// files (statisticsExport.web.js, statisticsExport.native.js) choose those
// actions and deliver the file.

export const exportLabels = uiLabels({
  export: 'Share or export statistics',
  shareText: 'Share as Text',
  shareCsv: 'Share as CSV',
  previewText: 'Statistics as text',
  previewCsv: 'Statistics as CSV',
  copy: 'Copy',
  share: 'Share',
  download: 'Download',
  closePreview: 'Close',
  exporting: 'Preparing export…',
  copied: 'Copied to clipboard',
  downloaded: 'Download started',
  shared: 'Shared',
  exportFailed: 'The export could not be prepared. Try again.',
});

const entries = {
  shareText: { value: 'text', format: 'text', previewLabel: 'previewText' },
  shareCsv: { value: 'csv', format: 'csv', previewLabel: 'previewCsv' },
};

const actions = {
  copy: { value: 'copy', action: 'copy', systemImage: 'doc.on.doc' },
  share: { value: 'share', action: 'share', systemImage: 'square.and.arrow.up' },
  download: { value: 'download', action: 'download', systemImage: 'arrow.down.circle' },
};

/** Menu rows for the named entries, labelled from `labels` over the defaults. */
export function exportOptionsFor(names, labels = {}) {
  const copy = { ...exportLabels, ...labels };
  return names.map(name => ({ ...entries[name], label: copy[name], title: copy[entries[name].previewLabel] }));
}

/** Buttons under the preview for the named actions. */
export function exportActionsFor(names, labels = {}) {
  const copy = { ...exportLabels, ...labels };
  return names.map(name => ({ ...actions[name], label: copy[name] }));
}

/** The line shown once an export finished, from the result a platform returns. */
export function exportDoneLabel(result, labels = {}) {
  const copy = { ...exportLabels, ...labels };
  if (result === 'copied') return copy.copied;
  if (result === 'downloaded') return copy.downloaded;
  if (result === 'shared') return copy.shared;
  return '';
}
