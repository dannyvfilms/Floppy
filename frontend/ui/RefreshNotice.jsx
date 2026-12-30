import { uiLabels } from './uiText';
import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { Button } from './Button';
import { Icon } from './Icon';
import { actionIcons } from './actionIcons';
import { themePalette } from './themePalette';

const DEFAULT_PALETTE = themePalette([
  'surface', 'surfaceStrong', 'border', 'text', 'textMuted', 'warning', 'danger', 'success',
], {
  radius: 8,
  radiusSmall: 6,
});

const DEFAULT_LABELS = uiLabels({
  loading: 'Refreshing in the background...',
  stale: 'Showing saved data while it refreshes.',
  error: 'Refresh failed. Showing saved data.',
  complete: 'Refresh complete.',
  dismiss: 'Dismiss refresh notice',
  retry: 'Try again',
  offline: 'Waiting for a connection.',
  retrying: 'Retrying shortly.',
});

const TONES = {
  loading: 'warning',
  stale: 'warning',
  error: 'danger',
  complete: 'success',
};

/** Shared cache/refresh notice for loading, stale, error and completed
 * refreshes. The browser pollers and lifecycle stay in the existing adapters;
 * this component renders the state they report on web and native.
 */
export function RefreshNotice({
  state = 'loading',
  message,
  labels = {},
  palette = {},
  background,
  border,
  color,
  onDismiss,
  onRetry,
  attempt,
  retryAfter = 0,
  offline = false,
  children,
}) {
  if (!state || state === 'idle') return null;
  const colors = { ...DEFAULT_PALETTE, ...palette };
  const copy = { ...DEFAULT_LABELS, ...labels };
  const tone = TONES[state] || 'warning';
  const textColor = color || colors[tone] || colors.text;
  const toneBackground = background
    || (state === 'loading' || state === 'stale' ? colors.surfaceStrong : colors.surface);
  const toneBorder = border || colors[tone] || colors.border;
  const note = offline
    ? copy.offline
    : retryAfter > 0
      ? `${copy.retrying} ${retryAfter}s`
      : attempt > 0 ? `${copy.retrying} (${attempt})` : null;

  return <View accessibilityLiveRegion="polite"
    accessibilityRole={state === 'error' ? 'alert' : undefined}
    style={[styles.notice, { backgroundColor: toneBackground, borderColor: toneBorder }]}>
    <View style={styles.body}>
      <Text style={[styles.message, { color: textColor }]}>{message || copy[state] || copy.loading}</Text>
      {note ? <Text style={[styles.note, { color: colors.textMuted }]}>{note}</Text> : null}
    </View>
    {onRetry ? <Button label={copy.retry} size="sm" tone="surface" onPress={onRetry} /> : null}
    {onDismiss ? <Pressable accessibilityRole="button" accessibilityLabel={copy.dismiss}
      onPress={onDismiss} style={styles.dismiss}>
      <Icon spec={actionIcons.x} size={16} color={textColor} />
    </Pressable> : null}
    {children}
  </View>;
}

const styles = StyleSheet.create({
  notice: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    borderWidth: 1,
    borderRadius: 8,
    paddingHorizontal: 12,
    paddingVertical: 8,
  },
  body: { flex: 1, gap: 2 },
  message: { fontSize: 13, lineHeight: 18, fontWeight: '500' },
  note: { fontSize: 11, lineHeight: 15 },
  dismiss: { padding: 4 },
  dismissText: { fontSize: 13, fontWeight: '600' },
});
