// iOS and Android delivery for the Statistics export: the clipboard and the
// system share sheet. A phone has no download folder to offer, so CSV goes
// through the share sheet as text, after the preview. The web build uses statisticsExport.web.js.
import { Platform, Share } from 'react-native';
import { copyText } from './clipboard.native';
import { exportActionsFor, exportOptionsFor } from './statisticsExportOptions';

export function exportOptions(labels) {
  return exportOptionsFor(['shareText', 'shareCsv'], labels);
}

/** What the preview offers: copy and the system share sheet. */
export function exportActions(labels) {
  return exportActionsFor(['copy', 'share'], labels);
}

/** Deliver a finished document: `{ filename, content_type, content }`. */
export async function deliverExport(action, doc) {
  if (action.action === 'copy') {
    await copyText(doc.content);
    return 'copied';
  }
  const result = await Share.share(
    Platform.OS === 'ios' ? { title: doc.filename, message: doc.content } : { message: doc.content },
  );
  return result?.action === Share.dismissedAction ? 'cancelled' : 'shared';
}
