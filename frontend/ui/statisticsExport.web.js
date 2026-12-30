import { uiText } from './uiText.js';
// Web delivery for the Statistics export: clipboard, share sheet where the
// browser has one, and a file download. Native delivery: statisticsExport.native.js.
import { copyText } from './clipboard.web';
import { exportActionsFor, exportOptionsFor } from './statisticsExportOptions';

export function exportOptions(labels) {
  return exportOptionsFor(['shareText', 'shareCsv'], labels);
}

/** What the preview offers: copy, the browser's share sheet where there is one, and a file. */
export function exportActions(labels) {
  const canShare = typeof navigator !== 'undefined' && typeof navigator.share === 'function';
  return exportActionsFor(['copy', ...(canShare ? ['share'] : []), 'download'], labels);
}

function download(doc) {
  const url = URL.createObjectURL(new Blob([doc.content], { type: `${doc.content_type}; charset=utf-8` }));
  const link = document.createElement('a');
  link.href = url;
  link.download = doc.filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Deliver a finished document: `{ filename, content_type, content }`. */
export async function deliverExport(action, doc) {
  if (action.action === 'copy') {
    if (!await copyText(doc.content)) throw new Error(uiText('The clipboard is not available.'));
    return 'copied';
  }
  if (action.action === 'share') {
    try {
      await navigator.share({ title: doc.filename, text: doc.content });
      return 'shared';
    } catch (error) {
      if (error?.name === 'AbortError') return 'cancelled';
      throw error;
    }
  }
  download(doc);
  return 'downloaded';
}
