import { uiCount, uiLabels, uiMessage, uiText } from './uiText';
import React, { useEffect, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Button } from './Button';
import { textRoles } from './textRoles';
import { actionIcons } from './actionIcons';
import { BreakdownRow, GroupHeading, BreakdownCard, RowGroup, GroupedRow } from './GroupedRows';
import { InterestSection, interestModeKeys, RankedRows, StatisticsSectionHeading, TYPE_ICONS } from './StatisticsRankings';
import { Insight, TrendBars } from './StatisticsActivity';
import {
  activityInsight,
  dailyActivityMetric,
  formatRating,
  ratingInsight,
  statusInsight,
  streakInsight,
} from './statisticsInsights.mjs';

// The sheet presenter draws the header, so the screen state it needs (title and Back) comes from
// these pure helpers rather than from inside the body.
export { initialStreakKind, streakDrilldown } from './statisticsInsights.mjs';

export const INSIGHT_TITLES = uiLabels({
  activity: 'Average Daily Activity',
  rating: 'Average Rating',
  status: 'Completion',
  streak: 'Streaks',
});

const titleCount = value => uiCount('%(count)s title', '%(count)s titles', value);
const ratedCount = value => uiCount('%(count)s rated title', '%(count)s rated titles', value);
const sum = rows => rows.reduce((total, row) => total + (Number(row) || 0), 0);

function Headline({ value, caption, palette }) {
  return <View>
    <Text testID="stats-insight-value" style={[styles.value, { color: palette.link }]}>{value}</Text>
    <Text style={[styles.caption, { color: palette.textMuted }]}>{caption}</Text>
  </View>;
}

function Section({ title, palette, variant, children }) {
  return <View style={styles.section}>
    <GroupHeading title={title} palette={palette} variant={variant} />
    {children}
  </View>;
}

// One section's Collection Summary card: what it adds up to, and the rows behind it.
function Card({ rows, palette, variant, ...card }) {
  return <BreakdownCard palette={palette} variant={variant} {...card}>
    {rows.map(row => row.divider ? <View key={row.key} style={[styles.divider, { backgroundColor: palette.border }]} />
      : <BreakdownRow key={row.key} label={row.label} value={row.value} swatch={row.swatch} icon={row.icon} palette={palette}
        onPress={row.onPress} accessibilityLabel={row.accessibilityLabel}
        accessibilityRole={row.accessibilityRole} testID={row.testID} />)}
  </BreakdownCard>;
}

// The daily mix drawn like Rating Distribution: a readout, then one column per
// media type in its own color with its time and share written under it.
function ActivityComposition({ model, palette }) {
  const [active, setActive] = useState(null);
  useEffect(() => setActive(null), [model.daily, model.mix.length]);
  const color = palette.light ? '#3546a3' : palette.link;
  const [leader] = model.mix;
  const picked = model.mix[active ?? 0];
  const days = uiCount('%(count)s day', '%(count)s days', model.rangeDays);
  const sentence = !picked ? uiText('Nothing logged in this period.')
    : model.mix.length === 1 ? uiMessage('%(value_1)s only: %(value_2)s over %(value_3)s.', picked.label, picked.tracked, days)
      : active === null ? uiMessage('%(value_1)s leads with %(value_2)s a day.', leader.label, leader.daily)
        : uiMessage('%(value_1)s: %(value_2)s a day, %(value_3)s of your time.', picked.label, picked.daily, picked.share);
  return <View testID="stats-activity-composition" style={styles.section}>
    <StatisticsSectionHeading title={uiText("Daily Mix")} subtitle={uiMessage('Average over %(value_1)s, quiet days included.', days)}
      icon="pulse" tint={color} palette={palette} />
    <Insight large testID="stats-insight-value" headline={uiMessage('%(value_1)s a day', model.daily)} sentence={sentence}
      color={color} palette={palette} />
    {model.mix.length > 1 ? <TrendBars solid hoverOnMove color={color} palette={palette} leader={0}
      active={active} onPick={setActive} minSlotWidth={68} labelWidth={68} testID="stats-activity-mix-bar"
      bars={model.mix.map(type => ({
        name: type.kind, short: type.label, value: type.minutes, color: type.color,
        lines: [type.daily, type.share],
        accessibilityLabel: uiMessage('%(value_1)s: %(value_2)s per day, %(value_3)s of tracked time', type.label, type.daily, type.share),
      }))} /> : null}
  </View>;
}

