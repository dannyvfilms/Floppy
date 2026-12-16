import { uiLabels } from './uiText';
import React from 'react';
import { View } from 'react-native';
import { progressFallbackPalette } from './ProgressBar';
import { ProgressBreakdown } from './ProgressBreakdown';
import { Button } from './Button';
import { Dialog } from './controls/Dialog';

const defaultLabels = uiLabels({
  cancelRewatch: 'Cancel rewatch',
  cancelling: 'Cancelling…',
  close: 'Close',
});

/**
 * The detail progress dialog: card-title header, cancel-rewatch action, close
 * and the shared season/episode breakdown.
 *
 * Presentation only: the caller owns loading, cancellation and navigation.
 * The native sheet host owns the close control; the web fallback uses the
 * shared Dialog host instead of a second hand-built modal frame.
 */
export function ProgressDialog({
  visible = true,
  renderSheet,
  title,
  model,
  labels,
  palette,
  status = 'ready',
  cancelling = false,
  onClose,
  onCancelRewatch,
  onOpenSeason,
  onOpenEpisode,
}) {
  const colors = { ...progressFallbackPalette, ...palette };
  const text = { ...defaultLabels, ...labels };
  const canCancel = Boolean(model?.runKey && onCancelRewatch);
  const cancel = canCancel
    ? <Button label={text.cancelRewatch} pendingLabel={text.cancelling} tone="ghost-danger"
      busy={cancelling} disabled={cancelling} palette={colors}
      onPress={() => onCancelRewatch()} />
    : null;
  const breakdown = <ProgressBreakdown model={model}
    labels={labels}
    palette={colors}
    status={status}
    cancelling={cancelling}
    onOpenSeason={onOpenSeason}
    onOpenEpisode={onOpenEpisode} />;
  if (renderSheet) return renderSheet({ open: visible, title, onClose, children: <View style={{ gap: 12 }}>{cancel}{breakdown}</View> });
  return <Dialog open={visible} title={title} closeLabel={text.close} onClose={onClose}
    palette={colors} actions={canCancel ? [cancel] : undefined}>
    {breakdown}
  </Dialog>;
}
