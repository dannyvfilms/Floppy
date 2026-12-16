import { uiLabels, uiMessage } from './uiText';
import { Modal } from './Modal';
import React, { useState } from 'react';
import {
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  useWindowDimensions,
  View,
} from 'react-native';
import { Title } from './Title';
import { StatisticsState } from './StatisticsSummary';
import { StatisticsHoursChart } from './StatisticsCharts';

const DEFAULT_PALETTE = {
  background: '#181b2e',
  surface: 'rgba(23, 27, 49, 0.72)',
  surfaceStrong: '#252b49',
  surfaceMuted: '#292f4c',
  border: '#343c5e',
  text: '#f8f9ff',
  textSecondary: '#d7dcf2',
  textMuted: '#aab3d1',
  accent: '#6366f1',
  accentStrong: '#4f46e5',
  accentContrast: '#ffffff',
  link: '#67e8f9',
  danger: '#ef4444',
  warning: '#f59e0b',
  success: '#10b981',
  radius: 18,
  radiusSmall: 6,
  // Role, era and menu colours: themes may override these palette keys.
  roleActors: '#60a5fa',
  roleActresses: '#c084fc',
  roleDirectors: '#fb923c',
  roleWriters: '#34d399',
  eraAccent: '#f59e0b',
  eraIcon: '#fbbf24',
  ratingStar: '#facc15',
  menuSurface: '#11162a',
  menuBorder: '#4b5563',
};

const DEFAULT_LABELS = uiLabels({
  comparisonTitle: 'Comparison',
  comparisonCopy: 'Your activity against another period.',
  compareTo: 'Compare to:',
  comparisonEmpty: 'No comparison data available for this range.',
  roleTitle: 'Role Leaders',
  roleCopy: 'Top contributors by role across your library.',
  roleEmpty: 'No cast or crew data available for this range.',
  studioTitle: 'Studio Footprint',
  studioCopy: 'Studios that appear most often.',
  studioTop: 'Top Studios',
  studioEmpty: 'No studio data available for this range.',
  tasteTitle: 'Taste Signals',
  tasteCopy: 'What your library says about your taste.',
  genresTitle: 'Top Genres',
  erasTitle: 'Era Spotlight',
  genresEmpty: 'No genre data available for this range.',
  erasEmpty: 'No release-year data available for this range.',
  overviewTitle: 'Activity Overview',
  overviewEmpty: 'No activity data available for this range.',
  noItems: 'No data available for this range.',
  noRatings: 'No ratings yet.',
  time: 'Time',
  plays: 'Plays',
  titles: 'Titles',
  selectSort: 'Sort',
});

function mergeLabels(labels) {
  return { ...DEFAULT_LABELS, ...(labels || {}) };
}

function mergePalette(palette) {
  const merged = { ...DEFAULT_PALETTE, ...(palette || {}) };
  // Neither host passes menu colors, so follow its page and border colors
  // rather than leaving the sort control dark on a light theme.
  merged.menuSurface = palette?.menuSurface || merged.background;
  merged.menuBorder = palette?.menuBorder || merged.border;
  return merged;
}

function text(value) {
  return value === null || value === undefined ? '' : String(value);
}

