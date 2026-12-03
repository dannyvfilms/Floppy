import React, { useRef, useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  useWindowDimensions,
  View,
} from 'react-native';
import { actionIcons } from './actionIcons';
import { ArtworkImage } from './ArtworkImage';
import { Button } from './Button';
import { CardScrim } from './CardScrim';
import { Icon } from './Icon';
import { Tooltip } from './controls/Tooltip';
import { statisticsButtonPalette, StatisticsToolbar } from './StatisticsToolbar';

const DEFAULT_PALETTE = {
  background: '#18181b',
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#3f3f46',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  accent: '#6366f1',
  accentStrong: '#4f46e5',
  accentContrast: '#ffffff',
  link: '#818cf8',
  danger: '#ef4444',
  warning: '#f59e0b',
  success: '#10b981',
  radius: 18,
  radiusSmall: 6,
  menuSurface: '#1f1f23',
  menuBorder: '#3f3f46',
  ratingStar: '#facc15',
  activeDay: '#34d399',
  streak: '#fb7185',
};

const DEFAULT_LABELS = {
  spent: "You've spent",
  hours: 'hours',
  with: 'with',
  titles: 'titles',
  daysOf: "That's",
  days: 'days of',
  keepExploring: '. Keep exploring.',
  averageDaily: 'Avg. Daily',
  averageRating: 'Avg. Rating',
  completion: 'Completion',
  mostActiveDay: 'Busiest Day',
  currentStreak: 'Streak',
  hoursShort: 'hrs',
  day: 'day',
  daysLabel: 'days',
  showComparisonTotals: 'Show comparison totals',
  vs: 'vs',
  loading: 'Loading statistics...',
  loadingCopy: 'Calculated on the server from your tracked history.',
  loadError: 'Statistics could not be loaded.',
  loadErrorCopy: 'Check the server connection and try again.',
  retry: 'Try again',
  empty: 'Nothing tracked in this range',
  emptyCopy: 'Choose a wider range or add something to your library.',
  firstPlay: 'First Play',
  lastPlay: 'Last Play',
  highlightsTitle: 'Your Highlights',
  highlightsCopy: 'Key moments from your library this period.',
  today: 'Today',
  notAvailable: '--',
};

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
  return numberValue(value).toLocaleString();
}

function plural(count, one, many) {
  return count === 1 ? one : many;
}

function SummaryCard({
  icon, color, iconBackground, label, value, valueSuffix, valueSize, palette, layout,
}) {
  return <View testID="stats-summary-card" style={[styles.summaryCard, layout.card, layout.minHeight && {
    minHeight: layout.minHeight,
  }, {
    backgroundColor: palette.surface,
  }]}>
    <View style={[styles.summaryIcon, {
      width: layout.iconBox,
      height: layout.iconBox,
      borderRadius: layout.iconBox / 2,
      padding: layout.iconPad,
      backgroundColor: iconBackground || `${color}33`,
    }]}>
      <Icon spec={actionIcons[icon]} size={layout.iconSize} color={color} />
    </View>
    <View style={styles.summaryCopy}>
      <Text testID="stats-summary-label" style={[styles.summaryLabel, {
        fontSize: layout.labelSize,
        lineHeight: layout.labelLine,
        color: palette.textMuted,
      }]}
        numberOfLines={1}>{label}</Text>
      <Text testID="stats-summary-value" style={[styles.summaryValue, {
        fontSize: valueSize || layout.valueSize,
        lineHeight: Math.round(layout.valueSize * 1.33),
        color: palette.text,
      }]}
        numberOfLines={1}>{value}{valueSuffix ? <Text style={{
        fontSize: layout.suffixSize,
        fontWeight: '700',
        color: palette.textMuted,
      }}> / {valueSuffix}</Text> : null}</Text>
    </View>
  </View>;
}

