import React, { useEffect, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Button } from './Button';
import { textRoles } from './textRoles';
import { BreakdownRow, GroupHeading, BreakdownCard, SWATCHES } from './GroupedRows';
import { InterestSection, RankedRows, StatisticsSectionHeading, TYPE_ICONS } from './StatisticsRankings';
import { TrendBars } from './StatisticsActivity';
import {
  activityInsight,
  dailyActivityMetric,
  formatDailyMinutes,
  formatRating,
  ratingInsight,
  statusInsight,
  streakInsight,
} from './statisticsInsights.mjs';

// The sheet presenter draws the header, so the screen state it needs (title and Back) comes from
// these pure helpers rather than from inside the body.
export { initialStreakKind, streakDrilldown } from './statisticsInsights.mjs';

export const INSIGHT_TITLES = {
  activity: 'Average Daily Activity',
  rating: 'Average Rating',
  status: 'Completion',
  streak: 'Streaks',
};

const count = (value, one, many) => `${value.toLocaleString()} ${value === 1 ? one : many}`;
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

function ActivityComposition({ model, totalMinutes, palette }) {
  const days = count(model.rangeDays, 'calendar day', 'calendar days');
  return <View testID="stats-activity-composition" style={styles.section}>
    <StatisticsSectionHeading title="Where Your Time Goes" subtitle="Average per calendar day."
      icon="pulse" tint={palette.link} palette={palette} />
    <View style={[styles.composition, { backgroundColor: palette.surface, borderColor: palette.border }]}>
      <Text testID="stats-insight-value" style={[textRoles.display, styles.figures, { color: palette.link }]}>
        {model.daily}
      </Text>
      <Text style={[textRoles.secondary, { color: palette.textSecondary }]}>
        Per day · {formatDailyMinutes(totalMinutes)} tracked over {days}, including inactive days.
      </Text>
      {model.mix.length > 1 ? <>
        <View accessible={false} style={[styles.compositionBar, { backgroundColor: palette.surfaceStrong }]}>
          {model.mix.map(type => <View key={type.kind}
            style={{ flex: type.minutes, backgroundColor: type.color }} />)}
        </View>
        <View style={styles.compositionRows}>
          {model.mix.map(type => <View key={type.kind} accessible
            accessibilityLabel={`${type.label}: ${type.daily} per day, ${type.share} of tracked time`}
            style={styles.compositionRow}>
            <View style={[styles.compositionDot, { backgroundColor: type.color }]} />
            <Text style={[textRoles.body, styles.compositionLabel, { color: palette.text }]}>{type.label}</Text>
            <View style={styles.compositionValue}>
              <Text style={[textRoles.label, styles.figures, { color: palette.text }]}>{type.daily}</Text>
              <Text style={[textRoles.meta, { color: palette.textMuted }]}>{type.share}</Text>
            </View>
          </View>)}
        </View>
      </> : null}
    </View>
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
  const hasInterests = Object.keys(source.rankings?.interestModes || {}).some(key =>
    kinds.some(kind => source.rankings?.interests?.[key]?.[kind]?.length));
  const metric = row => dailyActivityMetric(row, rangeDays, summary.totalMinutes, insights?.durationFormat);
  const shared = { palette, variant };
  const typed = (values, columns) => values.map((entry, index) => columns[index] === 'Hours'
    ? entry : `${entry} ${columns[index].toLowerCase()}`);
  const monthly = model.rows.find(row => row.key === 'per_month') || model.rows[0];
  const finished = model.reading.filter(row => row.finished);
  const readingActivity = model.reading.filter(row => row.key.endsWith('-units') || row.key.endsWith('-listening'));
  const readingCompletion = model.reading.filter(row => row.finished || row.key.includes('-length-'));
  const years = model.years;
  if (detail) return <View testID="stats-activity-detail" style={styles.body}>
    <Text testID="stats-insight-value" style={[textRoles.display, styles.figures, { color: palette.link }]}>
      {metric(detail).metricLabel}
    </Text>
    <Text style={[textRoles.secondary, { color: palette.textSecondary }]}>
      Per day · {metric(detail).dailyShare} of tracked time
    </Text>
    <StatisticsSectionHeading title="Contributing Content" subtitle="Average daily contribution to this interest."
      icon="layers" tint={palette.link} palette={palette} />
    <RankedRows rows={detail.rows.map(metric)} palette={palette} narrow limit={false}
      testID="stats-activity-contributors" canOpen={row => Boolean(row.href)} onSelect={onSelectHighlight}
      supportingText={row => `${row.dailyShare} of tracked time`} />
    {detail.count > detail.rows.length ? <Text style={[textRoles.meta, { color: palette.textMuted }]}>
      Showing {detail.rows.length.toLocaleString()} of {detail.count.toLocaleString()} contributing titles.
    </Text> : null}
  </View>;
  return <>
    <ActivityComposition model={model} totalMinutes={summary.totalMinutes} palette={palette} />
    {hasInterests ? <InterestSection data={source.rankings} kinds={kinds} mode={mode} onMode={setMode}
      palette={palette} Menu={Menu} narrow denominator={summary.totalMinutes} dailyDays={rangeDays || 0}
      durationFormat={insights?.durationFormat} onSelect={onDetail} /> :
      <Text style={[textRoles.secondary, { color: palette.textMuted }]}>No interest data in this period.</Text>}
    {model.habits.length ? <Section title="Activity Habits" {...shared}>
      <Card {...shared} label="habits" defaultExpanded
        title={model.activeDays ? count(model.activeDays, 'active day', 'active days') : model.habits[0].value}
        meta={model.activeShare === null ? null : `${model.activeShare}%`}
        segments={model.activeShare === null ? null : [{ key: 'active', value: 1, color: SWATCHES[2] }]}
        fill={model.activeShare ?? 0}
        caption={model.activeDay ? `${model.activeDay} on an active day` : model.habits[0].label}
        rows={model.habits.filter(row => !['active-share', 'active-day'].includes(row.key))} />
    </Section> : null}
    {selected.length === 1 && monthly ? <Section title="Consumption Rates" {...shared}>
      <Card {...shared} label="rates and media types"
        title={`${typed(monthly.values, model.columns)[0]} ${monthly.label.replace('Per', 'a')}`}
        meta={typed(monthly.values, model.columns)[1]}
        segments={null} defaultExpanded
        caption={`${model.total} tracked`}
        rows={[
          ...model.rows.map(row => ({ key: row.key, label: row.label, value: typed(row.values, model.columns).join(' · ') })),
        ]} />
    </Section> : null}
    {years ? <Section title="By Year" {...shared}>
      <Card {...shared} label="years" defaultExpanded
        title={`${years.rows[0].values[0]} ${years.columns[0].toLowerCase()} in ${years.rows[0].label}`}
        segments={null}
        caption={count(years.rows.length, 'year', 'years')}
        rows={years.rows.map(row => ({ key: row.key, label: row.label,
          value: row.values.map((entry, column) => `${entry} ${years.columns[column].toLowerCase()}`).join(' · ') }))} />
    </Section> : null}
    {selected.length === 1 && readingActivity.length ? <Section title="Reading Activity" {...shared}>
      <Card {...shared} label="reading activity" defaultExpanded title={readingActivity[0].value}
        caption={readingActivity[0].label} segments={null}
        rows={readingActivity.slice(1)} />
    </Section> : null}
    {selected.length === 1 && readingCompletion.length ? <Section title="Finished Reads" {...shared}>
      <Card {...shared} label="finished reads" defaultExpanded
        title={finished.length ? `${sum(finished.map(row => row.finished)).toLocaleString()} finished` : readingCompletion[0].value}
        segments={finished.length ? finished.map(row => ({ key: row.key, value: row.finished, color: row.color })) : null}
        caption={finished.length ? null : readingCompletion[0].label}
        rows={readingCompletion} />
    </Section> : null}
    {selected.length === 1 && selected[0] === 'podcast' && model.longest.length ? <Section title="Longest Podcast Episodes" {...shared}>
      <Card {...shared} label="episodes" defaultExpanded title={model.longest[0].duration} caption={model.longest[0].title}
        segments={null}
        rows={model.longest.map((row, index) => ({ key: `${index}:${row.title}`,
          label: [row.title, row.show].filter(Boolean).join(' · '), value: row.duration }))} />
    </Section> : null}
  </>;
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
      accessibilityLabel: `${name} out of ${scale}, ${count(bar.count, 'title', 'titles')}` };
  });
  const leader = bars.reduce((best, bar, index) => bar.value > (bars[best]?.value || 0) ? index : best, 0);
  const picked = bars[active ?? leader];
  const share = picked && insight.scored ? picked.value / insight.scored * 100 : 0;
  if (detail) return <View testID="stats-rating-detail" style={styles.body}>
    <Text style={[styles.value, { color }]}>{formatRating(detail.average)} / {scale}</Text>
    <Text style={[styles.caption, { color: palette.textMuted }]}>
      Average personal rating · {count(detail.count, 'rated title', 'rated titles')}
    </Text>
    <StatisticsSectionHeading title="Contributing titles" subtitle="Highest personal rating first." palette={palette} />
    <RankedRows rows={detail.rows.map(row => ({ ...row, scoreLabel: `${formatRating(row.score, 2)}/${scale}` }))}
      palette={palette} metricColor={color} narrow limit={false} testID="stats-rating-contributors"
      canOpen={row => Boolean(row.href)} onSelect={onSelectHighlight} />
    {detail.count > detail.rows.length ? <Text style={[styles.caption, { color: palette.textMuted }]}>
      Showing the highest rated {detail.rows.length.toLocaleString()} of {detail.count.toLocaleString()} titles.
    </Text> : null}
  </View>;
  const kinds = (model.rankings?.available || []).filter(kind => !selected.length || selected.includes(kind));
  return <View testID="stats-insight-rating" style={styles.body}>
    <View style={styles.section}>
      <StatisticsSectionHeading title="Rating Distribution" subtitle="Number of titles at each personal rating."
        icon="star" tint={color} palette={palette} />
      {insight.scored && picked ? <>
        <Text accessibilityLiveRegion="polite" style={[styles.caption, { color: palette.textSecondary }]}>
          {picked.name} / {scale}: {count(picked.value, 'title', 'titles')} ({formatRating(share)}%)
        </Text>
        <TrendBars bars={bars} leader={leader} active={active} onPick={setActive} color={color} palette={palette}
          minSlotWidth={24} labelEvery={slot => slot < 40 ? 2 : 1} hoverOnMove testID="stats-rating-bar" />
      </> : <Text style={[styles.caption, { color: palette.textMuted }]}>
        {insight.scored ? 'Rating distribution is updating.' : 'No rated titles in this period.'}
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
    key: status.label, label: status.label, swatch: status.color,
    value: `${status.count.toLocaleString()} · ${status.percent ?? Math.round(status.count / Math.max(1, total) * 100)}%`,
  }));
  const bar = statuses => statuses.map(status => ({ key: status.label, value: status.count, color: status.color }));
  return <>
    <Section title="Status" {...shared}>
      <Card {...shared} label="statuses" title={count(total, 'title', 'titles')}
        segments={bar(model.statuses)} rows={rows(model.statuses)}
        caption={model.statuses.map(status => `${status.count.toLocaleString()} ${status.label.toLowerCase()}`).join(' · ')} />
    </Section>
    {model.types.length > 1 ? <Section title="By Media Type" {...shared}>
      {model.types.map(type => <Card key={type.kind} {...shared} label="statuses" title={type.label} meta={`${type.percent}%`}
        segments={bar(type.statuses)} rows={rows(type.statuses)}
        caption={`${type.completed.toLocaleString()} of ${type.total.toLocaleString()} completed`} />)}
    </Section> : null}
  </>;
}