export function SortMenu({ options = [], selected, palette, onChange, label, bare = false }) {
  const [open, setOpen] = useState(false);
  if (!options.length) return null;
  const current = options.find(option => option.value === selected) || options[0];
  return <View style={styles.sortWrap}>
    <Pressable accessibilityRole="button"
      accessibilityLabel={`${label}: ${current.label}`}
      accessibilityState={{ expanded: open }}
      onPress={() => setOpen(true)}
      style={({ pressed }) => [styles.sortTrigger, bare ? styles.sortBare : {
        backgroundColor: palette.menuSurface,
        borderColor: palette.menuBorder,
        borderRadius: palette.radius,
      }, pressed && styles.pressed]}>
      <Text style={[styles.sortTriggerText, { color: bare ? palette.text : palette.textSecondary }, bare && styles.sortBareText]}>{current.label}</Text>
      <Text style={[styles.sortChevron, { color: palette.textMuted }]}>{'\u25BE'}</Text>
    </Pressable>
    <Modal visible={open} transparent animationType="fade" onRequestClose={() => setOpen(false)}>
      <View style={styles.modalOverlay}>
        <Pressable accessibilityRole="button" accessibilityLabel={label}
          onPress={() => setOpen(false)} style={styles.modalBackdrop} />
        <View style={[styles.menuPanel, {
          backgroundColor: palette.menuSurface, borderColor: palette.menuBorder, borderRadius: 8,
        }]}>
          {options.map(option => <Pressable key={option.value}
            accessibilityRole="button"
            accessibilityState={{ selected: option.value === selected }}
            onPress={() => {
              setOpen(false);
              if (option.value !== selected) onChange?.(option.value);
            }}
            style={({ pressed }) => [styles.menuItem, pressed && { backgroundColor: palette.surfaceStrong }]}>
            <Text style={[styles.menuItemText, {
              color: option.value === selected ? palette.text : palette.textSecondary,
            }]}>{option.label}</Text>
          </Pressable>)}
        </View>
      </View>
    </Modal>
  </View>;
}

function SectionHeader({ title, copy, palette, headerRight }) {
  return <View style={styles.sectionHeader}>
    <View style={styles.sectionHeaderCopy}>
      <Text accessibilityRole="header" style={[styles.sectionTitle, { color: palette.text }]}>{title}</Text>
      {copy ? <Text style={[styles.sectionCopy, { color: palette.textMuted }]}>{copy}</Text> : null}
    </View>
    {headerRight}
  </View>;
}

function SectionCard({ title, copy, palette, headerRight, children, padding }) {
  return <View style={[styles.card, {
    backgroundColor: palette.surface,
    borderRadius: palette.radius,
    padding,
  }]}>
    <View style={styles.cardHeaderSpacing}>
      <SectionHeader title={title} copy={copy} palette={palette} headerRight={headerRight} />
    </View>
    {children}
  </View>;
}

export function StatisticsComparison({
  model = {},
  labels,
  palette,
  onCompareMode,
}) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const { width } = useWindowDimensions();
  const rows = model.rows || [];
  const options = model.options || [];
  const summary = rows.map(row => (
    `${row.label}: ${row.currentLabel || row.current || ''}`
    + (row.comparisonLabel ? uiMessage(" versus %(value_1)s", row.comparisonLabel) : '')
    + (row.deltaLabel ? `, ${row.deltaLabel}` : '')
  )).join('. ');
  if (model.loading || model.error || model.empty) {
    return <StatisticsState kind={model.error ? 'error' : model.loading ? 'loading' : 'empty'}
      labels={model.stateLabels} palette={colors} onRetry={model.onRetry} />;
  }
  return <SectionCard title={model.title || copy.comparisonTitle}
    copy={model.copy || copy.comparisonCopy} palette={colors}
    padding={width >= 640 ? 24 : 16}
    headerRight={<View style={styles.compareControls}>
      {options.length ? <Text style={[styles.compareLabel, { color: colors.textMuted }]}>{copy.compareTo}</Text> : null}
      <SortMenu options={options} selected={model.selected} palette={colors}
        onChange={onCompareMode} label={copy.comparisonTitle} />
    </View>}>
    {!rows.length
      ? <Text style={[styles.emptyCopy, { color: colors.textMuted }]}>{model.emptyCopy || copy.comparisonEmpty}</Text>
      : <View accessible accessibilityLabel={summary} style={styles.comparisonRows}>
        {rows.map(row => <View key={row.key || row.label} style={[styles.comparisonRow, { borderBottomColor: colors.menuBorder }]}>
          <View style={styles.comparisonLabelWrap}>
            <View style={[styles.comparisonDot, { backgroundColor: row.color || colors.accent }]} />
            <Text numberOfLines={1} style={[styles.comparisonLabel, { color: colors.text }]}>{row.label}</Text>
          </View>
          <Text style={[styles.comparisonValue, { color: colors.text }]}>{row.currentLabel || row.current}</Text>
          <Text style={[styles.comparisonValue, { color: colors.textMuted }]}>{row.comparisonLabel || '--'}</Text>
          <Text style={[styles.comparisonDelta, {
            color: row.state === 'up' ? colors.success : row.state === 'down' ? colors.danger : colors.textMuted,
          }]}>{row.deltaLabel || '--'}</Text>
        </View>)}
      </View>}
  </SectionCard>;
}

