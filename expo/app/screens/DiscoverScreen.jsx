import React from 'react';
import { StyleSheet, View } from 'react-native';
import { Screen } from '../components/Screen';
import { DiscoverToast } from '../../../frontend/discover/DiscoverScreen';
import { DiscoverView } from '../../../frontend/pages/DiscoverView';
import { useDiscoverSurface } from '../surfaces/DiscoverSlot';
import { spacing } from '../theme';

// Native adapter for the shared Discover composition. It supplies the server
// candidates and navigation intents; DiscoverView owns the heading, chips,
// shelves/hidden order and states.
export default function DiscoverScreen({ navigate }) {
  const {
    toast, refreshStatus, onUndo, onDismissToast, onDismissRefreshStatus, ...surface
  } = useDiscoverSurface({ navigate });
  // The toast floats over the page, so Undo is in reach wherever the page is
  // scrolled. It sits at the bottom here, the native place for one; the web
  // keeps its toasts under the header.
  const floating = <View pointerEvents="box-none" style={styles.toast}>
    <DiscoverToast toast={toast} refreshStatus={refreshStatus} labels={surface.labels} palette={surface.palette}
      onUndo={onUndo} onDismissToast={onDismissToast} onDismissRefreshStatus={onDismissRefreshStatus} />
  </View>;
  return <Screen chrome={false} contentStyle={styles.page} floating={floating}>
    <DiscoverView {...surface} />
  </Screen>;
}

const styles = StyleSheet.create({
  // The web page body starts 24px below the header.
  page: { paddingTop: 24 },
  toast: { position: 'absolute', left: spacing.lg, right: spacing.lg, bottom: spacing.lg },
});