export function StatisticsHero({ model, labels, palette }) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const summary = model.summary || {};
  const totalHours = numberValue(summary.totalHours);
  const total = numberValue(summary.total);
  const totalDays = numberValue(summary.totalDays);
  const { width } = useWindowDimensions();
  const desktop = width >= 1024;
  const desktopContentWidth = Math.max(560, width - 320);
  const textWidth = (desktopContentWidth - 16) * 0.4;
  const titleSize = desktop ? Math.min(56, Math.max(19.2, textWidth * 0.08)) : 22;
  const typeLabel = summary.typeLabel || copy.titles;
  const comparison = summary.comparison || {};
  const showComparison = comparison.label && comparison.periodLabel;
  const increased = comparison.state === 'up' || comparison.state === 'new';
  const comparisonColor = increased ? colors.success
    : comparison.state === 'down' ? colors.danger : colors.textMuted;
  return <View style={styles.hero}>
    <Text numberOfLines={desktop ? 1 : undefined} style={[styles.heroLine, {
      fontSize: titleSize,
      lineHeight: titleSize * 1.1,
      color: colors.text,
    }]}>
      {copy.spent} <Text style={{ color: colors.link }}>{formatNumber(totalHours)}</Text> {copy.hours}
    </Text>
    <Text testID="stats-hero-count" numberOfLines={desktop ? 1 : undefined} style={[styles.heroLine, {
      fontSize: titleSize,
      lineHeight: titleSize * 1.1,
      color: colors.text,
    }]}>
      {copy.with} <Text style={{ color: colors.link }}>{formatNumber(total)}</Text> {typeLabel}.
    </Text>
    {showComparison ? <View testID="stats-hero-comparison" style={[styles.heroCaptionRow, styles.heroCaptionCompact]}>
      <View style={[styles.heroSpark, styles.compactSpark, { backgroundColor: colors.surface }]}>
        <Text style={[styles.heroSparkText, styles.comparisonGlyph, { color: comparisonColor }]}>
          {increased ? '\u2197' : comparison.state === 'down' ? '\u2198' : '\u2192'}
        </Text>
      </View>
      <Text testID="stats-hero-comparison-label" style={[styles.heroCaption, styles.compactCaption, { color: colors.textMuted }]}>
        <Text style={{ color: comparisonColor, fontWeight: '700' }}>{comparison.label}</Text>{' '}
        {copy.vs} {comparison.periodLabel}
      </Text>
      {comparison.details ? <View>
        <Tooltip label={copy.showComparisonTotals} text={comparison.details}
          trigger={<Icon spec={actionIcons.info} size={12} color={colors.textMuted} />}
          palette={{
            bubbleBackground: colors.surfaceStrong,
            bubbleBorder: colors.border,
            bubbleText: colors.text,
            closeText: colors.textMuted,
          }} />
      </View> : null}
    </View> : <View style={[styles.heroCaptionRow, !desktop && styles.heroCaptionCompact]}>
      <View style={[styles.heroSpark, !desktop && styles.compactSpark, { backgroundColor: colors.surface }]}>
        <Text style={[styles.heroSparkText, { color: colors.link }]}>{'\u2726'}</Text>
      </View>
      <Text style={[styles.heroCaption, !desktop && styles.compactCaption, { color: colors.textMuted }]}>
        {copy.daysOf} <Text style={{ color: colors.textSecondary }}>{formatNumber(totalDays)}</Text> {copy.days}{' '}
        {summary.typeFlavor || copy.titles}{copy.keepExploring}
      </Text>
    </View>}
  </View>;
}

export function HighlightCard({ item, palette, onSelectHighlight, width }) {
  const title = item.title || DEFAULT_LABELS.notAvailable;
  const open = item.href && onSelectHighlight ? () => onSelectHighlight(item) : undefined;
  const Frame = open ? Pressable : View;
  return <Frame testID="stats-highlight-card" accessibilityRole={open ? 'link' : undefined} onPress={open}
    style={[styles.highlightCard, { minHeight: width * 2 / 3, backgroundColor: palette.surface }]}>
    <ArtworkImage src={item.image} style={StyleSheet.absoluteFill} palette={{ placeholder: palette.surfaceStrong }} />
    <View style={styles.highlightCopy}>
      <CardScrim style={styles.highlightScrim} />
      <Text style={styles.highlightLabel}>{item.label}</Text>
      <Text testID="stats-highlight-title" style={styles.highlightTitle}>{title}</Text>
    </View>
  </Frame>;
}

