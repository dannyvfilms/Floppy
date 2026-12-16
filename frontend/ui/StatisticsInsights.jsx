import { uiMessage, uiText } from './uiText';
import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { BreakdownRow, GroupHeading, BreakdownCard, SWATCHES } from './GroupedRows';
import { activityInsight, ratingInsight, statusInsight } from './statisticsInsights.mjs';

export const INSIGHT_TITLES = {
  activity: 'Average Daily Activity',
  rating: 'Average Rating',
  status: 'Completion',
};

const count = (value, one, many) => `${value.toLocaleString()} ${value === 1 ? one : many}`;
const sum = rows => rows.reduce((total, row) => total + (Number(row) || 0), 0);
// Lowest to highest score, from the status chart's red to its green.
const SCORE_COLORS = ['#ef4444', '#f97316', '#eab308', '#3b82f6', '#10b981'];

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
      : <BreakdownRow key={row.key} label={row.label} value={row.value} swatch={row.swatch} palette={palette} />)}
  </BreakdownCard>;
}

function Activity({ insights, selected, summary, rangeDays, palette, variant }) {
  const model = activityInsight(insights, selected, { totalMinutes: summary.totalMinutes, rangeDays });
  const shared = { palette, variant };
  const typed = (values, columns) => values.map((entry, index) => columns[index] === 'Hours'
    ? entry : `${entry} ${columns[index].toLowerCase()}`);
  const monthly = model.rows.find(row => row.key === 'per_month') || model.rows[0];
  const finished = model.reading.filter(row => row.finished);
  const years = model.years;
  return <>
    {monthly ? <Section title={uiText("Consumption Rates")} {...shared}>
      <Card {...shared} label={uiText("rates and media types")}
        title={`${typed(monthly.values, model.columns)[0]} ${monthly.label.replace('Per', 'a')}`}
        meta={typed(monthly.values, model.columns)[1]}
        segments={model.mix.map(type => ({ key: type.kind, value: type.minutes, color: type.color }))}
        caption={uiMessage("%(value_1)s tracked", model.total)}
        rows={[
          ...model.rows.map(row => ({ key: row.key, label: row.label, value: typed(row.values, model.columns).join(' · ') })),
          { key: 'media-types', divider: true },
          ...model.mix.map(type => ({ key: type.kind, label: type.label, value: type.time, swatch: type.color })),
        ]} />
    </Section> : null}
    {years ? <Section title={uiText("By Year")} {...shared}>
      <Card {...shared} label={uiText("years")}
        title={`${years.rows[0].values[0]} ${years.columns[0].toLowerCase()} in ${years.rows[0].label}`}
        segments={[...years.rows].reverse().map((row, index) => ({ key: row.key,
          value: Number(String(row.values[0]).replace(/\D/g, '')) || 0, color: SWATCHES[index % SWATCHES.length] }))}
        caption={count(years.rows.length, 'year', 'years')}
        rows={years.rows.map((row, index) => ({ key: row.key, label: row.label,
          swatch: SWATCHES[(years.rows.length - 1 - index) % SWATCHES.length],
          value: row.values.map((entry, column) => `${entry} ${years.columns[column].toLowerCase()}`).join(' · ') }))} />
    </Section> : null}
    {model.habits.length ? <Section title={uiText("Activity Habits")} {...shared}>
      <Card {...shared} label={uiText("habits")}
        title={model.activeDays ? count(model.activeDays, uiText('active day'), uiText('active days')) : model.habits[0].value}
        meta={model.activeShare === null ? null : `${model.activeShare}%`}
        segments={model.activeShare === null ? null : [{ key: 'active', value: 1, color: SWATCHES[2] }]}
        fill={model.activeShare ?? 0}
        caption={model.activeDay ? uiMessage("%(value_1)s on an active day", model.activeDay) : model.habits[0].label}
        rows={model.habits} />
    </Section> : null}
    {model.reading.length ? <Section title={uiText("Reading")} {...shared}>
      <Card {...shared} label={uiText("reading")}
        title={finished.length ? uiMessage("%(value_1)s finished", sum(finished.map(row => row.finished)).toLocaleString()) : model.reading[0].value}
        segments={finished.length ? finished.map(row => ({ key: row.key, value: row.finished, color: row.color })) : null}
        caption={finished.length ? null : model.reading[0].label}
        rows={model.reading.map(row => ({ key: row.key, label: row.label, value: row.value, swatch: row.color }))} />
    </Section> : null}
    {model.longest.length ? <Section title={uiText("Longest Podcast Episodes")} {...shared}>
      <Card {...shared} label={uiText("episodes")} title={model.longest[0].duration} caption={model.longest[0].title}
        segments={null}
        rows={model.longest.map((row, index) => ({ key: `${index}:${row.title}`,
          label: [row.title, row.show].filter(Boolean).join(' · '), value: row.duration }))} />
    </Section> : null}
  </>;
}