// Role colours come from the palette so every theme keeps them readable.
const roleColor = (palette, bucket) => ({
  actors: palette.roleActors,
  actresses: palette.roleActresses,
  directors: palette.roleDirectors,
  writers: palette.roleWriters,
}[bucket]);
const ROLE_ICONS = {
  actors: '\u25C9',
  actresses: '\u25CE',
  directors: '\u25A3',
  writers: '\u270E',
};

export function StatisticsRoleLeaders({
  model = {},
  labels,
  palette,
  onSortChange,
  onSelectPerson,
}) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const { width } = useWindowDimensions();
  const columns = model.columns || [];
  const options = model.sortOptions || [
    { value: 'plays', label: copy.plays },
    { value: 'time', label: copy.time },
    { value: 'titles', label: copy.titles },
  ];
  const columnWidth = width >= 1024 ? '23%' : width >= 640 ? '48%' : '100%';
  return <SectionCard title={model.title || copy.roleTitle}
    copy={model.copy || copy.roleCopy} palette={colors}
    padding={width >= 640 ? 24 : 16}
    headerRight={<SortMenu options={options} selected={model.selected} palette={colors}
      onChange={onSortChange} label={copy.roleTitle} />}>
    {!columns.length
      ? <Text style={[styles.emptyCopy, { color: colors.textMuted }]}>{model.emptyCopy || copy.roleEmpty}</Text>
      : <View style={styles.leaderColumns}>
        {columns.map(column => <View key={column.bucket || column.label} style={[styles.leaderColumn, { width: columnWidth }]}>
          <View style={styles.leaderTitleRow}>
            <Text style={[styles.leaderIcon, { color: column.color || roleColor(colors, column.bucket) || colors.textSecondary }]}>
              {ROLE_ICONS[column.bucket] || '\u25C9'}
            </Text>
            <Text style={[styles.leaderTitle, { color: column.color || roleColor(colors, column.bucket) || colors.textSecondary }]}>
              {column.label}
            </Text>
          </View>
          <ScrollView style={styles.leaderScroll} showsVerticalScrollIndicator={false}>
            {(column.entries || []).map((entry, index) => <Pressable key={`${entry.source || ''}:${entry.personId || entry.name}`}
              accessibilityRole="button"
              accessibilityLabel={`${entry.name}, ${entry.displayMetric || ''}`.trim()}
              accessibilityState={{ selected: Boolean(entry.selected) }}
              onPress={() => onSelectPerson?.(entry)}
              style={({ pressed }) => [styles.leaderRow, pressed && styles.pressed]}>
              <Text style={[styles.leaderRank, { color: colors.textMuted }]}>{entry.rank || index + 1}</Text>
              <Text numberOfLines={1} style={[styles.leaderName, {
                color: entry.selected ? colors.link : colors.text,
              }]}>{entry.name}</Text>
              <Text style={[styles.leaderMetric, { color: colors.textMuted }]}>{entry.displayMetric}</Text>
            </Pressable>)}
          </ScrollView>
        </View>)}
      </View>}
  </SectionCard>;
}

export function StatisticsTalentSection({
  model = {},
  labels,
  palette,
  onRoleSortChange,
  onSelectPerson,
}) {
  return <StatisticsRoleLeaders model={model.roleLeaders} labels={labels} palette={mergePalette(palette)}
    onSortChange={onRoleSortChange} onSelectPerson={onSelectPerson} />;
}

