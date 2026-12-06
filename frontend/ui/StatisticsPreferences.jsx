import React, { useEffect, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { Button } from './Button';
import { Icon } from './Icon';
import { CollectionGroup, CollectionSelectRow } from './CollectionCopies';
import { RatingSheet } from './RatingSheet';
import { actionIcons } from './actionIcons';

// The statistics page's preferences modal and its building/refreshing notice,
// as props-only presentation. The owner loads and saves through
// /api/v1/statistics/preferences/; `values` and `choices` use that payload.
const FIELDS = [
  { key: 'activity_history_view', label: 'Activity History View', icon: 'pulse',
    options: { heatmap: 'Activity Heatmap', stacked: 'Stacked Bar Chart' },
    short: { heatmap: 'Heatmap', stacked: 'Stacked bars' } },
  { key: 'duration_format', label: 'Duration Format', icon: 'historyClock',
    options: { hours_minutes: 'Hours and minutes (500h 30min)', long_units: 'Days and hours (20d 20h 30min)' },
    short: { hours_minutes: 'Hours, minutes', long_units: 'Days, hours' } },
  { key: 'week_start_day', label: 'Week Start Day', icon: 'calendar',
    options: { monday: 'Monday', sunday: 'Sunday' } },
  { key: 'rating_scale', label: 'Rating Scale', icon: 'star',
    options: { 10: '1-10 stars', 5: '1-5 stars', 0: 'Disabled' } },
];

const ANIME_FIELD = { key: 'stats_split_tv_anime', label: 'Anime Statistics', icon: 'monitor',
  options: { false: 'Display in TV Shows', true: 'Display as Anime' }, short: { false: 'TV Shows', true: 'Anime' } };

const identity = message => message;

export function StatisticsPreferencesButton({ palette, label = 'Statistics preferences', onPress, glass = false }) {
  return <Pressable accessibilityRole="button" accessibilityLabel={label} onPress={onPress}
    testID="stats-preferences-trigger" style={({ hovered, pressed }) => [styles.fab, {
      backgroundColor: glass ? 'transparent' : hovered || pressed ? palette.accent : palette.accentStrong,
    }]}>
    <Icon spec={actionIcons.verticalSliders} size={20} color={glass ? palette.text : palette.accentText} />
  </Pressable>;
}

export function StatisticsPreferencesModal({ open, values, choices = {}, splitAvailable = false, saving = false,
  error = '', palette, onSave, onClose, renderSheet, renderPicker, translate = identity, variant = 'native' }) {
  const [draft, setDraft] = useState(values || {});
  useEffect(() => {
    if (open) setDraft(values || {});
  }, [open, values]);
  const title = translate('Statistics Preferences');
  const close = () => { if (!saving) onClose?.(); };

  function fieldRow(field) {
    const allowed = choices[field.key] || Object.keys(field.options);
    const value = String(draft[field.key] ?? '');
    const options = allowed.map(option => ({
      value: String(option), label: translate(field.options[option] || String(option)),
      displayLabel: field.short?.[option] ? translate(field.short[option]) : undefined,
    }));
    return <CollectionSelectRow key={field.key} label={translate(field.label)} name={field.key}
      icon={actionIcons[field.icon]} palette={palette} options={options} value={value} popover
      displayValue={options.find(option => option.value === value)?.displayLabel} renderPicker={renderPicker}
      onChange={event => setDraft(current => ({ ...current,
        [field.key]: field === ANIME_FIELD ? event.target.value === 'true' : event.target.value,
      }))} />;
  }

  const body = <View style={styles.fields}>
    <CollectionGroup palette={palette} variant={variant}>{FIELDS.map(fieldRow)}</CollectionGroup>
    {splitAvailable ? <View style={styles.helpGroup}>
      <CollectionGroup palette={palette} variant={variant}>{fieldRow(ANIME_FIELD)}</CollectionGroup>
      <Text style={[styles.help, { color: palette.textMuted }]}>
        {translate('Choose how TV shows tagged as Anime via TVDB appear.')}
      </Text>
    </View> : null}
    {error ? <Text accessibilityRole="alert" style={[styles.error, { color: palette.danger }]}>{error}</Text> : null}
  </View>;
  const footer = <View testID="stats-preferences-footer" style={[styles.footer, { borderColor: palette.border }]}>
    <View style={styles.footerButton}>
      <Button label={translate('Cancel')} tone="surface" width="full" size="lg" onPress={close} disabled={saving} palette={palette} />
    </View>
    <View style={styles.footerButton}>
      <Button label={saving ? translate('Saving…') : translate('Save')} width="full" size="lg"
        disabled={saving || FIELDS.some(field => draft[field.key] == null)} palette={palette}
        onPress={() => onSave?.({
          ...Object.fromEntries(FIELDS.map(field => [field.key, String(draft[field.key])])),
          ...(splitAvailable ? { stats_split_tv_anime: Boolean(draft.stats_split_tv_anime) } : {}),
        })} />
    </View>
  </View>;
  return renderSheet ? renderSheet({ open, title, onClose: close, children: body, footer })
    : <RatingSheet open={open} title={title} onClose={close} palette={palette} footer={footer} fitContent
      closeLabel={translate('Close')}>{body}</RatingSheet>;
}

// The web's toast: "Building" on the first build, "Refreshing" afterwards.
export function StatisticsBanner({ building = false, refreshing = false, palette, onDismiss }) {
  if (!building && !refreshing) return null;
  return <View accessibilityLiveRegion="polite"
    style={[styles.banner, { backgroundColor: palette.surface, borderColor: palette.border }]}>
    <Icon spec={actionIcons.info} size={16} color={palette.accent} />
    <Text style={[styles.bannerText, { color: palette.text }]}>
      {building ? 'Building your statistics for the first time...' : 'Refreshing statistics in background...'}
    </Text>
    <Pressable accessibilityRole="button" accessibilityLabel="Dismiss" onPress={onDismiss}>
      <Icon spec={actionIcons.x} size={16} color={palette.textMuted} />
    </Pressable>
  </View>;
}

const styles = StyleSheet.create({
  fab: { width: 48, height: 48, borderRadius: 24, alignItems: 'center', justifyContent: 'center' },
  fields: { gap: 16 },
  helpGroup: { gap: 6 },
  help: { fontSize: 13, lineHeight: 18, paddingHorizontal: 12 },
  footer: { flexDirection: 'row', gap: 12, padding: 16, borderTopWidth: StyleSheet.hairlineWidth },
  footerButton: { flex: 1 },
  error: { fontSize: 13 },
  banner: { flexDirection: 'row', alignItems: 'center', gap: 8, borderWidth: 1, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 8 },
  bannerText: { flex: 1, fontSize: 14, fontWeight: '500' },
});
