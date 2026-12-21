import React, { useState } from 'react';
import {
  Pressable,
  ActivityIndicator,
  ScrollView,
  StyleSheet,
  Text,
  useWindowDimensions,
  View,
} from 'react-native';
import { actionIcons } from './actionIcons';
import { Button } from './Button';
import { Icon } from './Icon';
import { InsightFrame } from './InsightFrame';
import { COMPACT_CARD_WIDTH } from './mediaCardSizing';
import { RatingSheet } from './RatingSheet';
import { INSIGHT_TITLES, StatisticsInsightBody, initialStreakKind, streakDrilldown } from './StatisticsInsights';
import { MediaCard } from './MediaCard';
import { Rail } from './Rail';
import { statisticsHighlightScope } from './statisticsHighlightScope';
import { Tooltip } from './controls/Tooltip';
import { StatisticsActivity } from './StatisticsActivity';
import { CARD_GAP, HighlightCard, StatisticsMediaStory, statisticsCardWidth } from './StatisticsMediaStory';
import { StatisticsRankings, StatisticsSectionHeading } from './StatisticsRankings';
import { statisticsButtonPalette, StatisticsToolbar, ToolbarMenu } from './StatisticsToolbar';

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
  highlightsTitle: 'Your Highlights',
  highlightsCopy: 'Standouts from your library this period.',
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

// A wide system font can make a long value (a date, "12.5 h") wider than the room a
// narrow card leaves it. Shrink only when the estimated width would not fit, so a
// card that fits keeps its size. 0.72em per bold character covers the widest common fallbacks (Verdana).
const VALUE_CHAR_EM = 0.72;
const MIN_VALUE_SIZE = 9;
function fitValueSize(size, text, textWidth) {
  if (!textWidth || !text) return size;
  const fit = Math.floor(textWidth / (text.length * VALUE_CHAR_EM));
  return Math.max(MIN_VALUE_SIZE, Math.min(size, fit));
}

