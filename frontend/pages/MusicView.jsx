import { uiText } from '../ui/uiText';
import React from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';
import { Button } from '../ui/Button';
import { MusicAlbumGrid } from '../ui/MusicAlbumCard';
import { MusicRelationGrid } from '../ui/MusicRelationCard';
import { themePalette } from '../ui/themePalette';

const palette = themePalette(['surfaceStrong', 'border', 'text', 'textMuted']);
const spacing = { xs: 4, sm: 8, md: 12, xl: 24 };
const radius = { sm: 6 };

function MusicTabs({ tabs, active, onChange }) {
  return <View style={styles.tabs} accessibilityRole="tablist">
    {tabs.map(tab => {
      const selected = tab.key === active;
      return <Pressable key={tab.key}
        accessibilityRole="tab"
        accessibilityState={{ selected }}
        accessibilityLabel={tab.label}
        onPress={() => onChange(tab.key)}
        style={({ pressed }) => [styles.tab, selected && styles.tabActive, pressed && styles.tabPressed]}>
        <Text style={[styles.tabLabel, selected && styles.tabLabelActive]}>{tab.label}</Text>
      </Pressable>;
    })}
  </View>;
}

const musicLabels = {
  loading: uiText('Loading music…'),
  retry: uiText('Try again'),
  error: uiText('The music detail could not be loaded.'),
};

function StateNotice({ message, tone, palette: colors, actionLabel, onAction }) {
  return <View style={[styles.stateNotice, {
    borderColor: tone === 'error' ? 'rgba(248, 113, 113, 0.4)' : 'rgba(16, 185, 129, 0.4)',
    backgroundColor: tone === 'error' ? 'rgba(248, 113, 113, 0.1)' : 'rgba(16, 185, 129, 0.1)',
  }]}>
    <Text accessibilityLiveRegion="polite" style={[styles.stateNoticeText, {
      color: tone === 'error' ? (colors.danger || '#f87171') : (colors.success || '#10b981'),
    }]}>{message}</Text>
    {onAction ? <Button label={actionLabel} tone="surface" onPress={onAction} /> : null}
  </View>;
}

// The browser islands request one grid. MusicScreen supplies detail sections
// from ui/MusicParts as children and owns the editor adapters.
export function MusicView({
  part = 'full',
  tabs = [],
  active,
  onChange,
  albums = [],
  relations = [],
  onOpenAlbum,
  onOpenRelation,
  labels = {},
  palette: colors = {},
  loading = false,
  error = '',
  notice = '',
  onRetry,
  children,
}) {
  const copy = { ...musicLabels, ...(labels || {}) };
  if (part === 'albums') {
    return <MusicAlbumGrid albums={albums} labels={labels} palette={colors} onOpen={onOpenAlbum} />;
  }
  if (part === 'relations') {
    return <MusicRelationGrid relations={relations} labels={labels} palette={colors} onOpen={onOpenRelation} />;
  }
  return <View style={styles.page}>
    {error ? <StateNotice message={error || copy.error} tone="error" palette={colors}
      actionLabel={copy.retry} onAction={onRetry} /> : null}
    {notice ? <StateNotice message={notice} tone="success" palette={colors} /> : null}
    {tabs.length ? <MusicTabs tabs={tabs} active={active} onChange={onChange} /> : null}
    {loading ? <View accessibilityLiveRegion="polite" style={styles.stateLoading}>
      <ActivityIndicator color={colors.accent || '#6366f1'} />
      <Text style={[styles.stateLoadingText, { color: colors.textMuted || '#a1a1aa' }]}>{copy.loading}</Text>
    </View> : children}
  </View>;
}

const styles = StyleSheet.create({
  page: { gap: spacing.xl },
  stateNotice: { borderWidth: 1, borderRadius: radius.sm, paddingHorizontal: spacing.md, paddingVertical: spacing.sm, gap: spacing.sm, alignItems: 'flex-start' },
  stateNoticeText: { fontSize: 13, lineHeight: 18 },
  stateLoading: { alignItems: 'center', justifyContent: 'center', gap: spacing.sm, paddingVertical: spacing.xl },
  stateLoadingText: { fontSize: 13 },
  tabs: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing.xs, borderBottomWidth: 1, borderBottomColor: palette.border, paddingBottom: spacing.sm },
  tab: { paddingHorizontal: spacing.md, paddingVertical: spacing.sm, borderRadius: radius.sm },
  tabActive: { backgroundColor: palette.surfaceStrong },
  tabPressed: { opacity: 0.8 },
  tabLabel: { color: palette.textMuted, fontSize: 14, fontWeight: '600' },
  tabLabelActive: { color: palette.text },
});