// Supporting figures as one grouped card: too many to read as tiles (C-STATS).
function Figures({ figures, palette, variant }) {
  if (!figures.length) return null;
  return <View style={styles.section}>
    <StatisticsSectionHeading title={uiText("Habits")} subtitle={uiText("How you spend that time.")} icon="layers"
      tint={palette.link} palette={palette} />
    <RowGroup testID="stats-activity-figures" palette={palette} variant={variant}>
      {figures.map(figure => <GroupedRow key={figure.key} icon={actionIcons[figure.icon]} label={figure.label}
        value={figure.value} palette={palette} />)}
    </RowGroup>
  </View>;
}

function Years({ years, palette }) {
  const [active, setActive] = useState(null);
  useEffect(() => setActive(null), [years.rows.length]);
  const color = palette.light ? '#3546a3' : palette.link;
  const rows = [...years.rows].reverse();
  const unit = years.columns[0].toLowerCase();
  const bars = rows.map(row => ({
    name: row.label, short: row.label, value: row.counts[0],
    lines: [row.values[0], ...(years.columns[1] ? [uiMessage('%(value_1)s finished', row.values[1])] : [])],
    accessibilityLabel: `${row.label}: ${row.values.map((value, index) => `${value} ${years.columns[index].toLowerCase()}`).join(', ')}`,
  }));
  return <View style={styles.section}>
    <StatisticsSectionHeading title={uiText("By Year")} subtitle={uiMessage('%(value_1)s in each calendar year.', years.columns[0])}
      icon="calendar" tint={color} palette={palette} />
    <TrendBars bars={bars} color={color} palette={palette} leader={bars.length - 1} active={active} onPick={setActive}
      hoverOnMove minSlotWidth={72} labelWidth={72} testID="stats-activity-year-bar" />
    <Text style={[textRoles.meta, { color: palette.textMuted }]}>
      {uiMessage('%(value_1)s %(value_2)s in %(value_3)s.', bars[active ?? bars.length - 1].lines[0], unit, bars[active ?? bars.length - 1].name)}
    </Text>
  </View>;
}

function Activity({ model: source, palette, variant, Menu, detail, onDetail, onSelectHighlight }) {
  const [mode, setMode] = useState('genres');
  const selected = source.mediaTypes?.selected || [];
  const insights = source.insights;
  const summary = source.summary || {};
  const rangeDays = source.rangeDays;
  const model = activityInsight(insights, selected, { totalMinutes: summary.totalMinutes, rangeDays });
  const kinds = (source.rankings?.available || []).filter(kind => !selected.length || selected.includes(kind));
  const hasInterests = interestModeKeys(source.rankings, kinds, false).length > 0;
  const metric = row => dailyActivityMetric(row, rangeDays, summary.totalMinutes, insights?.durationFormat);
  const single = selected.length === 1;
  if (detail) return <View testID="stats-activity-detail" style={styles.body}>
    <Insight large testID="stats-insight-value" headline={uiMessage('%(value_1)s a day', metric(detail).metricLabel)}
      sentence={uiMessage('%(value_1)s of your tracked time.', metric(detail).dailyShare)}
      color={palette.light ? '#3546a3' : palette.link} palette={palette} />
    <View>
      <StatisticsSectionHeading title={uiText("Contributing Content")} subtitle={uiText("Average daily contribution to this interest.")}
        icon="layers" tint={palette.link} palette={palette} />
      <RankedRows rows={detail.rows.map(metric)} palette={palette} narrow limit={false}
        testID="stats-activity-contributors" canOpen={row => Boolean(row.href)} onSelect={onSelectHighlight}
        supportingText={row => uiMessage('%(value_1)s of tracked time', row.dailyShare)} />
    </View>
    {detail.count > detail.rows.length ? <Text style={[textRoles.meta, { color: palette.textMuted }]}>
      {uiMessage('Showing %(value_1)s of %(value_2)s contributing titles.', detail.rows.length.toLocaleString(), detail.count.toLocaleString())}
    </Text> : null}
  </View>;
  return <View style={styles.body}>
    <ActivityComposition model={model} palette={palette} />
    {hasInterests ? <InterestSection data={source.rankings} kinds={kinds} mode={mode} onMode={setMode}
      palette={palette} Menu={Menu} narrow denominator={summary.totalMinutes} dailyDays={rangeDays || 0}
      durationFormat={insights?.durationFormat} onSelect={onDetail} /> :
      <Text style={[textRoles.secondary, { color: palette.textMuted }]}>{uiText('No interest data in this period.')}</Text>}
    <Figures figures={model.figures} palette={palette} variant={variant} />
    {model.years ? <Years years={model.years} palette={palette} /> : null}
    {single && selected[0] === 'podcast' && model.longest.length ? <View style={styles.section}>
      <StatisticsSectionHeading title={uiText("Longest Episodes")} subtitle={uiText("Your longest podcast listens.")}
        icon="trophy" tint={palette.ratingStar} palette={palette} />
      <RankedRows narrow limit={false} palette={palette} testID="stats-activity-longest" canOpen={() => false}
        supportingText={() => ''} rows={model.longest.map((row, index) => ({
          key: `${index}:${row.title}`, title: row.title, kind: 'podcast', typeLabel: row.show || uiText('Podcast'),
          metricLabel: row.duration, metricWide: true,
        }))} />
    </View> : null}
  </View>;
}

