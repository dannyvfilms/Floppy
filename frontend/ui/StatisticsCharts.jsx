import { uiLabels, uiMessage, uiText } from './uiText';
import React, { useMemo, useState } from 'react';
import {
  Image,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  useWindowDimensions,
  View,
} from 'react-native';
import { StatisticsState } from './StatisticsSummary';

const DEFAULT_PALETTE = {
  background: '#181b2e',
  surface: 'rgba(23, 27, 49, 0.72)',
  surfaceStrong: '#252b49',
  surfaceMuted: '#292f4c',
  border: '#343c5e',
  text: '#f8f9ff',
  textSecondary: '#d1d5db',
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
  featuredMovies: '#60a5fa',
  featuredGames: '#a78bfa',
  featuredShows: '#34d399',
};

const DEFAULT_LABELS = uiLabels({
  hoursTitle: 'Hours by Media Type',
  hoursCopy: 'Where your hours go.',
  hoursTotal: 'total',
  hoursEmpty: 'No time data available for this range.',
  hoursChartEmpty: 'No data for this filter.',
  breakdownTitle: 'Status Breakdown',
  breakdownCopy: 'Breakdown by type across all status states.',
  breakdownEmpty: 'No status data available for this range.',
  breakdownTotal: 'Total',
  completionTitle: 'Completion by Media Type',
  completionCopy: 'Completed items by type.',
  completionEmpty: 'No completion data for this range.',
  featuredTitle: 'Featured Repeat Player',
  featuredCopy: 'The most recurring talent in your library.',
  featuredEmpty: 'No repeat cast or crew found for this range.',
  featuredTitles: 'titles',
  featuredMovies: 'Movies',
  featuredGames: 'Games',
  featuredShows: 'Shows',
  featuredOfTitles: 'of titles',
  featuredKnownFor: 'Known For:',
  featuredNoRoles: 'No primary roles available.',
  featuredViewProfile: 'View Profile',
  ratingLabel: 'Rating {rating}',
  itemsLabel: '{count} items',
  loadError: 'Statistics charts could not be loaded.',
  loadErrorCopy: 'Check the server connection and try again.',
  empty: 'Nothing tracked in this range',
  emptyCopy: 'Choose a wider range or add something to your library.',
  loading: 'Loading charts...',
  loadingCopy: 'Calculated on the server from your tracked history.',
  retry: 'Try again',
});

const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const AXIS_MUTED = '#6b7280';
// Closest two slanted labels can sit and still read apart.
const SLANTED_LABEL_SPACING = 18;

function mergeLabels(labels) {
  return { ...DEFAULT_LABELS, ...(labels || {}) };
}

function mergePalette(palette) {
  return { ...DEFAULT_PALETTE, ...(palette || {}) };
}

function numberValue(value) {
  return Number(value) || 0;
}

function formatNumber(value) {
  return Math.round(numberValue(value)).toLocaleString();
}