function Rating({ insights, selected, palette, variant }) {
  const model = ratingInsight(insights, selected);
  const shared = { palette, variant };
  const color = index => SCORE_COLORS[Math.min(SCORE_COLORS.length - 1,
    Math.floor(index / Math.max(1, model.labels.length) * SCORE_COLORS.length))];
  // Highest score first in the rows, only the scores somebody gave; the bar runs low to high.
  const scores = (distribution, total) => model.labels.map((label, index) => ({
    key: String(label), label: `${label} / ${model.scaleMax}`, count: distribution[index], swatch: color(index),
    value: `${distribution[index].toLocaleString()} · ${Math.round(distribution[index] / Math.max(1, total) * 100)}%`,
  })).filter(row => row.count > 0).reverse();
  const bar = rows => [...rows].reverse().map(row => ({ key: row.key, value: row.count, color: row.swatch }));
  const all = scores(model.distribution, model.scored);
  const titles = model.scored + model.unrated;
  const rated = titles ? Math.round(model.scored / titles * 100) : 0;
  return <>
    <Section title={uiText("Distribution")} {...shared}>
      <Card {...shared} label={uiText("scores")} title={count(model.scored, uiText('rated title'), uiText('rated titles'))} meta={`${rated}%`}
        fill={rated} segments={bar(all)} rows={all}
        caption={model.unrated ? `${count(model.unrated, uiText('title has'), uiText('titles have'))} ${uiText('no rating.')}` : uiText('Every title is rated.')} />
    </Section>
    {model.types.length ? <Section title={uiText("By Media Type")} {...shared}>
      {model.types.map(type => {
        const rows = scores(type.distribution, type.count);
        return <Card key={type.kind} {...shared} label={uiText("scores")} title={type.label} meta={`${type.average} / ${model.scaleMax}`}
          segments={bar(rows)} rows={rows} caption={count(type.count, uiText('rated title'), uiText('rated titles'))} />;
      })}
    </Section> : null}
  </>;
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
    <Section title={uiText("Status")} {...shared}>
      <Card {...shared} label={uiText("statuses")} title={count(total, 'title', 'titles')}
        segments={bar(model.statuses)} rows={rows(model.statuses)}
        caption={model.statuses.map(status => `${status.count.toLocaleString()} ${status.label.toLowerCase()}`).join(' · ')} />
    </Section>
    {model.types.length > 1 ? <Section title={uiText("By Media Type")} {...shared}>
      {model.types.map(type => <Card key={type.kind} {...shared} label={uiText("statuses")} title={type.label} meta={`${type.percent}%`}
        segments={bar(type.statuses)} rows={rows(type.statuses)}
        caption={uiMessage("%(value_1)s of %(value_2)s completed", type.completed.toLocaleString(), type.total.toLocaleString())} />)}
    </Section> : null}
  </>;
}

const BODIES = { activity: Activity, rating: Rating, status: Status };

// `value` is the card's own text, so the sheet can never disagree with the card.
export function StatisticsInsightBody({ kind, value, caption, model, palette, variant }) {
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
});