// One statistic (C-STATS.1): a tinted icon beside a label above its value. Shared by the
// Statistics summary row and the figures inside its sheets.
function SummaryCard({
  icon, color, iconBackground, label, value, valueSuffix, valueSize, textWidth, palette, layout, onPress,
  testID = 'stats-summary',
}) {
  const baseSize = valueSize || layout.valueSize;
  const fittedSize = fitValueSize(baseSize, `${value}${valueSuffix || ''}`, textWidth);
  const cardStyle = [styles.summaryCard, layout.card, layout.minHeight && {
    minHeight: layout.minHeight,
  }, {
    backgroundColor: palette.surface,
  }];
  const content = <>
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
      <View style={styles.summaryLabelRow}>
        <Text testID={`${testID}-label`} style={[styles.summaryLabel, {
          fontSize: layout.labelSize,
          lineHeight: layout.labelLine,
          color: palette.textMuted,
        }]}
          numberOfLines={layout.labelLines || 1}>{label}</Text>
        {onPress ? <Icon spec={actionIcons.chevronRight} size={10} color={palette.textMuted} /> : null}
      </View>
      <Text testID={`${testID}-value`} style={[styles.summaryValue, {
        fontSize: fittedSize,
        lineHeight: Math.round(layout.valueSize * 1.33),
        color: palette.text,
      }]}
        numberOfLines={1}>{value}{valueSuffix ? <Text style={{
        fontSize: layout.suffixSize,
        fontWeight: '700',
        color: palette.textMuted,
      }}> / {valueSuffix}</Text> : null}</Text>
    </View>
  </>;
  if (!onPress) return <View testID={`${testID}-card`} style={cardStyle}>{content}</View>;
  return <InsightFrame>
    <Pressable testID={`${testID}-card`} accessibilityRole="button" aria-haspopup="dialog"
      accessibilityLabel={`${label}: ${value}${valueSuffix ? ` of ${valueSuffix}` : ''}. Show details`}
      onPress={onPress} style={({ pressed }) => [cardStyle, pressed && { opacity: 0.72 }]}>{content}</Pressable>
  </InsightFrame>;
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

export function StatisticsHighlights({ model, labels, palette, onSelectHighlight }) {
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const { width } = useWindowDimensions();
  const [rowWidth, setRowWidth] = useState(0);
  const selectedTypes = model.mediaTypes?.selected || [];
  const { cards, memories } = statisticsHighlightScope(model.highlightGoals || {}, selectedTypes);
  if (!cards.length && !memories.length) return null;

  const cardWidth = statisticsCardWidth(model, rowWidth || width - 32);
  const renderCard = item => <HighlightCard item={item} palette={colors}
    onSelectHighlight={onSelectHighlight} width={cardWidth} />;
  const scope = selectedTypes.join(',');
  return <View onLayout={event => setRowWidth(event.nativeEvent.layout.width)}>
    <StatisticsSectionHeading testID="stats-highlights-heading" title={copy.highlightsTitle}
      subtitle={copy.highlightsCopy} palette={colors} />
    <Rail key={scope} testID="stats-highlights-rail" accessibilityLabel={copy.highlightsTitle}
      items={[...cards, ...memories].map(item => ({ ...item, id: item.key }))} itemWidth={cardWidth} itemGap={CARD_GAP} endPadding={0}
      palette={colors} renderItem={renderCard} />
  </View>;
}

export function StatisticsSummaryCards({ model, labels, palette, renderSheet, onSelectHighlight, Menu = ToolbarMenu }) {
  const [insight, setInsight] = useState(null);
  const [insightOpen, setInsightOpen] = useState(false);
  // The streak sheet is navigable (C-SHEET-NAV): which media type it has drilled into lives here,
  // beside the presenter that draws the header, so the title and Back always match the body.
  const [streakKind, setStreakKind] = useState(null);
  const [interestDetail, setInterestDetail] = useState(null);
  const openInsight = kind => model.insights ? () => {
    setInsight(kind);
    setStreakKind(kind === 'streak' ? initialStreakKind(model) : null);
    setInterestDetail(null);
    setInsightOpen(true);
  } : undefined;
  const copy = mergeLabels(labels);
  const colors = mergePalette(palette);
  const summary = model.summary || {};
  const scaleMax = numberValue(model.scaleMax) || 10;
  const { width } = useWindowDimensions();
  const [rowWidth, setRowWidth] = useState(0);
  const cardWidth = statisticsCardWidth(model, rowWidth || width - 32);
  // A compact card has no room to spare, so its insets are tighter.
  const phone = cardWidth <= COMPACT_CARD_WIDTH;
  const inset = phone ? { start: 6, end: 2, gap: 4, icon: 24 } : { start: 10, end: 6, gap: 8, icon: 28 };
  const layout = {
    card: {
      padding: inset.end,
      paddingStart: inset.start,
      flexDirection: 'row',
      alignItems: 'center',
      gap: inset.gap,
    },
    iconBox: inset.icon,
    iconPad: phone ? 4 : 5,
    iconSize: phone ? 15 : 17,
    labelSize: 10,
    labelLine: 13,
    valueSize: 15,
    suffixSize: 11,
    minHeight: 52,
  };
  // Room for one card's text: the card minus its padding and the icon beside it.
  const textWidth = cardWidth - inset.start - inset.end - inset.icon - inset.gap;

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
  const hasStreak = hasTotal || numberValue(summary.longestStreak) > 0 || currentStreak > 0;

  const cards = [
    <SummaryCard key="daily" icon="clock" color={colors.link} iconBackground="rgba(99, 102, 241, 0.28)" label={copy.averageDaily}
      value={averageDaily === null ? copy.notAvailable : `${averageDaily} ${copy.hoursShort}`}
      textWidth={textWidth} palette={colors} layout={layout}
      onPress={numberValue(summary.totalMinutes) > 0 ? openInsight('activity') : undefined} />,
    <SummaryCard key="rating" icon="star" color={colors.ratingStar}
      iconBackground="rgba(202, 138, 4, 0.25)" label={copy.averageRating}
      value={ratingValue} valueSuffix={ratingSuffix} textWidth={textWidth} palette={colors} layout={layout}
      onPress={summary.hasScore ? openInsight('rating') : undefined} />,
    <SummaryCard key="completed" icon="layers" color={colors.link} iconBackground="rgba(99, 102, 241, 0.28)" label={copy.completion}
      value={completion} textWidth={textWidth} palette={colors} layout={layout}
      onPress={hasTotal ? openInsight('status') : undefined} />,
    <SummaryCard key="active" icon="calendar" color={colors.activeDay}
      iconBackground="rgba(5, 150, 105, 0.2)" label={copy.mostActiveDay}
      value={mostActiveValue} valueSize={10} textWidth={textWidth} palette={colors} layout={layout} />,
    <SummaryCard key="streak" icon="flame" color={colors.streak}
      iconBackground="rgba(220, 38, 38, 0.2)" label={copy.currentStreak}
      value={streakValue} textWidth={textWidth} palette={colors} layout={layout}
      onPress={hasStreak ? openInsight('streak') : undefined} />,
  ];
  const headlines = insight && {
    activity: [`${averageDaily ?? copy.notAvailable} ${copy.hoursShort}`, 'Average per day, including days with nothing tracked.'],
    rating: [`${ratingValue} / ${scaleMax}`, 'Average of every rated title.'],
    status: [completion, `${formatNumber(summary.completed)} of ${formatNumber(summary.total)} titles completed.`],
    streak: [`${currentStreak} ${plural(currentStreak, copy.day, copy.daysLabel)}`, 'Current streak.'],
  }[insight];
  const drilled = insight === 'streak' ? streakDrilldown(model, streakKind) : null;
  const sheet = insight && {
    open: insightOpen,
    preserveScroll: insight === 'rating' || insight === 'activity',
    // Composition rows need room together on native; the web card sizes itself.
    snapPoints: insight === 'activity' ? ['full'] : undefined,
    title: interestDetail?.title || (drilled ? drilled.title : INSIGHT_TITLES[insight]),
    subtitle: model.rankingRange || model.range?.label,
    back: interestDetail ? { label: INSIGHT_TITLES[insight], onPress: () => setInterestDetail(null) }
      : drilled ? { label: INSIGHT_TITLES.streak, onPress: () => setStreakKind(null) } : undefined,
    onClose: () => setInsightOpen(false),
    onDismissed: () => { if (!insightOpen) setInsight(null); },
    children: <StatisticsInsightBody Tile={SummaryCard} kind={insight} value={headlines[0]} caption={headlines[1]}
      model={model} palette={colors} onSelectHighlight={onSelectHighlight} Menu={Menu}
      streakKind={streakKind} onStreakKind={setStreakKind}
      interestDetail={interestDetail} onInterestDetail={setInterestDetail}
      // The Expo sheet is the one that supplies its own presenter.
      variant={renderSheet ? 'native' : 'web'} />,
  };
  const overlay = sheet ? (renderSheet ? renderSheet(sheet) : <RatingSheet open={sheet.open} title={sheet.title}
    subtitle={sheet.subtitle} back={sheet.back} onClose={sheet.onClose} palette={colors} fitContent>{sheet.children}</RatingSheet>) : null;

  // The row scrolls when five cards do not fit, like the rails below it.
  return <>
    <ScrollView testID="stats-summary-cards" horizontal tabIndex={0}
      onLayout={event => setRowWidth(event.nativeEvent.layout.width)}
      contentContainerStyle={{ gap: CARD_GAP }}>
      {cards.map(card => <View key={card.key} testID="stats-summary-cell"
        style={{ width: cardWidth }}>
        {card}
      </View>)}
    </ScrollView>
    {overlay}
  </>;
}

export function StatisticsActivityOverview({ model, labels, palette, onSelectHighlight, Menu, renderRankingSheet, toolbar, onActivityPreference }) {
  const colors = mergePalette(palette);
  return <View style={styles.activityOverview}>
    <View style={toolbar ? styles.heroToolbarRow : undefined}>
      <View style={toolbar ? styles.heroToolbarTitle : undefined}><StatisticsHero model={model} labels={labels} palette={colors} /></View>
      {toolbar ? <View style={styles.heroToolbarControls}>{toolbar}</View> : null}
    </View>
    <StatisticsSummaryCards model={model} labels={labels} palette={colors} renderSheet={renderRankingSheet}
      onSelectHighlight={onSelectHighlight} Menu={Menu} />
    <StatisticsHighlights model={model} labels={labels} palette={colors} onSelectHighlight={onSelectHighlight} />
    <StatisticsRankings model={model} palette={colors} Menu={Menu} renderSheet={renderRankingSheet}
      onOpenItem={onSelectHighlight} />
    <StatisticsMediaStory model={model} labels={labels} palette={colors} />
    <StatisticsActivity activity={model.activity} selectedTypes={model.mediaTypes?.selected} palette={colors}
      Menu={Menu} onPreference={onActivityPreference} />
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
  renderRankingSheet,
  onActivityPreference,
}) {
  const colors = mergePalette(palette);
  const loading = Boolean(model.loading);
  const error = Boolean(model.error);
  const empty = Boolean(model.empty);
  const { width } = useWindowDimensions();
  const inlineToolbar = width >= 768 && !renderToolbarControls && !loading && !error && !empty;
  const toolbar = <StatisticsToolbar Menu={ToolbarMenu} renderControls={renderToolbarControls} model={model} labels={labels} palette={colors}
    onChangeRange={onChangeRange} onChangeMediaTypes={onChangeMediaTypes} comparison={comparison}
    onCompareMode={onCompareMode} onRefresh={onRefresh} />;
  return <View style={[styles.root, renderToolbarControls && styles.rootWithRail]}>
    {!inlineToolbar ? toolbar : null}
    {error ? <StatisticsState kind="error" labels={labels} palette={colors} onRetry={onRetry} />
      : loading ? <StatisticsState kind="loading" labels={labels} palette={colors} />
        : empty ? <StatisticsState kind="empty" labels={labels} palette={colors} />
          : <StatisticsActivityOverview model={model} labels={labels} palette={colors}
            onSelectHighlight={onSelectHighlight} Menu={ToolbarMenu} renderRankingSheet={renderRankingSheet}
            toolbar={inlineToolbar ? toolbar : null} onActivityPreference={onActivityPreference} />}
  </View>;
}

