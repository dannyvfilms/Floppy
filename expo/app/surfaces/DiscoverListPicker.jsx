import React from 'react';
import { SheetBodyScrollView } from '../components/SheetHost';
import { ListDestinationRows } from '../../../frontend/ui/ListsFormView';
import { AdaptivePresentationSheet } from '../components/AdaptivePresentationSheet';
import { palette, spacing } from '../theme';

// The web card opens its membership editor in ModalHost. Expo offers a single
// destination per add, with system dismissal and the same sheet host as Details.
export function DiscoverListPicker({ picker, onChoose, onClose, onRetry }) {
  return <AdaptivePresentationSheet isPresented={Boolean(picker)} onDismiss={onClose} onClose={onClose}
    title="Add to custom lists" subtitle={picker?.title} titleColor={palette.text}
    subtitleColor={palette.textMuted} containerColor={palette.sidebar}>
    {picker ? <SheetBodyScrollView contentContainerStyle={{ paddingHorizontal: 16, paddingBottom: spacing.lg }}>
      <ListDestinationRows lists={picker.lists} loading={picker.loading} error={picker.error}
        savingId={picker.savingId} onChoose={onChoose} onRetry={onRetry} palette={palette} />
    </SheetBodyScrollView> : null}
  </AdaptivePresentationSheet>;
}