// Video games are the one type with charts of their own; every other
// per-type figure lives in the rankings and insight sheets.
export function StatisticsMediaTypeOverview({
  model = {},
  labels,
  palette,
  bare = false,
}) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const { width } = useWindowDimensions();
  const charts = (model.charts || []).filter(chart => (chart.labels || []).length);
  if (!charts.length) return null;
  return <View style={[styles.overviewCard, !bare && {
    backgroundColor: colors.surface,
    borderRadius: colors.radius,
    padding: width >= 640 ? 24 : 16,
  }]}>
    <View style={styles.overviewHeader}>
      <Text style={[styles.overviewEyebrow, { color: colors.textMuted }]}>{model.typeLabel}</Text>
      <Title size="bar" color={colors.text} style={styles.overviewHeading}>{model.title || copy.overviewTitle}</Title>
      {model.rangeLabel ? <Text style={[styles.overviewRange, { color: colors.textMuted }]}>{model.rangeLabel}</Text> : null}
    </View>
    <View style={styles.overviewBody}>
      {charts.map(chart => <View key={chart.key || chart.title}
        style={[styles.overviewChartPanel, { backgroundColor: colors.surfaceStrong, borderRadius: colors.radius }]}>
        <Text style={[styles.overviewPanelTitle, { color: colors.textSecondary }]}>{chart.title}</Text>
        <StatisticsHoursChart chart={chart} labels={labels} palette={colors} flat />
      </View>)}
    </View>
  </View>;
}

export function StatisticsMediaTypeOverviews({ model = {}, labels, palette }) {
  const overviews = model.items || [];
  if (!overviews.length) return null;
  return <View style={styles.overviewList}>
    {overviews.map(overview => <StatisticsMediaTypeOverview key={overview.id || overview.typeLabel}
      model={overview} labels={labels} palette={palette} />)}
  </View>;
}