const styles = StyleSheet.create({
  root: { gap: 16, width: '100%' },
  rootWithRail: { gap: 0 },
  hero: { gap: 0, justifyContent: 'center' },
  heroToolbarRow: { flexDirection: 'row', alignItems: 'flex-start', gap: 16 },
  heroToolbarTitle: { flex: 1, minWidth: 0 },
  heroToolbarControls: { width: 360 },
  heroLine: { fontWeight: '700' },
  heroCaptionRow: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 16, paddingBottom: 12 },
  heroCaptionCompact: { marginTop: 10, paddingBottom: 0 },
  heroSpark: { width: 28, height: 28, borderRadius: 14, alignItems: 'center', justifyContent: 'center' },
  compactSpark: { width: 19, height: 19 },
  heroSparkText: { fontSize: 13 },
  comparisonGlyph: { fontSize: 11 },
  heroCaption: { flexShrink: 1, fontSize: 14, lineHeight: 20 },
  compactCaption: { fontSize: 12, lineHeight: 16 },
  summaryCard: {
    borderRadius: 12,
    minWidth: 0,
    overflow: 'visible',
  },
  summaryIcon: { alignItems: 'center', justifyContent: 'center', flexShrink: 0 },
  // maxWidth keeps a stacked card's one-line text inside it with a wide font.
  summaryCopy: { flexShrink: 1, minWidth: 0, maxWidth: '100%', gap: 0 },
  summaryLabelRow: { flexDirection: 'row', alignItems: 'center', gap: 2 },
  summaryLabel: { fontWeight: '500', flexShrink: 1 },
  summaryValue: { fontWeight: '700' },
  activityOverview: { gap: 16, width: '100%' },
  stateCard: { alignItems: 'center', gap: 8, padding: 24, borderRadius: 10, borderWidth: 1 },
  stateTitle: { fontSize: 15, fontWeight: '600', textAlign: 'center' },
  stateCopy: { fontSize: 12, textAlign: 'center', lineHeight: 17 },
});
