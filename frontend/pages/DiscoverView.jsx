import React from 'react';
import { StyleSheet, View } from 'react-native';
import { DiscoverHeader, DiscoverScreen } from '../discover/DiscoverScreen';
import { PageState } from './PageChrome';
import { RefreshNotice } from '../ui/RefreshNotice';

// One Discover composition for web and Expo: the page heading with its actions,
// the chips, then the shelves. The browser page mounts the same sections as
// islands inside its Alpine-owned refresh flow; the native screen renders this
// view whole. The result toast floats, so each adapter places it.

export const discoverLabels = {
  title: 'Discover',
  subtitle: '[UNDER CONSTRUCTION] Recommendations powered by global trends and your local activity.',
  retry: 'Try again',
  error: 'Discover could not be loaded',
};

export function DiscoverView({
  error = '',
  labels = {},
  palette = {},
  showMore,
  onToggleShowMore,
  onRefresh,
  refreshing = false,
  onRetry,
  children,
  ...discoverProps
}) {
  const copy = { ...discoverLabels, ...(labels || {}) };
  const empty = !discoverProps.rows?.length;
  // With rows on screen a failure is a notice above them; without any it is the page's state.
  const failed = error && empty ? <PageState state="error" palette={palette}
    labels={{ retry: copy.retry }} error={{ title: copy.error, body: error }} onRetry={onRetry} /> : null;
  return <View style={styles.root}>
    <DiscoverHeader title={copy.title} subtitle={copy.subtitle} labels={labels} palette={palette}
      hideActions={discoverProps.selectedMediaType === 'hidden'} showMore={showMore}
      onToggleShowMore={onToggleShowMore} onRefresh={onRefresh} refreshing={refreshing} />
    {error && !empty ? <RefreshNotice state="error" message={error} palette={palette}
      labels={{ retry: copy.retry }} onRetry={onRetry} /> : null}
    <DiscoverScreen {...discoverProps} labels={labels} palette={palette} state={failed} />
    {children || null}
  </View>;
}

const styles = StyleSheet.create({ root: { gap: 24, minWidth: 0 } });