function withAlpha(hex, alpha) {
  const value = String(hex || '').replace('#', '');
  const expanded = value.length === 3
    ? value.split('').map(part => part + part).join('')
    : value;
  if (!/^[0-9a-fA-F]{6}$/.test(expanded)) return hex;
  const r = parseInt(expanded.slice(0, 2), 16);
  const g = parseInt(expanded.slice(2, 4), 16);
  const b = parseInt(expanded.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function formatChartHours(hours) {
  const minutes = Math.round(numberValue(hours) * 60);
  return uiMessage("%(value_1)sh %(value_2)smin", Math.floor(minutes / 60), minutes % 60);
}

export function niceStep(max) {
  if (max <= 5) return 1;
  if (max <= 10) return 2;
  if (max <= 40) return 5;
  const raw = max / 5;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const normalized = raw / magnitude;
  return (normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 5 ? 5 : 10) * magnitude;
}

function ChartCard({ title, copy, palette, children, headerRight, padding, flat }) {
  return <View style={[styles.card, !flat && {
    backgroundColor: palette.surface,
    borderRadius: palette.radius,
    padding,
  }]}>
    <View style={styles.cardHeader}>
      <View style={styles.cardHeaderCopy}>
        <Text style={[styles.cardTitle, { color: palette.text }]}>{title}</Text>
        {copy ? <Text style={[styles.cardCopy, { color: palette.textMuted }]}>{copy}</Text> : null}
      </View>
      {headerRight}
    </View>
    {children}
  </View>;
}

function EmptyCopy({ text, palette }) {
  return <View style={styles.emptyWrap}>
    <Text style={[styles.emptyCopy, { color: palette.textMuted }]}>{text}</Text>
  </View>;
}

function RingChart({
  segments, palette, accessibilityLabel, centerTitle, centerCaption, size = 150, thickness = 26, testID,
}) {
  const total = segments.reduce((sum, segment) => sum + numberValue(segment.value), 0);
  const tickCount = 180;
  const ticks = useMemo(() => {
    const colors = [];
    if (total <= 0) return colors;
    let cumulative = 0;
    let assigned = 0;
    segments.forEach((segment, index) => {
      cumulative += numberValue(segment.value);
      const isLast = index === segments.length - 1;
      const target = isLast ? tickCount : Math.round((cumulative / total) * tickCount);
      const count = Math.max(numberValue(segment.value) > 0 ? 1 : 0, target - assigned);
      for (let tick = 0; tick < count; tick += 1) colors.push(segment.color);
      assigned += count;
    });
    return colors.slice(0, tickCount);
  }, [segments, total]);
  const innerSize = Math.round(size * 0.66);
  const radius = size / 2 - thickness / 2;
  const tickWidth = Math.max(3, (Math.PI * (size - thickness)) / tickCount + 1.8);
  return <View accessible accessibilityRole="image"
    accessibilityLabel={accessibilityLabel} testID={testID}
    style={[styles.ring, { width: size, height: size }]}>
    {ticks.map((color, index) => {
      const angle = (360 / tickCount) * index;
      return <View key={index} style={[styles.ringTick, {
        width: tickWidth,
        height: thickness,
        backgroundColor: color,
        left: size / 2 - tickWidth / 2,
        top: size / 2 - thickness / 2,
        transform: [{ rotate: `${angle}deg` }, { translateY: -radius }],
      }]} />;
    })}
    <View style={[styles.ringCenter, {
      width: innerSize,
      height: innerSize,
      borderRadius: innerSize / 2,
      left: (size - innerSize) / 2,
      top: (size - innerSize) / 2,
    }]}>
      {centerTitle ? <Text style={[styles.ringCenterTitle, { color: palette.text }]}>{centerTitle}</Text> : null}
      {centerCaption ? <Text style={[styles.ringCenterCaption, { color: '#9ca3af' }]}>{centerCaption}</Text> : null}
    </View>
  </View>;
}

function LegendRow({
  color, label, percent, value, palette, labelWidth, rowGap, percentColor, valueMinWidth,
}) {
  return <View testID="statistics-legend-row" style={[styles.legendRow, { gap: rowGap || 14 }]}>
    <View style={[styles.legendLabelWrap, { width: labelWidth || 74 }]}>
      <View style={[styles.legendSwatch, { backgroundColor: color }]} />
      <Text numberOfLines={1} style={[styles.legendLabel, { color: palette.textSecondary }]}>{label}</Text>
    </View>
    <View style={[styles.legendTrack, { backgroundColor: palette.border }]}>
      <View style={[styles.legendFill, { width: `${percent}%`, backgroundColor: color }]} />
    </View>
    <Text style={[styles.legendPercent, { color: percentColor || palette.textSecondary }]}>{percent}%</Text>
    {value ? <Text style={[styles.legendValue, { color: AXIS_MUTED, minWidth: valueMinWidth || 80 }]}>{value}</Text> : null}
  </View>;
}

function usePadding() {
  const { width } = useWindowDimensions();
  return { padding: width >= 640 ? 24 : 16 };
}

function BarChart({
  labels, values, color, palette, accessibilityLabel, emptyText, height,
  valueFormatter, rotateLabels,
}) {
  const [rowWidth, setRowWidth] = useState(0);
  const total = values.reduce((sum, value) => sum + numberValue(value), 0);
  if (!labels.length || total <= 0) {
    return <EmptyCopy text={emptyText} palette={palette} />;
  }
  const max = Math.max(...values.map(numberValue));
  const step = niceStep(max);
  const top = Math.max(step, Math.ceil(max / step) * step);
  const tickCount = Math.round(top / step);
  const axisWidth = Math.max(32, String(top).length * 8 + 12);
  const ticks = [];
  for (let index = 0; index <= tickCount; index += 1) ticks.push(index * step);
  // Narrow cards slant labels that no longer fit flat, then skip some of them.
  const slot = rowWidth > 0 ? (rowWidth - axisWidth) / labels.length : 0;
  const longest = Math.max(...labels.map(label => String(label).length));
  const slanted = rotateLabels || (slot > 0 && slot < longest * 7 + 4);
  const labelHeight = slanted ? 44 : 24;
  const labelStep = Math.max(
    slanted && labels.length > 12 ? 2 : 1,
    slanted && slot > 0 ? Math.ceil(SLANTED_LABEL_SPACING / slot) : 1,
  );
  const chartHeight = height - labelHeight;
  const barWidth = Math.max(8, Math.min(20, Math.round(340 / labels.length)));
  return <View accessible accessibilityRole="image" accessibilityLabel={accessibilityLabel}
    onLayout={event => setRowWidth(event.nativeEvent.layout.width)}>
    <View style={[styles.barChart, { height: chartHeight }]}>
      <View testID="statistics-bar-axis" style={[styles.barAxis, { width: axisWidth }]}>
        {ticks.slice().reverse().map((tick, index) => <Text key={tick}
          testID="statistics-bar-tick" numberOfLines={1} style={[styles.barTick, {
            color: palette.textSecondary,
            top: `${(index / Math.max(1, ticks.length - 1)) * 100}%`,
          }]}>{tick}</Text>)}
      </View>
      <View style={styles.barPlot}>
        {ticks.slice().reverse().map((tick, index) => <View key={tick} style={[styles.barGridLine, {
          top: `${(index / Math.max(1, ticks.length - 1)) * 100}%`,
          backgroundColor: palette.border,
        }]} />)}
        <View style={styles.barRow}>
          {labels.map((label, index) => {
            const value = numberValue(values[index]);
            const fillHeight = value > 0 ? Math.max(2, (value / top) * chartHeight) : 0;
            return <View key={`${label}-${index}`} style={styles.barSlot}>
              {value > 0 ? <View style={styles.barTrack}>
                <View testID="statistics-bar" style={[styles.barFill, {
                  height: fillHeight,
                  maxWidth: barWidth,
                  backgroundColor: color || palette.accent,
                  borderColor: 'rgba(255,255,255,0.1)',
                }]} />
              </View> : null}
            </View>;
          })}
        </View>
      </View>
    </View>
    <View style={[styles.barLabels, { height: labelHeight }]}>
      <View style={{ width: axisWidth }} />
      {labels.map((label, index) => <View key={`${label}-label-${index}`} style={styles.barLabelSlot}>
        {index % labelStep === 0 ? <Text testID="statistics-bar-label" numberOfLines={slanted ? undefined : 1} style={[styles.barLabel, {
          color: palette.textSecondary,
          width: slanted ? 64 : undefined,
          // iOS crashes if a transform is removed on a live view (it processes
          // null), which unfolding does here, so clear it with an empty list.
          transform: slanted ? [{ rotate: '-45deg' }] : [],
        }]}>{label}</Text> : null}
      </View>)}
    </View>
  </View>;
}

export function StatisticsHoursChart({ chart = {}, labels, palette, title, flat = false }) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const sizing = usePadding();
  const chartLabels = (chart.labels || []).map(label => MONTH_NAMES[Number(label)] || label);
  const rawLabels = chart.labels || [];
  const data = (chart.data || []).map(numberValue);
  const total = data.reduce((sum, value) => sum + value, 0);
  const heading = title || chart.title || copy.hoursTitle;
  const summary = `${heading}. ${rawLabels.map((label, index) => `${label} ${formatChartHours(data[index] || 0)}`).join('. ')}.`;
  const rotate = (chart.labels || []).length > 7;
  return <ChartCard title={heading} copy={chart.copy} palette={colors} padding={sizing.padding} flat={flat}>
      <BarChart labels={chartLabels} values={data}
        color={chart.color || colors.accent}
        palette={colors} accessibilityLabel={summary}
        emptyText={copy.hoursChartEmpty}
        height={256} rotateLabels={rotate}
        valueFormatter={value => formatChartHours(value)} />
  </ChartCard>;
}

export function StatisticsFeaturedRepeat({ model = {}, labels, palette, onSelectPerson }) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const sizing = usePadding();
  const featured = model.featured;
  const pct = Math.max(0, Math.min(100, numberValue(featured?.pctOfLibrary)));
  const title = model.title || copy.featuredTitle;
  const intro = model.copy || copy.featuredCopy;
  const split = [
    { label: copy.featuredMovies, value: numberValue(featured?.uniqueMovies), color: colors.featuredMovies },
    numberValue(featured?.uniqueGames) > 0
      ? { label: copy.featuredGames, value: numberValue(featured.uniqueGames), color: colors.featuredGames }
      : null,
    { label: copy.featuredShows, value: numberValue(featured?.uniqueShows), color: colors.featuredShows },
  ].filter(Boolean);
  const summary = featured
    ? uiMessage("%(value_1)s, featured in %(value_2)s titles, %(value_3)s percent of titles. ", featured.name, formatNumber(featured.uniqueTitles), pct)
      + split.map(item => `${item.label} ${formatNumber(item.value)}`).join(', ')
    : copy.featuredEmpty;
  return <View style={[styles.featuredCard, {
      backgroundColor: colors.surface, borderRadius: colors.radius, padding: sizing.padding,
    }]}>
      <View style={styles.featuredHeader}>
        <Text style={[styles.featuredTitle, { color: colors.text }]}>{title}</Text>
        <Text style={[styles.featuredCopy, { color: colors.textMuted }]}>{intro}</Text>
      </View>
      {!featured
        ? <EmptyCopy text={copy.featuredEmpty} palette={colors} />
        : <View style={styles.featuredLayout}>
          <View style={styles.featuredIdentity}>
            <View style={styles.featuredPortraitWrap}>
              {featured.image
                ? <Image source={{ uri: featured.image }} accessibilityLabel={featured.name}
                  style={[styles.featuredImage, { backgroundColor: colors.surfaceStrong }]} resizeMode="cover" />
                : <View style={[styles.featuredImage, styles.featuredImageFallback, { backgroundColor: colors.surfaceStrong }]}>
                  <Text style={[styles.featuredInitial, { color: colors.textMuted }]}>{(featured.name || '?').slice(0, 1)}</Text>
                </View>}
            </View>
            <View style={styles.featuredStats}>
              <Text style={[styles.featuredName, { color: colors.text }]} numberOfLines={1}>{featured.name}</Text>
              <Text accessibilityLabel={summary} style={[styles.featuredTitles, { color: colors.link }]}>{formatNumber(featured.uniqueTitles)}</Text>
              <Text style={[styles.featuredTitlesLabel, { color: colors.textMuted }]}>{copy.featuredTitles}</Text>
              <View style={styles.featuredSplit}>
                {split.map(item => <View key={item.label} style={styles.featuredSplitItem}>
                  <Text style={[styles.featuredSplitValue, { color: item.color }]}>{formatNumber(item.value)}</Text>
                  <Text style={[styles.featuredSplitLabel, { color: colors.textMuted }]}>{item.label}</Text>
                </View>)}
              </View>
            </View>
            <View style={styles.featuredRing}>
              <RingChart
                segments={[
                  { key: 'featured', label: uiText('Featured'), value: pct, color: colors.accent },
                  { key: 'other', label: uiText('Other'), value: 100 - pct, color: 'rgba(255,255,255,0.08)' },
                ]}
                size={96} thickness={14} palette={colors}
                accessibilityLabel={`${featured.name}: ${pct}% ${copy.featuredOfTitles}`}
                centerTitle={`${pct}%`} centerCaption={copy.featuredOfTitles} />
            </View>
          </View>
          <View style={[styles.featuredFooter, { borderTopColor: colors.border }]}>
            <View style={styles.featuredKnownFor}>
              <Text style={[styles.featuredKnownForLabel, { color: colors.textMuted }]}>{copy.featuredKnownFor}</Text>
              <View style={styles.featuredPills}>
                {(featured.knownFor || []).length
                  ? featured.knownFor.map((pill, index) => <View key={`${pill.label}-${index}`}
                    style={[styles.featuredPill, { backgroundColor: colors.surfaceStrong }]}>
                    <Text style={[styles.featuredPillText, { color: colors.textSecondary }]}>{pill.label}</Text>
                  </View>)
                  : <Text style={[styles.featuredNoRoles, { color: colors.textMuted }]}>{copy.featuredNoRoles}</Text>}
              </View>
            </View>
            {onSelectPerson ? <Pressable accessibilityRole="button"
              accessibilityLabel={copy.featuredViewProfile}
              onPress={() => onSelectPerson(featured)}
              style={({ pressed }) => [styles.featuredProfile, pressed && styles.pressed]}>
              <Text style={[styles.featuredProfileText, { color: colors.link }]}>{copy.featuredViewProfile} {'\u2192'}</Text>
            </Pressable> : null}
          </View>
        </View>}
  </View>;
}