function Rating({ model, palette, Menu, detail, onDetail, onSelectHighlight }) {
  const selected = model.mediaTypes?.selected || [];
  const [mode, setMode] = useState('mediaTypes');
  const [active, setActive] = useState(null);
  useEffect(() => setActive(null), [model.insights, selected]);
  const insight = ratingInsight(model.insights, selected);
  const color = palette.light ? '#805600' : palette.ratingStar;
  const scale = insight.scaleMax;
  const bars = insight.bars.map(bar => {
    const name = formatRating(bar.value, 2);
    return { name, short: name, value: bar.count,
      accessibilityLabel: uiMessage('%(value_1)s out of %(value_2)s, %(value_3)s', name, scale, titleCount(bar.count)) };
  });
  const leader = bars.reduce((best, bar, index) => bar.value > (bars[best]?.value || 0) ? index : best, 0);
  const picked = bars[active ?? leader];
  const share = picked && insight.scored ? picked.value / insight.scored * 100 : 0;
  if (detail) return <View testID="stats-rating-detail" style={styles.body}>
    <Text style={[styles.value, { color }]}>{formatRating(detail.average)} / {scale}</Text>
    <Text style={[styles.caption, { color: palette.textMuted }]}>
      {uiText('Average personal rating')} · {ratedCount(detail.count)}
    </Text>
    <StatisticsSectionHeading title={uiText('Contributing titles')} subtitle={uiText('Highest personal rating first.')} palette={palette} />
    <RankedRows rows={detail.rows.map(row => ({ ...row, scoreLabel: `${formatRating(row.score, 2)}/${scale}` }))}
      palette={palette} metricColor={color} narrow limit={false} testID="stats-rating-contributors"
      canOpen={row => Boolean(row.href)} onSelect={onSelectHighlight} />
    {detail.count > detail.rows.length ? <Text style={[styles.caption, { color: palette.textMuted }]}>
      {uiMessage('Showing the highest rated %(value_1)s of %(value_2)s titles.', detail.rows.length.toLocaleString(), detail.count.toLocaleString())}
    </Text> : null}
  </View>;
  const kinds = (model.rankings?.available || []).filter(kind => !selected.length || selected.includes(kind));
  return <View testID="stats-insight-rating" style={styles.body}>
    <View style={styles.section}>
      <StatisticsSectionHeading title={uiText('Rating Distribution')} subtitle={uiText('Number of titles at each personal rating.')}
        icon="star" tint={color} palette={palette} />
      {insight.scored && picked ? <>
        <Text accessibilityLiveRegion="polite" style={[styles.caption, { color: palette.textSecondary }]}>
          {picked.name} / {scale}: {titleCount(picked.value)} ({formatRating(share)}%)
        </Text>
        <TrendBars bars={bars} leader={leader} active={active} onPick={setActive} color={color} palette={palette}
          minSlotWidth={24} labelEvery={slot => slot < 40 ? 2 : 1} hoverOnMove testID="stats-rating-bar" />
      </> : <Text style={[styles.caption, { color: palette.textMuted }]}>
        {insight.scored ? uiText('Rating distribution is updating.') : uiText('No rated titles in this period.')}
      </Text>}
    </View>
    <InterestSection data={model.rankings} kinds={kinds} mode={mode} onMode={setMode} palette={palette}
      Menu={Menu} rating narrow onSelect={onDetail} />
  </View>;
}