export function StatisticsHighlights({ model, labels, palette, onSelectHighlight }) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const { width } = useWindowDimensions();
  const [trackWidth, setTrackWidth] = useState(0);
  const [page, setPage] = useState(0);
  const scrollRef = useRef(null);
  const cards = (model.highlights || []).slice(0, 3);
  if (!cards.length) return null;

  const desktop = width >= 1024;
  const heading = !desktop ? <View testID="stats-highlights-heading" style={styles.highlightsHeading}>
    <View style={[styles.heroSpark, { backgroundColor: colors.surface }]}>
      <Text style={[styles.heroSparkText, { color: colors.link }]}>{'\u2726'}</Text>
    </View>
    <View style={styles.summaryCopy}>
      <Text accessibilityRole="header" style={[styles.highlightsTitle, { color: colors.text }]}>
        {copy.highlightsTitle}
      </Text>
      <Text style={[styles.heroCaption, styles.compactCaption, { color: colors.textMuted }]}>{copy.highlightsCopy}</Text>
    </View>
  </View> : null;

  if (width >= 640) {
    const estimatedTrackWidth = desktop ? (width - 336) * 0.6 : width - 48;
    const cardWidth = ((trackWidth || estimatedTrackWidth) - 16 * (cards.length - 1)) / cards.length;
    return <View>
      {heading}
      <View style={styles.highlightRow} onLayout={event => setTrackWidth(event.nativeEvent.layout.width)}>
        {cards.map(item => <View key={item.key || item.label} style={styles.highlightGrow}>
          <HighlightCard item={item} width={cardWidth} palette={colors} onSelectHighlight={onSelectHighlight} />
        </View>)}
      </View>
    </View>;
  }

  const pageWidth = Math.max(1, trackWidth || width - 48);
  return <View>
    {heading}
    <ScrollView ref={scrollRef} horizontal
      onLayout={event => setTrackWidth(event.nativeEvent.layout.width)}
      showsHorizontalScrollIndicator={false}
      pagingEnabled
      onMomentumScrollEnd={event => {
        const offset = event.nativeEvent.contentOffset.x;
        setPage(Math.round(offset / Math.max(1, pageWidth)));
      }}
      contentContainerStyle={styles.highlightCarousel}>
      {cards.map(item => <View key={item.key || item.label} style={{ width: pageWidth }}>
        <HighlightCard item={item} width={pageWidth} palette={colors} onSelectHighlight={onSelectHighlight} />
      </View>)}
    </ScrollView>
    <View style={styles.highlightDots}>
      {cards.map((item, index) => <Pressable key={item.key || item.label}
        accessibilityRole="button"
        accessibilityLabel={`Show ${item.label} highlight`}
        onPress={() => {
          setPage(index);
          scrollRef.current?.scrollTo?.({ x: index * pageWidth, animated: true });
        }}
        style={[styles.highlightDot, {
          backgroundColor: index === page ? '#818cf8' : colors.textMuted,
        }]} />)}
    </View>
  </View>;
}

