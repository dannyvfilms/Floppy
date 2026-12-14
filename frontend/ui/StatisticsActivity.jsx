import React, { useEffect, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { FormStatus } from './MediaCardFormControls';
import { StatisticsSectionHeading } from './StatisticsRankings';
import { ToolbarMenu } from './StatisticsToolbar';
import { CARD_GAP } from './StatisticsMediaStory';
import {
  TREND_OPTIONS, TREND_SERIES, VIEW_OPTIONS, bucketDailyHours, heatmapModel, hourName, hoursText,
  HEAT_BAND_GAP, HEAT_GAP, HEAT_MONTHS, heatmapLayout, heatmapMonths, intensity, plural, rhythmLayout,
  rhythmPeak, selectActivityCharts, shortDate, trendModel,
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

function Insight({ headline, sentence, color, palette, large }) {
  return <View style={styles.insight}>
    <Text numberOfLines={1} adjustsFontSizeToFit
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

function TrendCard({ kind, series, palette }) {
  const [{ width, height }, setSize] = useState({ width: 0, height: 0 });
  const [active, setActive] = useState(null);
  useEffect(() => setActive(null), [kind, series]);
  const model = trendModel(kind, series);
  if (model.leader === -1) return <Empty palette={palette} />;
  const color = tintFor(palette, TINTS[kind]);
  const picked = model.bars[active];
  const slot = model.bars.length ? width / model.bars.length : 0;
  const labelEvery = kind === 'time' ? 1 : slot > 0 && slot < 30 ? 2 : 1;
  return <View style={styles.body}>
    <Insight large headline={model.headline} color={color} palette={palette}
      sentence={picked ? `${picked.name}: ${picked.value > 0 ? hoursText(picked.value) : 'nothing logged'}.` : model.sentence} />
    <View style={styles.trendChart}>
      {/* Bars wait for a measured size and use exact heights: with percentage
          heights iOS drew the last bar out of place on a closed iPhone Duo. */}
      <View style={styles.trendBars} onLayout={event => {
        const { layout } = event.nativeEvent;
        setSize({ width: layout.width, height: layout.height });
      }}>
        {height > 0 && model.bars.map((bar, index) => <Pressable key={bar.name} testID="stats-activity-bar"
          accessibilityRole="button" accessibilityLabel={`${bar.name}, ${hoursText(bar.value)}`}
          onPress={() => setActive(current => (current === index ? null : index))}
          onHoverIn={() => setActive(index)} onHoverOut={() => setActive(null)} style={styles.trendSlot}>
          <View testID="stats-activity-bar-fill" style={[styles.trendBar, {
            height: bar.value > 0 ? Math.max(3, Math.round((bar.value / model.peak) * height)) : 3,
            backgroundColor: bar.value > 0 ? color : palette.surfaceStrong,
            opacity: index === model.leader || index === active ? 1 : bar.value > 0 ? 0.3 : 0.6,
          }]} />
        </Pressable>)}
      </View>
      <View style={styles.trendLabels}>
        {slot ? model.bars.map((bar, index) => bar.short && index % labelEvery === 0 ? <Text key={bar.name}
          testID="stats-activity-bar-label" numberOfLines={1} style={[styles.trendLabel, {
            left: (index + 0.5) * slot - 24,
            color: index === model.leader ? palette.text : palette.textMuted,
          }]}>{bar.short}</Text> : null) : null}
      </View>
    </View>
  </View>;
}

const RHYTHM_DAYS = 36;

function RhythmChart({ chart, width, palette }) {
  const [cell, setCell] = useState(null);
  const matrix = chart?.matrix || [];
  const peak = rhythmPeak(matrix);
  if (!peak.count) return <Empty palette={palette} />;
  const color = tintFor(palette, ['link', '#3546a3']);
  const gridWidth = Math.max(0, width - RHYTHM_DAYS);
  const { hours, column, row, starts, ticks } = rhythmLayout(gridWidth);
  const gap = column > 16 ? 3 : 1.5;
  const pick = start => (x, y) => setCell(x == null ? null : {
    day: Math.max(0, Math.min(6, Math.floor(y / row))),
    hour: start + Math.max(0, Math.min(hours - 1, Math.floor(x / column))),
  });
  const sentence = cell
    ? `${DAYS[cell.day]} at ${hourName(cell.hour)}: ${plural(matrix[cell.day]?.[cell.hour] || 0, 'play')}.`
    : `Your liveliest slot of the week, with ${plural(peak.count, 'play')}.`;
  return <View style={styles.body}>
    <Insight headline={`${DAYS[peak.day]}s at ${hourName(peak.hour)}`} sentence={sentence} color={color} palette={palette} />
    <View style={styles.rhythmBands}>
      {starts.map(start => <View key={start}>
        <View style={styles.row}>
          <View style={{ width: RHYTHM_DAYS }}>
            {DAYS.map(day => <View key={day} style={[styles.rhythmDay, { height: row }]}>
              <Text style={[styles.axis, { color: palette.textMuted }]}>{day.slice(0, 3)}</Text>
            </View>)}
          </View>
          <HitGrid width={gridWidth} height={row * 7} onPick={pick(start)}
            label={`Plays by weekday and hour, ${hourName(start)} to ${hourName((start + hours - 1) % 24)}. Busiest: ${DAYS[peak.day]} at ${hourName(peak.hour)}.`}>
            {matrix.map((counts, day) => <View key={day} style={[styles.row, { height: row }]}>
              {counts.slice(start, start + hours).map((count, index) => {
                const level = intensity(count, peak.count);
                const picked = cell?.day === day && cell?.hour === start + index;
                return <View key={index} style={{ width: column, height: row, padding: gap / 2 }}>
                  <View style={[styles.fill, styles.cell, {
                    backgroundColor: level ? color : palette.surfaceStrong,
                    opacity: LEVEL_OPACITY[level],
                    borderWidth: picked ? 1.5 : 0,
                    borderColor: palette.text,
                  }]} />
                </View>;
              })}
            </View>)}
          </HitGrid>
        </View>
        <View style={[styles.hourAxis, { marginLeft: RHYTHM_DAYS }]}>
          {ticks.map(tick => <Text key={tick}
            style={[styles.axis, styles.hourLabel, { left: tick * column, color: palette.textMuted }]}>{hourName(start + tick)}</Text>)}
        </View>
      </View>)}
    </View>
    <Scale color={color} palette={palette} unit="plays" />
  </View>;
}

const HEAT_DAYS = 34;
const MONTH_LETTERS = ['J', 'F', 'M', 'A', 'M', 'J', 'J', 'A', 'S', 'O', 'N', 'D'];

// One run of weeks: month captions above seven rows of days.
function HeatBand({ weeks, captions, size, color, picked, palette, onPick, label }) {
  const step = size + HEAT_GAP;
  const width = weeks.length * step - HEAT_GAP;
  return <View style={{ width }}>
    <View style={styles.months}>
      {captions.map(caption => <Text key={caption.index} numberOfLines={1}
        style={[styles.axis, styles.month, { left: caption.index * step, color: palette.textMuted }]}>{caption.label}</Text>)}
    </View>
    <HitGrid width={width} height={7 * step - HEAT_GAP} label={label}
      onPick={(x, y) => onPick(x == null ? null : weeks[Math.floor(x / step)]?.days?.[Math.floor(y / step)])}>
      <View style={[styles.row, { gap: HEAT_GAP }]}>
        {weeks.map((week, weekIndex) => <View key={weekIndex} style={{ gap: HEAT_GAP }}>
          {week.days.map((entry, index) => <View key={index} style={[styles.cell, {
            width: size,
            height: size,
            backgroundColor: entry.future ? 'transparent' : entry.level ? color : palette.surfaceStrong,
            opacity: LEVEL_OPACITY[Math.min(4, entry.level || 0)],
            borderWidth: picked && picked.key === entry.key ? 1.5 : 0,
            borderColor: palette.text,
          }]} />)}
        </View>)}
      </View>
    </HitGrid>
  </View>;
}

// Years of history: one square per month, a row per year.
function HeatMonths({ model, width, color, palette, picked, onPick }) {
  const size = Math.max(9, Math.min(30, Math.floor((width + HEAT_GAP) / 12) - HEAT_GAP));
  const step = size + HEAT_GAP;
  const gridWidth = 12 * step - HEAT_GAP;
  return <View>
    <View style={[styles.row, styles.months, { marginLeft: HEAT_DAYS }]}>
      {MONTH_LETTERS.map((letter, index) => <Text key={index}
        style={[styles.axis, styles.monthLetter, { width: step, color: palette.textMuted }]}>{letter}</Text>)}
    </View>
    <View style={styles.row}>
      <View style={[styles.heatDays, styles.heatYears]}>
        {model.years.map(({ year }) => <View key={year} style={{ height: size, justifyContent: 'center' }}>
          <Text style={[styles.axis, { color: palette.textMuted }]}>{year}</Text>
        </View>)}
      </View>
      <HitGrid width={gridWidth} height={model.years.length * step - HEAT_GAP} label="Calendar of activity by month."
        onPick={(x, y) => onPick(x == null ? null : model.years[Math.floor(y / step)]?.months[Math.floor(x / step)])}>
        <View style={{ gap: HEAT_GAP }}>
          {model.years.map(({ year, months }) => <View key={year} style={[styles.row, { gap: HEAT_GAP }]}>
            {months.map(month => {
              const level = intensity(month.count, model.peak);
              return <View key={month.key} style={[styles.cell, {
                width: size,
                height: size,
                backgroundColor: month.future ? 'transparent' : level ? color : palette.surfaceStrong,
                opacity: LEVEL_OPACITY[level],
                borderWidth: picked && picked.key === month.key ? 1.5 : 0,
                borderColor: palette.text,
              }]} />;
            })}
          </View>)}
        </View>
      </HitGrid>
    </View>
  </View>;
}

function HeatmapChart({ chart, width, height, palette }) {
  const [picked, setPicked] = useState(null);
  useEffect(() => setPicked(null), [chart]);
  const model = heatmapModel(chart);
  if (!model.activities) return <Empty palette={palette} />;
  const color = tintFor(palette, ['success', '#087253']);
  const available = Math.max(0, width - HEAT_DAYS);
  const layout = heatmapLayout(available, height, model.weeks.length);
  const step = (layout?.size || 0) + HEAT_GAP;
  const weekdays = chart.weekdayLabels || DAYS;
  const pick = found => setPicked(found && !found.future ? found : null);
  const when = picked && (picked.key.length === 7
    ? shortDate(`${picked.key}-01`, { month: 'long', year: 'numeric' })
    : shortDate(picked.key, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' }));
  const sentence = picked
    ? `${when}: ${plural(picked.count, 'activity', 'activities')}.`
    : `${plural(model.activities, 'activity', 'activities')} logged in this period.`;
  const band = start => <HeatBand weeks={model.weeks.slice(start, start + layout.perBand)} size={layout.size} color={color}
    captions={model.captions.filter(caption => caption.index >= start && caption.index < start + layout.perBand)
      .map(caption => ({ ...caption, index: caption.index - start }))}
    picked={picked} palette={palette} onPick={pick}
    label={`Calendar of activity: ${plural(model.activeDays, 'active day')}.`} />;
  return <View style={styles.body}>
    <Insight headline={plural(model.activeDays, 'active day')} sentence={sentence} color={color} palette={palette} />
    <View testID="stats-activity-heatmap" style={styles.heatArea}>
      <View style={styles.heatRows}>{!layout ? <HeatMonths model={heatmapMonths(chart)} width={available} color={color} palette={palette}
        picked={picked} onPick={pick} /> : Array.from({ length: layout.bands }, (_, index) => <View key={index} style={styles.row}>
        <View style={styles.heatDays}>
          {weekdays.map((label, day) => <View key={label} style={{ height: layout.size, justifyContent: 'center' }}>
            {day % 2 === 0 ? <Text style={[styles.axis, { color: palette.textMuted }]}>{label.slice(0, 3)}</Text> : null}
          </View>)}
        </View>
        {band(index * layout.perBand)}
      </View>)}</View>
    </View>
    <Scale color={color} palette={palette} unit="activity" />
  </View>;
}

function MediaHoursChart({ daily, selectedTypes, barHeight, palette }) {
  const [width, setWidth] = useState(0);
  const [active, setActive] = useState(null);
  useEffect(() => setActive(null), [daily, selectedTypes]);
  const model = bucketDailyHours(daily, selectedTypes);
  if (!model.total) return <Empty palette={palette} />;
  const leading = model.series.reduce((best, item) => (item.total > best.total ? item : best), model.series[0]);
  const picked = model.buckets[active];
  const sentence = picked
    ? `${picked.name}: ${picked.total > 0 ? model.series.map((item, index) => picked.values[index] > 0
      ? `${item.label} ${hoursText(picked.values[index])}` : '').filter(Boolean).join(', ') : 'nothing logged'}.`
    : `${leading.label} leads with ${hoursText(leading.total)}.`;
  const slot = width / model.buckets.length;
  const every = slot > 0 ? Math.max(1, Math.ceil(52 / slot)) : 1;
  const unit = { day: 'Each bar is a day.', week: 'Each bar is a week.', month: 'Each bar is a month.', year: 'Each bar is a year.' }[model.unit];
  return <View style={styles.body}>
    <Insight headline={hoursText(model.total)} sentence={sentence} color={tintFor(palette, ['link', '#3546a3'])} palette={palette} />
    <View onLayout={event => setWidth(event.nativeEvent.layout.width)}>
      <Text style={[styles.axis, { color: palette.textMuted }]}>{unit} Tallest: {hoursText(model.peak)}.</Text>
      <View style={[styles.hoursBars, { height: barHeight, borderColor: palette.border }]}>
        {model.buckets.map((bucket, index) => <Pressable key={bucket.key} testID="stats-activity-hours-bar"
          accessibilityRole="button" accessibilityLabel={`${bucket.name}, ${hoursText(bucket.total)}`}
          onPress={() => setActive(current => (current === index ? null : index))}
          onHoverIn={() => setActive(index)} onHoverOut={() => setActive(null)}
          style={[styles.hoursSlot, { height: barHeight, paddingHorizontal: slot > 14 ? 2 : 0.5 }]}>
          <View style={[styles.hoursStack, {
            height: (bucket.total / model.peak) * barHeight,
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
    <View style={styles.legend}>
      {model.series.map(item => <View key={item.key} style={styles.legendItem}>
        <View style={[styles.dot, { backgroundColor: item.color }]} />
        <Text style={[styles.legendText, { color: palette.textSecondary }]}>{item.label}</Text>
        <Text style={[styles.legendText, { color: palette.textMuted }]}>{hoursText(item.total)}</Text>
      </View>)}
    </View>
  </View>;
}

// The third-width column has no room beside its title for "Most Active Month";
// the menu lists the full names and the trigger shows the short one.
const TREND_SHORT = { month: 'Month', weekday: 'Day', time: 'Time' };

const VIEW_COPY = {
  rhythm: 'Plays by weekday and hour.',
  heatmap: 'One square per day.',
  media_types: 'Hours split by media type.',
};

export function StatisticsActivity({ activity, selectedTypes = [], palette, Menu = ToolbarMenu, onPreference }) {
  const [width, setWidth] = useState(0);
  const [overviewWidth, setOverviewWidth] = useState(0);
  const [trend, setTrend] = useState(activity?.selected?.trend || 'month');
  const [view, setView] = useState(activity?.selected?.view || 'heatmap');
  useEffect(() => { if (activity?.selected?.trend) setTrend(activity.selected.trend); }, [activity?.selected?.trend]);
  useEffect(() => { if (activity?.selected?.view) setView(activity.selected.view); }, [activity?.selected?.view]);
  if (!activity) return null;

  const charts = selectActivityCharts(activity, selectedTypes);
  const paired = width >= 840;
  const heatHeight = paired ? 400 : 430;
  const byMonth = overviewWidth > 0 && !heatmapLayout(overviewWidth - HEAT_DAYS, heatHeight,
    charts.heatmap?.weeks?.length || 0);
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
        <TrendCard kind={trend} series={charts[TREND_SERIES[trend]]} palette={palette} />
      </View>
    </View>
    <View testID="stats-activity-overview" style={[styles.column, column(2)]}>
      <StatisticsSectionHeading title="Activity Overview" subtitle={view === 'heatmap' && byMonth ? 'One square per month.' : VIEW_COPY[view]}
        icon="pulse" tint={palette.link} palette={palette}
        menu={menu('activity-view', 'Activity Overview', VIEW_OPTIONS, view, setView, 'statistics_activity_view')} />
      <View style={card}>
        <View style={styles.body} onLayout={event => setOverviewWidth(event.nativeEvent.layout.width)}>
          {!overviewWidth ? null : view === 'rhythm'
            ? <RhythmChart chart={charts.rhythm} width={overviewWidth} palette={palette} />
            : view === 'heatmap'
              ? <HeatmapChart chart={charts.heatmap} width={overviewWidth} height={heatHeight} palette={palette} />
              : <MediaHoursChart barHeight={paired ? 300 : 200} daily={activity.dailyHours} selectedTypes={selectedTypes} palette={palette} />}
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
  card: { flexGrow: 1, minHeight: 320, borderRadius: 16, borderWidth: StyleSheet.hairlineWidth, padding: 16 },
  body: { flexGrow: 1, gap: 14 },
  insight: { gap: 2 },
  headline: { fontSize: 24, lineHeight: 30, fontWeight: '800', letterSpacing: -0.3 },
  headlineLarge: { fontSize: 38, lineHeight: 44, fontWeight: '800', letterSpacing: -0.8 },
  sentence: { fontSize: 13, lineHeight: 18 },
  empty: { flexGrow: 1, alignItems: 'center', justifyContent: 'center' },
  axis: { fontSize: 11, lineHeight: 14 },
  trendChart: { flexGrow: 1, minHeight: 170 },
  trendBars: { flex: 1, flexDirection: 'row', alignItems: 'stretch' },
  trendSlot: { flex: 1, minWidth: 0, justifyContent: 'flex-end', paddingHorizontal: 1.5 },
  trendBar: { width: '100%', borderRadius: 5 },
  trendLabels: { height: 20, marginTop: 4 },
  trendLabel: { position: 'absolute', width: 48, textAlign: 'center', fontSize: 11, lineHeight: 14 },
  cell: { borderRadius: 4 },
  rhythmBands: { gap: 10 },
  rhythmDay: { justifyContent: 'center' },
  hourAxis: { height: 16, marginTop: 4 },
  hourLabel: { position: 'absolute' },
  scale: { flexDirection: 'row', alignItems: 'center', justifyContent: 'flex-end', gap: 4 },
  swatch: { width: 11, height: 11, borderRadius: 3 },
  heatArea: { flexGrow: 1, alignItems: 'center', justifyContent: 'center' },
  heatRows: { alignItems: 'flex-start', gap: HEAT_BAND_GAP },
  heatYears: { paddingTop: 0 },
  monthLetter: { textAlign: 'center' },
  heatDays: { width: HEAT_DAYS, gap: HEAT_GAP, paddingTop: HEAT_MONTHS },
  months: { height: HEAT_MONTHS },
  month: { position: 'absolute', top: 0, width: 44 },
  hoursBars: { flexDirection: 'row', alignItems: 'flex-end', marginTop: 4, borderBottomWidth: 1 },
  hoursSlot: { flex: 1, minWidth: 0, justifyContent: 'flex-end' },
  hoursStack: { flexDirection: 'column-reverse', borderTopLeftRadius: 4, borderTopRightRadius: 4, overflow: 'hidden' },
  legend: { flexDirection: 'row', flexWrap: 'wrap', columnGap: 14, rowGap: 6 },
  legendItem: { flexDirection: 'row', alignItems: 'center', gap: 5 },
  dot: { width: 8, height: 8, borderRadius: 4 },
  legendText: { fontSize: 12, lineHeight: 16 },
});
