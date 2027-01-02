import React, { useEffect, useRef, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { FormStatus } from './MediaCardFormControls';
import { StatisticsSectionHeading } from './StatisticsRankings';
import { ToolbarMenu } from './StatisticsToolbar';
import { CARD_GAP } from './StatisticsMediaStory';
import {
  TREND_OPTIONS, TREND_SERIES, VIEW_OPTIONS, bucketDailyHours, heatmapModel, hourName, hoursText,
  heatmapColumns, heatmapMonthCount, heatmapUnit, intensity, plural, readingCharts,
  rhythmPeak, selectActivityCharts, shortDate, spacedCaptions, trendModel,
} from './statisticsActivityData';

// The Statistics activity row: one trend card (1/3) beside one overview card
// (2/3), each switched by its own dropdown. Props only; the owner saves the
// chosen options.

// Between stacked sections; side by side the cards sit as close as media cards.
const GAP = 22;
const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const LEVEL_OPACITY = [0.75, 0.3, 0.52, 0.76, 1];
const TINTS = { month: ['link', '#3546a3'], weekday: ['ratingStar', '#805600'], time: ['streak', '#a52a5a'] };

const tintFor = (palette, [token, light]) => (palette.light && light) || palette[token] || palette.link;

// Children must not take the pointer, so positions are relative to this view.
function HitGrid({ width, height, onPick, label, children }) {
  return <View accessible accessibilityRole="image" accessibilityLabel={label} style={{ width, height }}
    onStartShouldSetResponder={() => true}
    onResponderRelease={event => onPick(event.nativeEvent.locationX, event.nativeEvent.locationY)}
    onPointerMove={event => {
      const { offsetX, offsetY, pointerType } = event.nativeEvent;
      if (pointerType === 'mouse' && offsetX != null) onPick(offsetX, offsetY);
    }}
    onPointerLeave={event => { if (event.nativeEvent.pointerType === 'mouse') onPick(null, null); }}>
    <View pointerEvents="none">{children}</View>
  </View>;
}

export function Insight({ headline, sentence, color, palette, large, testID }) {
  return <View style={styles.insight}>
    <Text testID={testID} numberOfLines={1} adjustsFontSizeToFit
      style={[large ? styles.headlineLarge : styles.headline, { color }]}>{headline}</Text>
    <Text style={[styles.sentence, { color: palette.textSecondary }]}>{sentence}</Text>
  </View>;
}

function Empty({ palette, text = 'Nothing logged in this period.' }) {
  return <View style={styles.empty}><FormStatus message={text} palette={palette} /></View>;
}

function Scale({ color, palette, unit }) {
  return <View style={styles.scale}>
    <Text style={[styles.axis, { color: palette.textMuted }]}>Fewer</Text>
    {LEVEL_OPACITY.map((opacity, level) => <View key={level}
      style={[styles.swatch, { opacity, backgroundColor: level ? color : palette.surfaceStrong }]} />)}
    <Text style={[styles.axis, { color: palette.textMuted }]}>More {unit}</Text>
  </View>;
}

// Beside the overview the bars give up height so that card sets the row's;
// stacked, nothing is beside them and they keep a comfortable chart.
// Shared by activity trends and rating distribution. The caller owns the
// selection and the text alternative; bars retain the activity chart geometry.
// A bar may name its own color and the lines written under its label; `solid`
// keeps every colored bar at full strength when the colors carry the meaning.
// A bar's `behind` value draws a second distribution as faded bars of the same size behind the
// full-strength ones, which then never fade, so the two cannot be confused.
export const BAR_FADED = 0.3;
export function TrendBars({ bars, leader, active, onPick, color, palette, paired, keepLeader = false, minSlotWidth = 0, labelEvery = 1, hoverOnMove = false, solid = false, labelWidth = 48, testID = 'stats-activity-bar' }) {
  const [{ width, height }, setSize] = useState({ width: 0, height: 0 });
  const [containerWidth, setContainerWidth] = useState(0);
  const scroll = useRef(null);
  const plotWidth = Math.max(minSlotWidth ? containerWidth : width, bars.length * minSlotWidth);
  const slot = bars.length ? plotWidth / bars.length : 0;
  const peak = Math.max(0, ...bars.map(bar => Math.max(bar.value, bar.behind || 0))) || 1;
  const layered = bars.some(bar => bar.behind != null);
  const labelsEvery = typeof labelEvery === 'function' ? labelEvery(slot) : labelEvery;
  const lines = Math.max(0, ...bars.map(bar => bar.lines?.length || 0));
  // A newly opened sheet can appear underneath a stationary web pointer.
  // Wait for movement there so the leading rating remains the default.
  const chart = <View style={[styles.trendChart, minSlotWidth ? { width: plotWidth } : null]}>
      {/* Bars wait for a measured size and use exact heights: with percentage
          heights iOS drew the last bar out of place on a closed iPhone Duo. */}
      <View style={[styles.trendPlot, paired && styles.trendPlotPaired]} onLayout={event => {
        const { layout } = event.nativeEvent;
        setSize({ width: layout.width, height: layout.height });
      }}>
        {/* Out of flow, so bars sized for a taller row never hold it tall. */}
        <View style={styles.trendBars}>
          {height > 0 && bars.map((bar, index) => <Pressable key={bar.name} testID={testID}
          accessibilityRole="button" accessibilityLabel={bar.accessibilityLabel || `${bar.name}, ${hoursText(bar.value)}`}
          onPress={() => onPick(current => (current === index ? null : index))}
          onHoverIn={hoverOnMove ? undefined : () => onPick(index)}
          onPointerMove={hoverOnMove ? event => { if (event.nativeEvent.pointerType === 'mouse') onPick(index); } : undefined}
          onHoverOut={() => onPick(null)} style={styles.trendSlot}>
          {bar.behind > 0 ? <View testID={`${testID}-behind`} style={[styles.trendBar, styles.trendBehind, {
            height: Math.max(3, Math.round((bar.behind / peak) * height)), backgroundColor: color, opacity: BAR_FADED }]} /> : null}
          <View testID={`${testID}-fill`} style={[styles.trendBar, {
            height: bar.value > 0 ? Math.max(3, Math.round((bar.value / peak) * height)) : 3,
            backgroundColor: bar.value > 0 ? bar.color || color : palette.surfaceStrong,
            opacity: (layered && bar.value > 0) || (solid && active == null) || index === (active ?? leader) || (keepLeader && index === leader)
              ? 1 : bar.value > 0 ? BAR_FADED : 0.6,
          }]} />
        </Pressable>)}
        </View>
      </View>
      <View style={[styles.trendLabels, lines ? { height: 20 + lines * 15 } : null]}>
        {slot ? bars.map((bar, index) => bar.short && index % labelsEvery === 0 ? <View key={bar.name}
          style={[styles.trendColumn, { width: labelWidth, left: (index + 0.5) * slot - labelWidth / 2 }]}>
          <Text testID="stats-activity-bar-label" numberOfLines={1} style={[styles.trendText, {
            color: index === (active ?? leader) || (keepLeader && index === leader) ? palette.text : palette.textMuted,
          }]}>{bar.short}</Text>
          {bar.lines?.map((line, row) => <Text key={row} numberOfLines={1} style={[styles.trendText,
            row ? { color: palette.textMuted } : [styles.trendValue, { color: palette.text }]]}>{line}</Text>)}
        </View> : null) : null}
      </View>
  </View>;
  return minSlotWidth ? <View onLayout={event => setContainerWidth(event.nativeEvent.layout.width)}>
    <ScrollView ref={scroll} horizontal showsHorizontalScrollIndicator={plotWidth > containerWidth}
      onContentSizeChange={() => {
        if (containerWidth && plotWidth > containerWidth) scroll.current?.scrollTo({
          x: Math.max(0, Math.min(plotWidth - containerWidth, (leader + 0.5) * plotWidth / bars.length - containerWidth / 2)),
          animated: false,
        });
      }}>{chart}</ScrollView>
  </View> : chart;
}

function TrendCard({ kind, series, paired, palette }) {
  const [active, setActive] = useState(null);
  useEffect(() => setActive(null), [kind, series]);
  const model = trendModel(kind, series);
  if (model.leader === -1) return <Empty palette={palette} />;
  const color = tintFor(palette, TINTS[kind]);
  const picked = model.bars[active];
  return <View style={styles.body}>
    <Insight large headline={model.headline} color={color} palette={palette}
      sentence={picked ? `${picked.name}: ${picked.value > 0 ? hoursText(picked.value) : 'nothing logged'}.` : model.sentence} />
    <TrendBars bars={model.bars} leader={model.leader} active={active} onPick={setActive} color={color}
      palette={palette} paired={paired} keepLeader labelEvery={slot => kind === 'time' ? 1 : slot > 0 && slot < 30 ? 2 : 1} />
  </View>;
}

const HOURS = 24;
const HOUR_TICKS = [0, 6, 12, 18];
const CELL_MAX = 30;

// The one grid both calendars use: square cells in columns, a caption axis
// underneath and no row labels, so the squares get the full width. Tapping a
// square is how it is named.
function SquareGrid({ columns, size, captions, captionWidth, color, picked, palette, onPick, label, testID }) {
  const rows = Math.max(0, ...columns.map(column => column.length));
  const gap = size > 16 ? 3 : 2;
  const width = columns.length * size;
  const pick = (x, y) => {
    if (x == null) return onPick(null);
    const column = Math.max(0, Math.min(columns.length - 1, Math.floor(x / size)));
    const row = Math.max(0, Math.min(rows - 1, Math.floor(y / size)));
    const cell = columns[column]?.[row];
    return onPick(cell && !cell.future ? { column, row, cell } : null);
  };
  return <View testID={testID} style={styles.gridArea}>
    <View style={{ width }}>
      <HitGrid width={width} height={rows * size} onPick={pick} label={label}>
        <View style={styles.row}>
          {columns.map((column, x) => <View key={x}>
            {column.map((cell, y) => <View key={y} style={{ width: size, height: size, padding: gap / 2 }}>
              <View style={[styles.fill, styles.cell, {
                backgroundColor: cell.future ? 'transparent' : cell.level ? color : palette.surfaceStrong,
                opacity: LEVEL_OPACITY[Math.min(4, cell.level || 0)],
                borderWidth: picked && picked.column === x && picked.row === y ? 1.5 : 0,
                borderColor: palette.text,
              }]} />
            </View>)}
          </View>)}
        </View>
      </HitGrid>
      <View style={styles.gridAxis}>
        {captions.map(caption => <Text key={caption.index} numberOfLines={1}
          style={[styles.axis, styles.gridCaption, { width: captionWidth, left: caption.index * size, color: palette.textMuted }]}>{caption.label}</Text>)}
      </View>
    </View>
  </View>;
}

// One week, always 24 squares across.
function RhythmChart({ chart, width, palette }) {
  const [picked, setPicked] = useState(null);
  const matrix = chart?.matrix || [];
  const peak = rhythmPeak(matrix);
  if (!peak.count) return <Empty palette={palette} />;
  const color = tintFor(palette, ['link', '#3546a3']);
  const size = width / HOURS;
  const columns = Array.from({ length: HOURS }, (_, hour) => matrix.map(counts => (
    { count: counts[hour], level: intensity(counts[hour], peak.count) })));
  const sentence = picked
    ? `${DAYS[picked.row]} at ${hourName(picked.column)}: ${plural(picked.cell.count || 0, 'play')}.`
    : `Your liveliest slot, with ${plural(peak.count, 'play')}. Tap any square.`;
  return <View style={styles.body}>
    <Insight headline={`${DAYS[peak.day]}s at ${hourName(peak.hour)}`} sentence={sentence} color={color} palette={palette} />
    <SquareGrid columns={columns} size={size} color={color} picked={picked} palette={palette} onPick={setPicked}
      captions={HOUR_TICKS.map(tick => ({ index: tick, label: hourName(tick) }))} captionWidth={44}
      label={`Plays by weekday and hour, Monday to Sunday. Busiest: ${DAYS[peak.day]} at ${hourName(peak.hour)}.`} />
    <Scale color={color} palette={palette} unit="plays" />
  </View>;
}

function heatmapWhen(key, unit) {
  if (unit === 'month') return shortDate(`${key}-01`, { month: 'long', year: 'numeric' });
  const day = shortDate(key, { ...(unit === 'day' ? { weekday: 'short' } : {}), month: 'short', day: 'numeric', year: 'numeric' });
  return unit === 'week' ? `Week of ${day}` : day;
}

function HeatmapChart({ chart, width, unit, palette }) {
  const [picked, setPicked] = useState(null);
  useEffect(() => setPicked(null), [chart, unit]);
  const model = heatmapModel(chart);
  if (!model.activities) return <Empty palette={palette} />;
  const color = tintFor(palette, ['success', '#087253']);
  const { columns, captions } = heatmapColumns(chart, unit);
  const size = Math.min(CELL_MAX, width / columns.length);
  const captionWidth = unit === 'month' ? 16 : 44;
  const sentence = picked
    ? `${heatmapWhen(picked.cell.key, unit)}: ${plural(picked.cell.count, 'activity', 'activities')}.`
    : `${plural(model.activities, 'activity', 'activities')} logged in this period. Tap any square.`;
  return <View style={styles.body}>
    <Insight headline={plural(model.activeDays, 'active day')} sentence={sentence} color={color} palette={palette} />
    <SquareGrid testID="stats-activity-heatmap" columns={columns} size={size} color={color} picked={picked} palette={palette}
      onPick={setPicked} captions={spacedCaptions(captions, size, unit === 'month' ? 9 : 36)} captionWidth={captionWidth}
      label={`Calendar of activity, one square per ${unit}: ${plural(model.activeDays, 'active day')}.`} />
    <Scale color={color} palette={palette} unit="activity" />
  </View>;
}

const BAR_HEIGHT = 190;

// Stacked bars over the range. `format` names an amount: hours by default,
// pages, chapters or issues for reading.
function MediaHoursChart({ daily, selectedTypes, palette, format = hoursText, single = false, testID = 'stats-activity-hours-bar' }) {
  const [width, setWidth] = useState(0);
  const [active, setActive] = useState(null);
  useEffect(() => setActive(null), [daily, selectedTypes]);
  const model = bucketDailyHours(daily, selectedTypes);
  if (!model.total) return <Empty palette={palette} />;
  const leading = model.series.reduce((best, item) => (item.total > best.total ? item : best), model.series[0]);
  const picked = model.buckets[active];
  const sentence = picked
    ? `${picked.name}: ${picked.total > 0 ? model.series.map((item, index) => picked.values[index] > 0
      ? `${item.label} ${format(picked.values[index])}` : '').filter(Boolean).join(', ') : 'nothing logged'}.`
    : single ? `${leading.label}: tap any bar.` : `${leading.label} leads with ${format(leading.total)}.`;
  const slot = width / model.buckets.length;
  const every = slot > 0 ? Math.max(1, Math.ceil(52 / slot)) : 1;
  const unit = { day: 'Each bar is a day.', week: 'Each bar is a week.', month: 'Each bar is a month.', year: 'Each bar is a year.' }[model.unit];
  return <View style={styles.body}>
    <Insight headline={format(model.total)} sentence={sentence} color={tintFor(palette, ['link', '#3546a3'])} palette={palette} />
    <View onLayout={event => setWidth(event.nativeEvent.layout.width)}>
      <Text style={[styles.axis, { color: palette.textMuted }]}>{unit} Tallest: {format(model.peak)}.</Text>
      <View style={[styles.hoursBars, { height: BAR_HEIGHT, borderColor: palette.border }]}>
        {model.buckets.map((bucket, index) => <Pressable key={bucket.key} testID={testID}
          accessibilityRole="button" accessibilityLabel={`${bucket.name}, ${format(bucket.total)}`}
          onPress={() => setActive(current => (current === index ? null : index))}
          onHoverIn={() => setActive(index)} onHoverOut={() => setActive(null)}
          style={[styles.hoursSlot, { height: BAR_HEIGHT, paddingHorizontal: slot > 14 ? 2 : 0.5 }]}>
          <View style={[styles.hoursStack, {
            height: (bucket.total / model.peak) * BAR_HEIGHT,
            opacity: active == null || active === index ? 1 : 0.4,
          }]}>
            {model.series.map((item, series) => bucket.values[series] > 0 ? <View key={item.key}
              style={{ flexGrow: bucket.values[series], flexBasis: 0, backgroundColor: item.color }} /> : null)}
          </View>
        </Pressable>)}
      </View>
      <View style={styles.trendLabels}>
        {slot ? model.buckets.map((bucket, index) => index % every === 0 ? <Text key={bucket.key} numberOfLines={1}
          style={[styles.trendLabel, { left: Math.max(0, (index + 0.5) * slot - 24), color: palette.textMuted }]}>{bucket.short}</Text> : null) : null}
      </View>
    </View>
    {single ? null : <View style={styles.legend}>
      {model.series.map(item => <View key={item.key} style={styles.legendItem}>
        <View style={[styles.dot, { backgroundColor: item.color }]} />
        <Text style={[styles.legendText, { color: palette.textSecondary }]}>{item.label}</Text>
        <Text style={[styles.legendText, { color: palette.textMuted }]}>{format(item.total)}</Text>
      </View>)}
    </View>}
  </View>;
}

// One chart per unit: pages, chapters and issues do not add up.
function ReadingCharts({ daily, selectedTypes, palette }) {
  const charts = readingCharts(daily, selectedTypes);
  if (!charts.length) return <Empty palette={palette} text="No reading logged in this period." />;
  return charts.map(chart => <MediaHoursChart key={chart.unit} single testID="stats-activity-reading-bar"
    daily={chart.daily} selectedTypes={selectedTypes} palette={palette}
    format={value => plural(value, chart.unit)} />);
}

// The third-width column has no room beside its title for "Most Active Month";
// the menu lists the full names and the trigger shows the short one.
const TREND_SHORT = { month: 'Month', weekday: 'Day', time: 'Time' };

const VIEW_COPY = {
  rhythm: 'Plays by weekday and hour.',
  media_types: 'Hours split by media type.',
  reading: 'What you read over time.',
};

export function StatisticsActivity({ activity, selectedTypes = [], palette, Menu = ToolbarMenu, onPreference }) {
  const [width, setWidth] = useState(0);
  const [overviewWidth, setOverviewWidth] = useState(0);
  const [trend, setTrend] = useState(activity?.selected?.trend || 'month');
  const [view, setView] = useState(activity?.selected?.view || 'heatmap');
  useEffect(() => { if (activity?.selected?.trend) setTrend(activity.selected.trend); }, [activity?.selected?.trend]);
  useEffect(() => { if (activity?.selected?.view) setView(activity.selected.view); }, [activity?.selected?.view]);
  // The daily series behind "Hours by Media Type" and "Reading Progress" are
  // read when one of those views is shown; Expo sends them with the model and has no loader.
  const requestDaily = activity?.requestDailyHours;
  useEffect(() => {
    if ((view === 'media_types' || view === 'reading') && activity?.dailyDeferred) requestDaily?.();
  }, [view, activity?.dailyDeferred, requestDaily]);
  if (!activity) return null;

  const charts = selectActivityCharts(activity, selectedTypes);
  const paired = width >= 840;
  const unit = heatmapUnit(overviewWidth, charts.heatmap?.weeks?.length || 0, heatmapMonthCount(charts.heatmap));
  // Exact widths: iOS does not keep flex shares at one third and two thirds.
  // flexShrink keeps both cards on screen while a fold or rotation is measured.
  const column = share => (paired ? { width: Math.floor((width - CARD_GAP) * share / 3), flexShrink: 1 } : null);
  const menu = (id, title, options, value, change, key, short = options) => <Menu id={id} label={short[value]}
    accessibilityLabel={`${title}: ${options[value]}`} compact align="end" closeLabel="Close" palette={palette}
    items={Object.entries(options).map(([option, label]) => ({ value: option, label, checked: option === value,
      onPress: () => { change(option); onPreference?.(key, option); } }))} />;
  const card = [styles.card, { backgroundColor: palette.surface, borderColor: palette.border }];

  return <View testID="stats-activity" onLayout={event => setWidth(event.nativeEvent.layout.width)}
    style={[styles.sections, paired && styles.sideBySide]}>
    <View testID="stats-activity-trends" style={[styles.column, column(1)]}>
      <StatisticsSectionHeading title="Activity Trends" subtitle="Your busiest times."
        icon="calendar" tint={palette.ratingStar} palette={palette}
        menu={menu('activity-trend', 'Activity Trends', TREND_OPTIONS, trend, setTrend, 'statistics_activity_trend', TREND_SHORT)} />
      <View style={card}>
        <TrendCard kind={trend} series={charts[TREND_SERIES[trend]]} paired={paired} palette={palette} />
      </View>
    </View>
    <View testID="stats-activity-overview" style={[styles.column, column(2)]}>
      <StatisticsSectionHeading title="Activity Overview" subtitle={view === 'heatmap' ? `One square per ${unit}.` : VIEW_COPY[view]}
        icon="pulse" tint={palette.link} palette={palette}
        menu={menu('activity-view', 'Activity Overview', VIEW_OPTIONS, view, setView, 'statistics_activity_view')} />
      <View style={card}>
        <View style={styles.body} onLayout={event => setOverviewWidth(event.nativeEvent.layout.width)}>
          {!overviewWidth ? null : view === 'rhythm'
            ? <RhythmChart chart={charts.rhythm} width={overviewWidth} palette={palette} />
            : view === 'heatmap'
              ? <HeatmapChart chart={charts.heatmap} width={overviewWidth} unit={unit} palette={palette} />
              : activity.dailyDeferred && !Object.keys(activity.dailyHours || {}).length
                ? <Text style={{ color: palette.textMuted }}>Loading…</Text>
                : view === 'reading'
                  ? <ReadingCharts daily={activity.dailyHours} selectedTypes={selectedTypes} palette={palette} />
                  : <MediaHoursChart daily={activity.dailyHours} selectedTypes={selectedTypes} palette={palette} />}
        </View>
      </View>
    </View>
  </View>;
}

const styles = StyleSheet.create({
  sections: { gap: GAP, width: '100%' },
  sideBySide: { flexDirection: 'row', gap: CARD_GAP },
  column: { minWidth: 0 },
  row: { flexDirection: 'row' },
  fill: { flex: 1 },
  card: { flexGrow: 1, borderRadius: 16, borderWidth: StyleSheet.hairlineWidth, padding: 16 },
  body: { flexGrow: 1, gap: 14 },
  insight: { gap: 2 },
  headline: { fontSize: 24, lineHeight: 30, fontWeight: '800', letterSpacing: -0.3 },
  headlineLarge: { fontSize: 38, lineHeight: 44, fontWeight: '800', letterSpacing: -0.8 },
  sentence: { fontSize: 13, lineHeight: 18 },
  empty: { flexGrow: 1, minHeight: 200, alignItems: 'center', justifyContent: 'center' },
  axis: { fontSize: 11, lineHeight: 14 },
  trendChart: { flexGrow: 1 },
  trendPlot: { flexGrow: 1, minHeight: 130 },
  trendPlotPaired: { minHeight: 56 },
  trendBars: { position: 'absolute', top: 0, right: 0, bottom: 0, left: 0, flexDirection: 'row', alignItems: 'stretch' },
  trendSlot: { flex: 1, minWidth: 0, justifyContent: 'flex-end', paddingHorizontal: 1.5 },
  trendBar: { width: '100%', borderRadius: 5 },
  // The slot's own side padding, so both bars line up exactly.
  trendBehind: { position: 'absolute', width: 'auto', left: 1.5, right: 1.5, bottom: 0 },
  trendLabels: { height: 20, marginTop: 4 },
  trendLabel: { position: 'absolute', width: 48, textAlign: 'center', fontSize: 11, lineHeight: 14 },
  trendColumn: { position: 'absolute' },
  trendText: { textAlign: 'center', fontSize: 11, lineHeight: 15 },
  trendValue: { fontWeight: '700', fontVariant: ['tabular-nums'] },
  cell: { borderRadius: 3 },
  gridArea: { flexGrow: 1, alignItems: 'center', justifyContent: 'center' },
  gridAxis: { height: 16, marginTop: 4 },
  gridCaption: { position: 'absolute' },
  scale: { flexDirection: 'row', alignItems: 'center', justifyContent: 'flex-end', gap: 4 },
  swatch: { width: 11, height: 11, borderRadius: 3 },
  hoursBars: { flexDirection: 'row', alignItems: 'flex-end', marginTop: 4, borderBottomWidth: 1 },
  hoursSlot: { flex: 1, minWidth: 0, justifyContent: 'flex-end' },
  hoursStack: { flexDirection: 'column-reverse', borderTopLeftRadius: 4, borderTopRightRadius: 4, overflow: 'hidden' },
  legend: { flexDirection: 'row', flexWrap: 'wrap', columnGap: 14, rowGap: 6 },
  legendItem: { flexDirection: 'row', alignItems: 'center', gap: 5 },
  dot: { width: 8, height: 8, borderRadius: 4 },
  legendText: { fontSize: 12, lineHeight: 16 },
});