export function StatisticsCharts({ model = {}, labels, palette, onSelectPerson }) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const loading = Boolean(model.loading);
  const error = Boolean(model.error);
  const empty = Boolean(model.empty);
  if (error || loading || empty) {
    return <StatisticsState kind={error ? 'error' : loading ? 'loading' : 'empty'}
      labels={{
        loading: copy.loading,
        loadingCopy: copy.loadingCopy,
        loadError: copy.loadError,
        loadErrorCopy: copy.loadErrorCopy,
        empty: copy.empty,
        emptyCopy: copy.emptyCopy,
        retry: copy.retry,
      }}
      palette={colors} />;
  }
  return <View style={styles.root}>
    <StatisticsFeaturedRepeat model={{ featured: model.featured }} labels={copy}
      palette={colors} onSelectPerson={onSelectPerson} />
  </View>;
}

const styles = StyleSheet.create({
  root: { gap: 16, width: '100%' },
  card: { width: '100%' },
  cardHeader: { flexDirection: 'row', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12, marginBottom: 12 },
  cardHeaderCopy: { flexShrink: 1, minWidth: 0, gap: 2 },
  cardTitle: { fontSize: 16, lineHeight: 24, fontWeight: '600' },
  cardCopy: { fontSize: 12, lineHeight: 16 },
  emptyWrap: { paddingVertical: 32, alignItems: 'center' },
  emptyCopy: { fontSize: 14, lineHeight: 20, textAlign: 'center' },
  ring: { alignItems: 'center', justifyContent: 'center' },
  ringTick: { position: 'absolute', borderRadius: 0 },
  ringCenter: { position: 'absolute', alignItems: 'center', justifyContent: 'center' },
  ringCenterTitle: { fontSize: 16, lineHeight: 19, fontWeight: '700' },
  ringCenterCaption: { fontSize: 10.4, lineHeight: 12.5 },
  legendRow: { flexDirection: 'row', alignItems: 'center' },
  legendRowSpacing: { marginTop: 10 },
  legendLabelWrap: { flexShrink: 0, flexDirection: 'row', alignItems: 'center', gap: 6 },
  legendSwatch: { width: 10, height: 10, borderRadius: 2 },
  legendLabel: { flexShrink: 1, fontSize: 11, lineHeight: 14.3 },
  legendTrack: { flexGrow: 1, flexShrink: 1, height: 5, borderRadius: 3, overflow: 'hidden', minWidth: 40 },
  legendFill: { height: 5, borderRadius: 3 },
  legendPercent: { flexShrink: 0, width: 34, textAlign: 'center', fontSize: 11, lineHeight: 14.3, fontWeight: '600' },
  legendValue: { flexShrink: 0, textAlign: 'center', fontSize: 11, lineHeight: 14.3 },
  barChart: { flexDirection: 'row' },
  barAxis: { position: 'relative', flexShrink: 0 },
  barTick: { position: 'absolute', left: 0, right: 6, fontSize: 12, lineHeight: 14, textAlign: 'right', marginTop: -7 },
  barPlot: { flex: 1, minWidth: 0, justifyContent: 'flex-end' },
  barGridLine: { position: 'absolute', left: 0, right: 0, height: 1 },
  barRow: { flexDirection: 'row', alignItems: 'flex-end', height: '100%' },
  barSlot: { flexGrow: 1, flexShrink: 1, flexBasis: 0, width: 0, alignItems: 'center', justifyContent: 'flex-end', minWidth: 0 },
  barTrack: { width: '100%', alignItems: 'center', paddingHorizontal: 1 },
  barFill: { width: '100%', borderRadius: 6, borderWidth: 1 },
  barLabels: { flexDirection: 'row' },
  barLabelSlot: { flex: 1, alignItems: 'center', justifyContent: 'center', minWidth: 0, overflow: 'visible' },
  barLabel: { fontSize: 12, lineHeight: 14, textAlign: 'center' },
  tableHeader: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingBottom: 8, borderBottomWidth: 1, minWidth: 420 },
  tableTypeHeader: { flexGrow: 1, minWidth: 110, fontSize: 12, fontWeight: '500' },
  tableTotalHeader: { width: 56, fontSize: 12, fontWeight: '500', textAlign: 'right' },
  tableColumnHeader: { width: 84, fontSize: 12, fontWeight: '500', textAlign: 'right' },
  tableRow: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 8, borderBottomWidth: 1, minWidth: 420 },
  tableType: { flexGrow: 1, minWidth: 110, fontSize: 14 },
  tableTotal: { width: 56, fontSize: 14, fontWeight: '600', textAlign: 'right' },
  tableCompletedCell: { width: 116, flexDirection: 'row', alignItems: 'center', gap: 8 },
  tableProgressTrack: { width: 34, height: 4, borderRadius: 2, overflow: 'hidden' },
  tableProgressFill: { height: 4, borderRadius: 2 },
  tableCompletedValue: { flexGrow: 1, fontSize: 14, textAlign: 'right' },
  tableColumnValue: { width: 84, fontSize: 14, textAlign: 'right' },
  completionList: { gap: 8 },
  completionRow: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  completionLabel: { width: 72, fontSize: 12 },
  completionTrack: { flexGrow: 1, flexShrink: 1, height: 6, borderRadius: 3, overflow: 'hidden', minWidth: 30 },
  completionFill: { height: 6, borderRadius: 3 },
  completionValue: { width: 62, fontSize: 12, textAlign: 'right' },
  completionPercent: { width: 34, fontSize: 12, textAlign: 'right' },
  featuredCard: { width: '100%' },
  featuredHeader: { gap: 2, marginBottom: 16 },
  featuredTitle: { fontSize: 20, lineHeight: 28, fontWeight: '600' },
  featuredCopy: { fontSize: 14, lineHeight: 20 },
  featuredLayout: { gap: 16 },
  featuredIdentity: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  featuredPortraitWrap: { width: 96 },
  featuredImage: { width: 96, height: 96, borderRadius: 48 },
  featuredImageFallback: { alignItems: 'center', justifyContent: 'center' },
  featuredInitial: { fontSize: 28, fontWeight: '700' },
  featuredStats: { flexShrink: 1, flexGrow: 1, minWidth: 0, gap: 4 },
  featuredName: { fontSize: 18, lineHeight: 22, fontWeight: '600' },
  featuredTitles: { fontSize: 36, lineHeight: 36, fontWeight: '700' },
  featuredTitlesLabel: { fontSize: 12, lineHeight: 12, textTransform: 'uppercase', letterSpacing: 0.6 },
  featuredSplit: { flexDirection: 'row', gap: 16, flexWrap: 'wrap' },
  featuredSplitItem: { minWidth: 60 },
  featuredSplitValue: { fontSize: 24, lineHeight: 24, fontWeight: '600' },
  featuredSplitLabel: { fontSize: 12, lineHeight: 12, marginTop: 4 },
  featuredRing: { alignItems: 'center', justifyContent: 'center' },
  featuredFooter: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12, paddingTop: 16, borderTopWidth: 1, flexWrap: 'wrap' },
  featuredKnownFor: { flexShrink: 1, flexGrow: 1, gap: 8, minWidth: 160 },
  featuredKnownForLabel: { fontSize: 14, lineHeight: 20 },
  featuredPills: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  featuredPill: { borderRadius: 6, paddingHorizontal: 8, paddingVertical: 4 },
  featuredPillText: { fontSize: 12, lineHeight: 16, fontWeight: '500' },
  featuredNoRoles: { fontSize: 14, lineHeight: 20 },
  featuredProfile: { paddingVertical: 4 },
  featuredProfileText: { fontSize: 14, lineHeight: 20, fontWeight: '500' },
  pressed: { opacity: 0.72 },
});