const styles = StyleSheet.create({
  card: { width: '100%' },
  cardHeaderSpacing: { marginBottom: 16 },
  sectionHeader: { flexDirection: 'row', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12 },
  sectionHeaderCopy: { flexShrink: 1, minWidth: 0, gap: 4 },
  sectionTitle: { fontSize: 20, lineHeight: 28, fontWeight: '600' },
  sectionCopy: { fontSize: 14, lineHeight: 20 },
  sortBare: { borderWidth: 0, backgroundColor: 'transparent', paddingHorizontal: 0 },
  sortBareText: { fontSize: 16, fontWeight: '700' },
  sortWrap: { flexShrink: 0 },
  sortTrigger: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
    minWidth: 128,
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderWidth: 1,
  },
  sortTriggerText: { fontSize: 14, lineHeight: 20 },
  sortChevron: { fontSize: 12, marginLeft: 4 },
  modalOverlay: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  modalBackdrop: { position: 'absolute', top: 0, right: 0, bottom: 0, left: 0, backgroundColor: 'rgba(0,0,0,0.35)' },
  menuPanel: { minWidth: 160, paddingVertical: 4, borderWidth: 1 },
  menuItem: { paddingHorizontal: 12, paddingVertical: 8 },
  menuItemText: { fontSize: 14, lineHeight: 20 },
  subHeader: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 12 },
  subHeaderIcon: { fontSize: 14, fontWeight: '700' },
  subHeaderLabel: { fontSize: 14, lineHeight: 20, fontWeight: '600' },
  rankedList: { gap: 12 },
  rankedRow: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  rank: { width: 16, fontSize: 14, lineHeight: 20 },
  rankedName: { flexShrink: 0, fontSize: 14, lineHeight: 20, fontWeight: '500' },
  metricTrack: { flexGrow: 1, flexShrink: 1, height: 10, borderRadius: 5, overflow: 'hidden', minWidth: 30 },
  metricFill: { height: 10, borderRadius: 5 },
  rankedValue: { flexShrink: 0, fontSize: 14, lineHeight: 20, textAlign: 'right' },
  rankedPercent: { width: 48, fontSize: 12, lineHeight: 16, textAlign: 'right' },
  emptyCopy: { fontSize: 14, lineHeight: 20, textAlign: 'center', paddingVertical: 32 },
  tasteGrid: { flexDirection: 'row', gap: 24 },
  tasteGridStacked: { flexDirection: 'column', gap: 16 },
  tasteColumn: { flex: 1, minWidth: 0 },
  tastePanel: { minWidth: 0 },
  tasteScroll: { maxHeight: 152 },
  tasteEmpty: { fontSize: 14, lineHeight: 20, paddingVertical: 16 },
  centerText: { textAlign: 'center' },
  compareControls: { flexDirection: 'row', alignItems: 'center', gap: 8, flexShrink: 1, flexWrap: 'wrap' },
  compareLabel: { fontSize: 12, fontWeight: '600', textTransform: 'uppercase', letterSpacing: 0.6 },
  comparisonRows: { width: '100%' },
  comparisonRow: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 9, borderBottomWidth: 1, flexWrap: 'wrap' },
  comparisonLabelWrap: { flexDirection: 'row', alignItems: 'center', gap: 8, minWidth: 120, flexGrow: 1 },
  comparisonDot: { width: 8, height: 8, borderRadius: 4 },
  comparisonLabel: { fontSize: 14, fontWeight: '600', flexShrink: 1 },
  comparisonValue: { width: 76, fontSize: 14, textAlign: 'right' },
  comparisonDelta: { width: 64, fontSize: 14, fontWeight: '600', textAlign: 'right' },
  leaderColumns: { flexDirection: 'row', flexWrap: 'wrap', gap: 12 },
  leaderColumn: { minWidth: 0 },
  leaderTitleRow: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 12 },
  leaderIcon: { fontSize: 13 },
  leaderTitle: { fontSize: 14, lineHeight: 20, fontWeight: '600' },
  leaderScroll: { maxHeight: 152 },
  leaderRow: { flexDirection: 'row', alignItems: 'center', gap: 4, paddingVertical: 2 },
  leaderRank: { width: 20, fontSize: 12, lineHeight: 15 },
  leaderName: { flexGrow: 1, flexShrink: 1, fontSize: 12, lineHeight: 15, fontWeight: '500' },
  leaderMetric: { flexShrink: 0, fontSize: 12, lineHeight: 15 },
  studioDelta: { flexDirection: 'row', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginBottom: 8 },
  studioDeltaText: { fontSize: 14, fontWeight: '700' },
  studioDeltaCopy: { fontSize: 12 },
  talentGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 12, width: '100%' },
  talentFull: { flexBasis: '100%', flexGrow: 1 },
  overviewList: { gap: 16, width: '100%' },
  overviewCard: { width: '100%' },
  overviewHeader: { gap: 4, marginBottom: 24 },
  overviewEyebrow: { fontSize: 14, lineHeight: 20, letterSpacing: 1.4, textTransform: 'uppercase' },
  overviewHeading: { lineHeight: 32 },
  overviewRange: { fontSize: 14, lineHeight: 20 },
  overviewBody: { gap: 16 },
  factGrid: { flexDirection: 'row', gap: 16 },
  factGridStacked: { flexDirection: 'column' },
  factCard: { flexGrow: 1, flexBasis: 180, padding: 12, gap: 2 },
  factLabel: { fontSize: 12, fontWeight: '600', textTransform: 'uppercase', letterSpacing: 0.6 },
  factValue: { fontSize: 20, fontWeight: '700' },
  factCopy: { fontSize: 12 },
  overviewChartPanel: { padding: 16 },
  overviewPanel: { padding: 16, flexGrow: 1 },
  overviewPanelTitle: {
    fontSize: 14,
    lineHeight: 20,
    fontWeight: '500',
    textTransform: 'uppercase',
    letterSpacing: 0.5,
    marginBottom: 16,
  },
  overviewPanelEmpty: { alignItems: 'center', justifyContent: 'center', paddingVertical: 32 },
  overviewPanelEmptyText: { fontSize: 14, lineHeight: 20 },
  overviewPanelScroll: { maxHeight: 240 },
  panelGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 16, alignItems: 'stretch' },
  panelGridStacked: { flexDirection: 'column' },
  panelCell: { flexGrow: 1, flexBasis: '45%', minWidth: 240 },
  panelCellStacked: { width: '100%', minWidth: 0, flexBasis: 'auto' },
  pressed: { opacity: 0.75 },
});