export function StatisticsSummaryCards({ model, labels, palette }) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const summary = model.summary || {};
  const scaleMax = numberValue(model.scaleMax) || 10;
  const { width } = useWindowDimensions();
  const compact = width >= 1024 && width < 1536;
  const desktop = width >= 1024;
  const [rowWidth, setRowWidth] = useState(0);
  const cardWidth = Math.max(114, Math.min(152, ((rowWidth || width) - 16) / 3));
  const gap = desktop ? 16 : 8;
  const layout = {
    card: {
      padding: width >= 1536 ? 20 : desktop ? 12 : 6,
      ...(!desktop && { paddingStart: 10 }),
      flexDirection: compact ? 'column' : 'row',
      alignItems: compact ? 'flex-start' : 'center',
      gap: 8,
      flexGrow: desktop ? 0 : 1,
    },
    iconBox: !desktop ? 28 : compact ? 30 : 44,
    iconPad: !desktop ? 5 : compact ? 4 : 12,
    iconSize: !desktop ? 17 : compact ? 20 : 24,
    labelSize: desktop ? 14 : 10,
    labelLine: desktop ? 20 : 13,
    valueSize: !desktop ? 15 : compact ? 17 : 20,
    suffixSize: desktop ? 18 : 11,
    minHeight: desktop ? 88 : 52,
  };

  const hasTotal = numberValue(summary.total) > 0;
  const dailyHours = model.rangeDays > 0 ? numberValue(summary.totalMinutes) / (60 * model.rangeDays) : null;
  const averageDaily = dailyHours !== null
    ? dailyHours.toLocaleString(undefined, { minimumFractionDigits: 1, maximumFractionDigits: dailyHours < 1 ? 2 : 1 })
    : null;
  const completion = hasTotal
    ? (numberValue(summary.completed) / numberValue(summary.total)).toLocaleString(undefined, {
      style: 'percent', maximumFractionDigits: 0,
    })
    : copy.notAvailable;
  const ratingValue = summary.hasScore ? String(summary.averageScore) : copy.notAvailable;
  const ratingSuffix = summary.hasScore ? String(scaleMax) : '';
  const mostActiveValue = summary.mostActiveDayLabel || summary.mostActiveDay || copy.notAvailable;
  const currentStreak = numberValue(summary.currentStreak);
  const streakValue = hasTotal
    ? `${currentStreak} ${plural(currentStreak, copy.day, copy.daysLabel)}`
    : copy.notAvailable;

  const cards = [
    <SummaryCard key="daily" icon="clock" color={colors.link} iconBackground="rgba(99, 102, 241, 0.28)" label={copy.averageDaily}
      value={averageDaily === null ? copy.notAvailable : `${averageDaily} ${copy.hoursShort}`}
      palette={colors} layout={layout} />,
    <SummaryCard key="rating" icon="star" color={colors.ratingStar}
      iconBackground="rgba(202, 138, 4, 0.25)" label={copy.averageRating}
      value={ratingValue} valueSuffix={ratingSuffix} palette={colors} layout={layout} />,
    <SummaryCard key="completed" icon="layers" color={colors.link} iconBackground="rgba(99, 102, 241, 0.28)" label={copy.completion}
      value={completion} palette={colors} layout={layout} />,
    <SummaryCard key="active" icon="calendar" color={colors.activeDay}
      iconBackground="rgba(5, 150, 105, 0.2)" label={copy.mostActiveDay}
      value={mostActiveValue} valueSize={desktop ? undefined : 10} palette={colors} layout={layout} />,
    <SummaryCard key="streak" icon="flame" color={colors.streak}
      iconBackground="rgba(220, 38, 38, 0.2)" label={copy.currentStreak}
      value={streakValue} palette={colors} layout={layout} />,
  ];
  if (!desktop) return <ScrollView testID="stats-summary-cards" horizontal tabIndex={0}
    onLayout={event => setRowWidth(event.nativeEvent.layout.width)}
    contentContainerStyle={{ gap }}>
    {cards.map(card => <View key={card.key} testID="stats-summary-cell"
      style={{ width: cardWidth }}>
      {card}
    </View>)}
  </ScrollView>;

  return <View testID="stats-summary-cards" style={styles.summaryColumn}>
    <View testID="stats-summary-row" style={[styles.summaryRow, { gap }]}>
      {cards.map(card => <View key={card.key} testID="stats-summary-cell" style={styles.summaryCell}>
        {card}
      </View>)}
    </View>
  </View>;
}

export function StatisticsActivityOverview({ model, labels, palette, onSelectHighlight }) {
  const colors = mergePalette(palette);
  const { width } = useWindowDimensions();
  const desktop = width >= 1024;
  // Phones and tablets read the metrics before the artwork, including when the Duo rail narrows the content.
  if (!desktop) return <View style={styles.activityOverview}>
    <StatisticsHero model={model} labels={labels} palette={colors} />
    <StatisticsSummaryCards model={model} labels={labels} palette={colors} />
    <StatisticsHighlights model={model} labels={labels} palette={colors} onSelectHighlight={onSelectHighlight} />
  </View>;

  return <View style={styles.activityOverview}>
    <View style={[styles.heroRow, styles.heroRowWide]}>
      <View style={styles.heroTextWide}>
        <StatisticsHero model={model} labels={labels} palette={colors} />
      </View>
      <View style={styles.heroCardsWide}>
        <StatisticsHighlights model={model} labels={labels} palette={colors}
          onSelectHighlight={onSelectHighlight} />
      </View>
    </View>
    <StatisticsSummaryCards model={model} labels={labels} palette={colors} />
  </View>;
}

export function StatisticsState({ kind = 'loading', labels, palette, onRetry }) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const isError = kind === 'error';
  const isEmpty = kind === 'empty';
  return <View style={[styles.stateCard, { backgroundColor: colors.surface, borderColor: colors.border }]}>
    {kind === 'loading' ? <ActivityIndicator color={colors.accent} /> : null}
    <Text style={[styles.stateTitle, { color: colors.text }]}>
      {isError ? copy.loadError : isEmpty ? copy.empty : copy.loading}
    </Text>
    <Text style={[styles.stateCopy, { color: colors.textMuted }]}>
      {isError ? copy.loadErrorCopy : isEmpty ? copy.emptyCopy : copy.loadingCopy}
    </Text>
    {isError && onRetry ? <Button label={copy.retry} width="auto"
      onPress={onRetry} palette={statisticsButtonPalette(colors)} /> : null}
  </View>;
}