function Status({ insights, selected, palette, variant }) {
  const model = statusInsight(insights, selected);
  const shared = { palette, variant };
  const total = sum(model.statuses.map(status => status.count));
  const rows = statuses => statuses.map(status => ({
    key: status.label, label: status.displayLabel || status.label, swatch: status.color,
    value: `${status.count.toLocaleString()} · ${status.percent ?? Math.round(status.count / Math.max(1, total) * 100)}%`,
  }));
  const bar = statuses => statuses.map(status => ({ key: status.label, value: status.count, color: status.color }));
  return <>
    <Section title={uiText("Status")} {...shared}>
      <Card {...shared} label={uiText("statuses")} title={uiCount('%(count)s title', '%(count)s titles', total)}
        segments={bar(model.statuses)} rows={rows(model.statuses)}
        caption={model.statuses.map(status => uiMessage('%(value_1)s %(value_2)s',
          status.count.toLocaleString(), (status.displayLabel || status.label).toLowerCase())).join(' · ')} />
    </Section>
    {model.types.length > 1 ? <Section title={uiText("By Media Type")} {...shared}>
      {model.types.map(type => <Card key={type.kind} {...shared} label={uiText("statuses")} title={type.label} meta={`${type.percent}%`}
        segments={bar(type.statuses)} rows={rows(type.statuses)}
        caption={uiMessage("%(value_1)s of %(value_2)s completed", type.completed.toLocaleString(), type.total.toLocaleString())} />)}
    </Section> : null}
  </>;
}

// --- Streaks -------------------------------------------------------------

const dayUnit = value => uiCount('day', 'days', Number(value) || 0);
const dayCount = value => `${Number(value) || 0} ${dayUnit(value)}`;
const streakDate = new Intl.DateTimeFormat(uiText('en-US'), {
  month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC',
});