// --- Streaks -------------------------------------------------------------

const dayCount = value => `${Number(value) || 0} ${Number(value) === 1 ? 'day' : 'days'}`;

function prettyDate(value) {
  if (!value) return '';
  const date = new Date(`${String(value).slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return String(value).slice(0, 10);
  return date.toLocaleDateString(undefined, {
    month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC',
  });
}

function prettyRange(start, end) {
  if (!start) return '';
  if (!end || start === end) return prettyDate(start);
  return `${prettyDate(start)} – ${prettyDate(end)}`;
}

// One supporting fact (S-METRIC-DETAIL): a meta label above a tabular value, with an optional
// meta line for the dates that belong to it. Label, value and detail never share a text run.
function StreakFact({ label, value, detail, palette, testID }) {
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
  const status = streak.live ? 'Current streak' : 'Streak at end of period';
  const longestDates = streak.longestStart ? prettyRange(streak.longestStart, streak.longestEnd) : '';
  const hasMeta = Boolean(streak.latest || streak.activeDays);
  return <View testID="stats-streak-headline" style={styles.streakHeadline}>
    <View style={styles.streakPrimary}>
      <Text style={[textRoles.secondary, { color: palette.textSecondary }]}>{status}</Text>
      <Text testID="stats-insight-value" accessibilityLabel={`${status}: ${dayCount(streak.current)}`}
        style={styles.figures}>
        <Text style={[textRoles.display, { color: palette.link }]}>{Number(streak.current) || 0}</Text>
        <Text style={[textRoles.cardTitle, { color: palette.textSecondary }]}>
          {` ${Number(streak.current) === 1 ? 'day' : 'days'}`}
        </Text>
      </Text>
      {currentDates ? <Text style={[textRoles.secondary, { color: palette.textMuted }]}>{currentDates}</Text> : null}
    </View>
    <View style={[styles.streakFacts, { borderTopColor: palette.border }]}>
      <StreakFact testID="stats-insight-streak-longest" label="Longest streak" value={dayCount(streak.longest)}
        detail={longestDates} palette={palette} />
      {hasMeta ? <View testID="stats-insight-streak-meta" style={styles.streakFactRow}>
        {streak.activeDays ? <StreakFact label="Active days" value={Number(streak.activeDays).toLocaleString()}
          palette={palette} /> : null}
        {streak.latest ? <StreakFact label="Latest activity" value={prettyDate(streak.latest)} palette={palette} /> : null}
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
  const sameYear = first.getUTCFullYear() === last.getUTCFullYear();
  if (!sameYear) return `${prettyDate(start)} – ${prettyDate(end)}`;
  const firstPart = first.toLocaleDateString(undefined, {
    month: 'short', day: 'numeric', timeZone: 'UTC',
  });
  if (first.getUTCMonth() === last.getUTCMonth()) {
    return `${firstPart}–${last.getUTCDate()}, ${first.getUTCFullYear()}`;
  }
  const lastPart = last.toLocaleDateString(undefined, {
    month: 'short', day: 'numeric', timeZone: 'UTC',
  });
  return `${firstPart} – ${lastPart}, ${first.getUTCFullYear()}`;
}

// A ranked row says one thing per line: the dates of the streak it is ranked by, then the other
// streak. The Current word follows the period: a finished period reports its end, not "current".
const currentWord = live => live ? 'Current' : 'At period end';

function streakRowSubtitle(row, sort) {
  const byCurrent = sort === 'current';
  const dates = byCurrent
    ? (row.currentStart ? compactRange(row.currentStart, row.currentEnd) : '')
    : (row.longestStart ? compactRange(row.longestStart, row.longestEnd) : '');
  // A finished streak has nothing to say for "Current", so leave it out.
  const other = byCurrent
    ? `Longest ${dayCount(row.longest)}`
    : row.current > 0 ? `${currentWord(row.live)} ${dayCount(row.current)}` : '';
  return [dates, other].filter(Boolean).join('\n');
}

function streakMetricRow(row, sort, maxValue, { grouped = false } = {}) {
  const value = sort === 'current' ? row.current : row.longest;
  return {
    ...row,
    // Inside one media type the type name repeats on every row; the grouping's own detail (an
    // artist, a show) takes its place. The overview mixes types, so it keeps both.
    typeLabel: grouped ? row.detail : [row.typeLabel, row.detail].filter(Boolean).join(' · '),
    metricLabel: `${value}d`,
    metricAccessibilityLabel: `${sort === 'current' ? currentWord(row.live) : 'Longest'} streak: ${dayCount(value)}`,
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
    value: `${dayCount(type.current)} current · ${dayCount(type.longest)} longest`,
    swatch: type.color,
    icon: TYPE_ICONS[type.kind] || 'image',
    onPress: () => onPick(type.kind),
    accessibilityRole: 'button',
    accessibilityLabel: `${type.label}: current streak ${dayCount(type.current)}, longest streak ${dayCount(type.longest)}. Show rankings`,
    testID: `stats-streak-type-${type.kind}`,
  }));
  const topRows = insight.topContent;
  const maxLongest = Math.max(0, ...topRows.map(row => row.longest));
  return <>
    <StreakHeadline streak={insight.overall} palette={palette} />
    {typeRows.length ? <Section title="By Media Type" {...shared}>
      <Card {...shared} label="media types" title={`${typeRows.length} ${typeRows.length === 1 ? 'media type' : 'media types'}`}
        segments={null} caption="Open a media type for its complete ranked list." defaultExpanded rows={typeRows} />
    </Section> : null}
    {topRows.length ? <View style={styles.section}>
      <StatisticsSectionHeading testID="stats-streak-top-content-heading" title="Top Streaks"
        subtitle="Longest streaks across media types." icon="trophy" tint={palette.ratingStar} palette={palette} />
      <RankedRows rows={topRows.map(row => streakMetricRow(row, 'longest', maxLongest))} palette={palette}
        narrow testID="stats-streak-top-content" limit={false}
        onSelect={row => onSelectHighlight?.(row)} canOpen={row => Boolean(row.href)}
        supportingText={row => streakRowSubtitle(row, 'longest')} />
    </View> : null}
    {!typeRows.length ? <Text style={[textRoles.secondary, { color: palette.textMuted }]}>
      No qualifying activity in this range yet.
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
  const sorted = [...rows].sort(streakSortKey(sort));
  const maxValue = Math.max(0, ...sorted.map(row => sort === 'current' ? row.current : row.longest));
  const shown = sorted.slice(0, visible).map(row => streakMetricRow(row, sort, maxValue, { grouped: true }));
  const current = currentWord(type.live);
  const sortOptions = [{ value: 'longest', label: 'Longest' }, { value: 'current', label: current }];
  const sortLabel = sortOptions.find(option => option.value === sort).label;
  // One grouping ranks the type's own titles; several name what is ranked (Tracks, Albums, Artists).
  const things = type.groupings.length > 1 ? groupingOption?.label || type.label : type.label;
  // S-HEAD-SELECT: Rank by is the heading's trailing selector; a grouping choice (Music, Video)
  // sits on the heading's own secondary line.
  const rankMenu = <Menu id="streak-sort" label={sortLabel} accessibilityLabel={`Rank by: ${sortLabel}`}
    compact align="end" closeLabel="Close" palette={palette}
    items={sortOptions.map(option => ({ value: option.value, label: option.label, checked: option.value === sort,
      onPress: () => { setSort(option.value); setVisible(20); } }))} />;
  const groupMenu = type.groupings.length > 1 ? <Menu id="streak-grouping" label={groupingOption?.label || 'Group'}
    accessibilityLabel={`Group by: ${groupingOption?.label || 'Group'}`} compact align="end" closeLabel="Close"
    palette={palette}
    items={type.groupings.map(group => ({ value: group.id, label: group.label, checked: group.id === activeGrouping,
      onPress: () => { setGrouping(group.id); setVisible(20); } }))} /> : null;
  return <>
    <StreakHeadline streak={type} palette={palette} />
    <View style={styles.section}>
      <StatisticsSectionHeading testID="stats-streak-ranking-heading" title="Ranked Streaks"
        subtitle={`${things} by ${sort === 'current' ? current.toLowerCase() : 'longest'} streak`}
        icon="flame" tint={palette.streak} palette={palette} menu={rankMenu}
        secondaryMenu={groupMenu} secondaryLabel="Group by" />
      <View testID="stats-streak-rankings">
        <RankedRows rows={shown} palette={palette} narrow testID="stats-streak-ranking-list" limit={false}
          onSelect={row => onSelectHighlight?.(row)} canOpen={row => Boolean(row.href)}
          supportingText={row => streakRowSubtitle(row, sort)} />
      </View>
    </View>
    {sorted.length > visible ? <View testID="stats-streak-load-more">
      <Button label={`Show more (${sorted.length - visible})`} accessibilityLabel="Show more ranked titles"
        size="sm" tone="surface" palette={palette} onPress={() => setVisible(value => value + 20)} />
    </View> : null}
  </>;
}

// Which type is open is the sheet's navigation state (C-SHEET-NAV), owned by the presenter's host.
function Streak({ insights, selected, summary, palette, variant, onSelectHighlight, Menu, kind, onKind }) {
  const insight = streakInsight(insights, selected, summary);
  const activeType = kind ? insight.types.find(type => type.kind === kind) : null;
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
  composition: { borderRadius: 16, borderWidth: StyleSheet.hairlineWidth, padding: 16, gap: 8 },
  compositionBar: { height: 12, borderRadius: 6, overflow: 'hidden', flexDirection: 'row', marginTop: 8 },
  compositionRows: { gap: 10, marginTop: 4 },
  compositionRow: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  compositionDot: { width: 10, height: 10, borderRadius: 5 },
  compositionLabel: { flex: 1, minWidth: 0 },
  compositionValue: { alignItems: 'flex-end' },
});