export function StatisticsSummary({
  model = {},
  labels,
  palette,
  onChangeRange,
  onChangeMediaTypes,
  onRefresh,
  onSelectHighlight,
  onRetry,
  comparison,
  onCompareMode,
  ToolbarMenu,
  renderToolbarControls,
}) {
  const colors = mergePalette(palette);
  const loading = Boolean(model.loading);
  const error = Boolean(model.error);
  const empty = Boolean(model.empty);
  return <View style={[styles.root, renderToolbarControls && styles.rootWithRail]}>
    <StatisticsToolbar Menu={ToolbarMenu} renderControls={renderToolbarControls} model={model} labels={labels} palette={colors}
      onChangeRange={onChangeRange}
      onChangeMediaTypes={onChangeMediaTypes}
      comparison={comparison}
      onCompareMode={onCompareMode}
      onRefresh={onRefresh} />
    {error ? <StatisticsState kind="error" labels={labels} palette={colors} onRetry={onRetry} />
      : loading ? <StatisticsState kind="loading" labels={labels} palette={colors} />
        : empty ? <StatisticsState kind="empty" labels={labels} palette={colors} />
          : <StatisticsActivityOverview model={model} labels={labels} palette={colors}
            onSelectHighlight={onSelectHighlight} />}
  </View>;
}

const styles = StyleSheet.create({
  root: { gap: 16, width: '100%' },
  rootWithRail: { gap: 0 },
  hero: { gap: 0, justifyContent: 'center' },
  heroRow: { gap: 12, width: '100%' },
  heroRowWide: { flexDirection: 'row', alignItems: 'flex-start', gap: 16 },
  heroTextWide: { flex: 2, minWidth: 0, alignSelf: 'center' },
  heroCardsWide: { flex: 3, minWidth: 0 },
  heroLine: { fontWeight: '700' },
  heroCaptionRow: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 16, paddingBottom: 12 },
  heroCaptionCompact: { marginTop: 10, paddingBottom: 0 },
  heroSpark: { width: 28, height: 28, borderRadius: 14, alignItems: 'center', justifyContent: 'center' },
  compactSpark: { width: 19, height: 19 },
  heroSparkText: { fontSize: 13 },
  comparisonGlyph: { fontSize: 11 },
  heroCaption: { flexShrink: 1, fontSize: 14, lineHeight: 20 },
  compactCaption: { fontSize: 12, lineHeight: 16 },
  highlightsHeading: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 12 },
  highlightsTitle: { fontSize: 15, lineHeight: 19, fontWeight: '700' },
  highlightRow: { flexDirection: 'row', alignItems: 'stretch', gap: 16 },
  highlightGrow: { flex: 1, minWidth: 0 },
  highlightCarousel: {},
  highlightCard: {
    borderRadius: 12,
    overflow: 'hidden',
    flexGrow: 1,
    justifyContent: 'flex-end',
  },
  highlightCopy: { padding: 10, paddingTop: 20 },
  highlightScrim: { ...StyleSheet.absoluteFillObject },
  highlightLabel: { color: '#d1d5db', fontSize: 12, lineHeight: 16 },
  highlightTitle: { color: '#ffffff', fontSize: 14, lineHeight: 18, fontWeight: '700' },
  highlightDots: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8, marginTop: 12, marginBottom: 12 },
  highlightDot: { width: 8, height: 8, borderRadius: 4 },
  summaryColumn: { width: '100%' },
  summaryRow: { flexDirection: 'row', width: '100%' },
  summaryCell: { flex: 1, minWidth: 0 },
  summaryCard: {
    borderRadius: 12,
    minWidth: 0,
    overflow: 'visible',
  },
  summaryIcon: { alignItems: 'center', justifyContent: 'center', flexShrink: 0 },
  // maxWidth keeps a stacked card's one-line text inside it with a wide font.
  summaryCopy: { flexShrink: 1, minWidth: 0, maxWidth: '100%', gap: 0 },
  summaryLabel: { fontWeight: '500' },
  summaryValue: { fontWeight: '700' },
  activityOverview: { gap: 16, width: '100%' },
  stateCard: { alignItems: 'center', gap: 8, padding: 24, borderRadius: 10, borderWidth: 1 },
  stateTitle: { fontSize: 15, fontWeight: '600', textAlign: 'center' },
  stateCopy: { fontSize: 12, textAlign: 'center', lineHeight: 17 },
});