function prettyDate(value) {
  if (!value) return '';
  const date = new Date(`${String(value).slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return String(value).slice(0, 10);
  return streakDate.format(date);
}

function prettyRange(start, end) {
  if (!start) return '';
  if (!end || start === end) return prettyDate(start);
  return `${prettyDate(start)} – ${prettyDate(end)}`;
}

// One supporting fact (S-METRIC-DETAIL): a meta label above a tabular value, with an optional
// meta line for the dates that belong to it. Label, value and detail never share a text run.
function Fact({ label, value, detail, palette, testID }) {
  return <View testID={testID} style={styles.fact}>
    <Text style={[textRoles.meta, { color: palette.textMuted }]}>{label}</Text>
    <Text style={[textRoles.cardTitle, styles.figures, { color: palette.text }]}>{value}</Text>
    {detail ? <Text style={[textRoles.meta, { color: palette.textSecondary }]}>{detail}</Text> : null}
  </View>;
}

// The primary metric, then the supporting metrics, then the metadata, shared by the overall sheet
// and a media-type drill-down. The sheet header already names the screen, so there is no title here.
function StreakHeadline({ streak, palette }) {
  const currentDates = streak.currentStart ? prettyRange(streak.currentStart, streak.currentEnd) : '';
  const status = streak.live ? uiText('Current streak') : uiText('Streak at end of period');
  const longestDates = streak.longestStart ? prettyRange(streak.longestStart, streak.longestEnd) : '';
  const hasMeta = Boolean(streak.latest || streak.activeDays);
  return <View testID="stats-streak-headline" style={styles.streakHeadline}>
    <View style={styles.streakPrimary}>
      <Text style={[textRoles.secondary, { color: palette.textSecondary }]}>{status}</Text>
      <Text testID="stats-insight-value" accessibilityLabel={`${status}: ${dayCount(streak.current)}`}
        style={styles.figures}>
        <Text style={[textRoles.display, { color: palette.link }]}>{Number(streak.current) || 0}</Text>
        <Text style={[textRoles.cardTitle, { color: palette.textSecondary }]}>
          {` ${dayUnit(streak.current)}`}
        </Text>
      </Text>
      {currentDates ? <Text style={[textRoles.secondary, { color: palette.textMuted }]}>{currentDates}</Text> : null}
    </View>
    <View style={[styles.streakFacts, { borderTopColor: palette.border }]}>
      <Fact testID="stats-insight-streak-longest" label={uiText('Longest streak')} value={dayCount(streak.longest)}
        detail={longestDates} palette={palette} />
      {hasMeta ? <View testID="stats-insight-streak-meta" style={styles.streakFactRow}>
        {streak.activeDays ? <Fact label={uiText('Active days')} value={Number(streak.activeDays).toLocaleString()}
          palette={palette} /> : null}
        {streak.latest ? <Fact label={uiText('Latest activity')} value={prettyDate(streak.latest)} palette={palette} /> : null}
      </View> : null}
    </View>
  </View>;
}

function compactRange(start, end) {
  if (!start) return '';
  if (!end || start === end) return prettyDate(start);
  const first = new Date(`${String(start).slice(0, 10)}T00:00:00Z`);
  const last = new Date(`${String(end).slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(first.getTime()) || Number.isNaN(last.getTime())) return `${start} – ${end}`;
  return first <= last && streakDate.formatRange ? streakDate.formatRange(first, last) : prettyRange(start, end);
}

// A ranked row says one thing per line: the dates of the streak it is ranked by, then the other
// streak. The Current word follows the period: a finished period reports its end, not "current".
const currentWord = live => live ? uiText('Current') : uiText('At period end');

function streakRowSubtitle(row, sort) {
  const byCurrent = sort === 'current';
  const dates = byCurrent
    ? (row.currentStart ? compactRange(row.currentStart, row.currentEnd) : '')
    : (row.longestStart ? compactRange(row.longestStart, row.longestEnd) : '');
  // A finished streak has nothing to say for "Current", so leave it out.
  const other = byCurrent
    ? uiMessage('Longest %(value_1)s', dayCount(row.longest))
    : row.current > 0 ? uiMessage(row.live ? 'Current %(value_1)s' : 'At period end %(value_1)s', dayCount(row.current)) : '';
  return [dates, other].filter(Boolean).join('\n');
}

function streakMetricRow(row, sort, maxValue, { grouped = false } = {}) {
  const value = sort === 'current' ? row.current : row.longest;
  return {
    ...row,
    // Inside one media type the type name repeats on every row; the grouping's own detail (an
    // artist, a show) takes its place. The overview mixes types, so it keeps both.
    typeLabel: grouped ? row.detail : [row.typeLabel, row.detail].filter(Boolean).join(' · '),
    metricLabel: uiMessage('%(value_1)sd', value),
    metricAccessibilityLabel: uiMessage(sort !== 'current' ? 'Longest streak: %(value_1)s'
      : row.live ? 'Current streak: %(value_1)s' : 'Streak at end of period: %(value_1)s', dayCount(value)),
    barValue: maxValue > 0 ? value / maxValue : null,
  };
}

function streakSortKey(sort) {
  return sort === 'current'
    ? (a, b) => b.current - a.current || b.currentEnd.localeCompare(a.currentEnd)
      || b.longest - a.longest || b.longestEnd.localeCompare(a.longestEnd)
      || a.key.localeCompare(b.key)
    : (a, b) => b.longest - a.longest || b.longestEnd.localeCompare(a.longestEnd)
      || a.key.localeCompare(b.key);
}

function StreakOverview({ insight, palette, variant, onSelectHighlight, onPick }) {
  const shared = { palette, variant };
  const typeRows = insight.types.map(type => ({
    key: `type:${type.kind}`,
    label: type.label,
    value: uiMessage('%(value_1)s current · %(value_2)s longest', dayCount(type.current), dayCount(type.longest)),
    swatch: type.color,
    icon: TYPE_ICONS[type.kind] || 'image',
    onPress: () => onPick(type.kind),
    accessibilityRole: 'button',
    accessibilityLabel: uiMessage('%(value_1)s: current streak %(value_2)s, longest streak %(value_3)s. Show rankings',
      type.label, dayCount(type.current), dayCount(type.longest)),
    testID: `stats-streak-type-${type.kind}`,
  }));
  const topRows = insight.topContent;
  const maxLongest = Math.max(0, ...topRows.map(row => row.longest));
  return <>
    <StreakHeadline streak={insight.overall} palette={palette} />
    {typeRows.length ? <Section title={uiText('By Media Type')} {...shared}>
      <Card {...shared} label={uiText('media types')} title={uiCount('%(count)s media type', '%(count)s media types', typeRows.length)}
        segments={null} caption={uiText('Open a media type for its complete ranked list.')} defaultExpanded rows={typeRows} />
    </Section> : null}
    {topRows.length ? <View style={styles.section}>
      <StatisticsSectionHeading testID="stats-streak-top-content-heading" title={uiText('Top Streaks')}
        subtitle={uiText('Longest streaks across media types.')} icon="trophy" tint={palette.ratingStar} palette={palette} />
      <RankedRows rows={topRows.map(row => streakMetricRow(row, 'longest', maxLongest))} palette={palette}
        narrow testID="stats-streak-top-content" limit={false}
        onSelect={row => onSelectHighlight?.(row)} canOpen={row => Boolean(row.href)}
        supportingText={row => streakRowSubtitle(row, 'longest')} />
    </View> : null}
    {!typeRows.length ? <Text style={[textRoles.secondary, { color: palette.textMuted }]}>
      {uiText('No qualifying activity in this range yet.')}
    </Text> : null}
  </>;
}

function StreakDrilldown({ type, palette, onSelectHighlight, Menu }) {
  const [sort, setSort] = useState('longest');
  const [grouping, setGrouping] = useState(null);
  const [visible, setVisible] = useState(20);
  const activeGrouping = type.groupings.some(group => group.id === grouping)
    ? grouping : type.grouping;
  const groupingOption = type.groupings.find(group => group.id === activeGrouping);
  const rows = type.rankings?.[activeGrouping] || [];
  const loading = type.rankingsDeferred && !rows.length;
  const sorted = [...rows].sort(streakSortKey(sort));
  const maxValue = Math.max(0, ...sorted.map(row => sort === 'current' ? row.current : row.longest));
  const shown = sorted.slice(0, visible).map(row => streakMetricRow(row, sort, maxValue, { grouped: true }));
  const current = currentWord(type.live);
  const sortOptions = [{ value: 'longest', label: uiText('Longest') }, { value: 'current', label: current }];
  const sortLabel = sortOptions.find(option => option.value === sort).label;
  // One grouping ranks the type's own titles; several name what is ranked (Tracks, Albums, Artists).
  const things = type.groupings.length > 1 ? groupingOption?.label || type.label : type.label;
  // S-HEAD-SELECT: Rank by is the heading's trailing selector; a grouping choice (Music, Video)
  // sits on the heading's own secondary line.
  const rankMenu = <Menu id="streak-sort" label={sortLabel} accessibilityLabel={uiMessage('Rank by: %(value_1)s', sortLabel)}
    compact align="end" closeLabel={uiText('Close')} palette={palette}
    items={sortOptions.map(option => ({ value: option.value, label: option.label, checked: option.value === sort,
      onPress: () => { setSort(option.value); setVisible(20); } }))} />;
  const groupLabel = groupingOption?.label || uiText('Group');
  const groupMenu = type.groupings.length > 1 ? <Menu id="streak-grouping" label={groupLabel}
    accessibilityLabel={uiMessage('Group by: %(value_1)s', groupLabel)} compact align="end" closeLabel={uiText('Close')}
    palette={palette}
    items={type.groupings.map(group => ({ value: group.id, label: group.label, checked: group.id === activeGrouping,
      onPress: () => { setGrouping(group.id); setVisible(20); } }))} /> : null;
  return <>
    <StreakHeadline streak={type} palette={palette} />
    <View style={styles.section}>
      <StatisticsSectionHeading testID="stats-streak-ranking-heading" title={uiText('Ranked Streaks')}
        subtitle={uiMessage(sort === 'longest' ? '%(value_1)s by longest streak'
          : type.live ? '%(value_1)s by current streak' : '%(value_1)s by streak at period end', things)}
        icon="flame" tint={palette.streak} palette={palette} menu={rankMenu}
        secondaryMenu={groupMenu} secondaryLabel={uiText('Group by')} />
      <View testID="stats-streak-rankings">
        {loading ? <Text style={[textRoles.secondary, { color: palette.textMuted }]}>{uiText('Loading…')}</Text> : <RankedRows rows={shown} palette={palette} narrow testID="stats-streak-ranking-list" limit={false}
          onSelect={row => onSelectHighlight?.(row)} canOpen={row => Boolean(row.href)}
          supportingText={row => streakRowSubtitle(row, sort)} />}
      </View>
    </View>
    {sorted.length > visible ? <View testID="stats-streak-load-more">
      <Button label={uiMessage('Show more (%(value_1)s)', sorted.length - visible)} accessibilityLabel={uiText('Show more ranked titles')}
        size="sm" tone="surface" onPress={() => setVisible(value => value + 20)} />
    </View> : null}
  </>;
}

// Which type is open is the sheet's navigation state (C-SHEET-NAV), owned by the presenter's host.
function Streak({ insights, selected, summary, palette, variant, onSelectHighlight, Menu, kind, onKind }) {
  const insight = streakInsight(insights, selected, summary);
  const activeType = kind ? insight.types.find(type => type.kind === kind) : null;
  // A type's ranked rows are read when its drill-down opens; Expo and the
  // JSON model send them whole and have no loader.
  const requestRankings = insights?.requestStreakRankings;
  const waiting = Boolean(activeType?.rankingsDeferred);
  useEffect(() => {
    if (waiting) requestRankings?.(kind);
  }, [waiting, kind, requestRankings]);
  return <View testID="stats-insight-streak" style={styles.body}>
    {activeType ? <StreakDrilldown key={activeType.kind} type={activeType} palette={palette}
      onSelectHighlight={onSelectHighlight} Menu={Menu} />
      : <StreakOverview insight={insight} palette={palette} variant={variant}
        onSelectHighlight={onSelectHighlight} onPick={onKind} />}
  </View>;
}

const BODIES = { status: Status };

// `value` is the card's own text, so the sheet can never disagree with the card.
export function StatisticsInsightBody({ kind, value, caption, model, palette, variant, onSelectHighlight, Menu, streakKind, onStreakKind, interestDetail, onInterestDetail }) {
  if (kind === 'activity') {
    return <View testID="stats-insight-activity" style={styles.body}>
      <Activity model={model} palette={palette} variant={variant} Menu={Menu} detail={interestDetail}
        onDetail={onInterestDetail} onSelectHighlight={onSelectHighlight} />
    </View>;
  }
  if (kind === 'rating') {
    return <Rating model={model} palette={palette} Menu={Menu} detail={interestDetail}
      onDetail={onInterestDetail} onSelectHighlight={onSelectHighlight} />;
  }
  if (kind === 'streak') {
    return <Streak insights={model.insights} selected={model.mediaTypes?.selected || []}
      summary={model.summary || {}} palette={palette} variant={variant}
      onSelectHighlight={onSelectHighlight} Menu={Menu} kind={streakKind} onKind={onStreakKind} />;
  }
  const Body = BODIES[kind];
  return <View testID={`stats-insight-${kind}`} style={styles.body}>
    <Headline value={value} caption={caption} palette={palette} />
    <Body insights={model.insights} selected={model.mediaTypes?.selected || []} summary={model.summary || {}}
      rangeDays={model.rangeDays} palette={palette} variant={variant} />
  </View>;
}

const styles = StyleSheet.create({
  body: { gap: 16 },
  value: { fontSize: 30, lineHeight: 36, fontWeight: '700' },
  caption: { fontSize: 13, lineHeight: 18 },
  section: { gap: 8 },
  divider: { height: 1 },
  streakHeadline: { gap: 14 },
  streakPrimary: { gap: 2 },
  streakFacts: { gap: 12, paddingTop: 12, borderTopWidth: StyleSheet.hairlineWidth },
  streakFactRow: { flexDirection: 'row', flexWrap: 'wrap', columnGap: 24, rowGap: 12 },
  fact: { gap: 1, minWidth: 120 },
  // F-TYPE: numbers that change or compare use tabular figures.
  figures: { fontVariant: ['tabular-nums'] },
});
