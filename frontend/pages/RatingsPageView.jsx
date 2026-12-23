import React, { useState } from 'react';
import { StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { Button } from '../ui/Button';
import { FilterBar } from '../ui/FilterBar';
import { BreakdownCard, BreakdownRow, GroupColumns, GroupedRow, RowGroup } from '../ui/GroupedRows';
import { MediaCard } from '../ui/MediaCard';
import { Rail as SharedRail } from '../ui/Rail';
import { RatingSession } from '../ui/RatingSession';
import { RatingSpread } from '../ui/RatingSpread';
import { SelectField } from '../ui/SelectField';
import { StatisticsToolbar, statisticsButtonPalette } from '../ui/StatisticsToolbar';
import { TextField } from '../ui/TextField';
import { ratingCardModel } from '../ui/cardModels';
import { Tabs } from '../ui/controls/Navigation';
import { libraryGridLayout } from '../ui/mediaCardSizing';
import { scoreLabel, toDisplay } from '../ui/ratingSessionModel';
import { PageHeading, PageSection, PageState } from './PageChrome';
import { agreementSides, ratingTabs } from './useRatingsPage';

export const ratingsPageLabels = {
  title: 'Ratings',
  start: 'Start rating',
  compare: 'Compare',
  rerate: 'Re-rate these',
  loadMore: 'Load more',
  loading: 'Loading your ratings…',
  search: 'Search your ratings',
  allTime: 'Show all time',
  off: 'Ratings are turned off',
  offBody: 'Turn them on in Preferences to use this page.',
};
const filterLabels = { filters: 'Filters', status: 'Status', allStatuses: 'Status', statuses: 'Statuses', sort: 'Sort' };
const toolbarLabels = { refresh: 'Refresh ratings', refreshing: 'Refreshing ratings' };

const count = value => Number(value || 0).toLocaleString('en-US');
const signed = value => `${value > 0 ? '+' : ''}${value.toFixed(1)}`;

function Coverage({ coverage, palette, onChooseType }) {
  if (!coverage) return null;
  const { total, rated, unrated, percent, types } = coverage;
  if (!total) return null;
  return <BreakdownCard palette={palette} label="media types" defaultExpanded={false}
    title={unrated ? `You have rated ${percent}% of what you finished` : 'You have rated everything you finished'}
    segments={[{ key: 'rated', value: 1, color: palette.accent }]} fill={percent}
    caption={unrated ? `${count(unrated)} of ${count(total)} left to rate` : `${count(rated)} rated`}>
    {types.map(type => <BreakdownRow key={type.media_type} label={type.label} palette={palette} accessibilityRole="button"
      accessibilityLabel={`${type.label}: ${count(type.unrated)} of ${count(type.total)} left to rate`}
      value={type.unrated ? `${count(type.unrated)} of ${count(type.total)} left` : 'All rated'}
      onPress={() => onChooseType(type.media_type)} />)}
  </BreakdownCard>;
}

function Grid({ rows, scale, palette, mobileGridLayout, onOpen }) {
  const { width } = useWindowDimensions();
  const [available, setAvailable] = useState();
  const grid = libraryGridLayout(width, mobileGridLayout, available);
  return <View style={[styles.grid, { gap: grid.gap }]} onLayout={event => setAvailable(event.nativeEvent.layout.width || undefined)}>
    {rows.map((row, index) => <View key={row.id} style={{ width: grid.width }}>
      <MediaCard variant="grid" readOnly width={grid.width} palette={palette}
        model={ratingCardModel(row, { scoreText: scoreLabel(row.score, scale) })} onOpen={() => onOpen(index)} />
    </View>)}
  </View>;
}

function Titles({ page, palette, text, mobileGridLayout }) {
  const { list, tab } = page;
  const mine = tab === 'mine';
  const filtered = mine && (page.searchText || page.filters.fields.score);
  const empty = filtered ? { title: 'No ratings match', body: 'Try another search or filter.' }
    : mine ? { title: 'No ratings here yet', body: 'Titles you rate appear here.', actionLabel: text.allTime }
      : { title: 'Nothing left to rate', body: 'Try a longer period or another media type.', actionLabel: text.allTime };
  if (page.toolbar.range.selected === 'All Time') delete empty.actionLabel;
  return <>
    {!mine ? <Coverage coverage={page.coverage} palette={palette} onChooseType={type => page.changeMediaTypes([type])} /> : null}
    {mine ? <TextField label={text.search} labelHidden placeholder={text.search} value={page.searchText}
      onChangeText={page.setSearchText} palette={palette} maxLength={120} /> : null}
    <FilterBar variant="toolbar" showClear={false} filters={page.filters} options={page.filterOptions}
      labels={filterLabels} palette={palette} busy={list.status === 'loading'} onChange={page.changeFilter} />
    <PageState state={list.status === 'refreshing' ? 'ready' : list.status} labels={text} palette={palette} empty={empty}
      error={{ title: 'Your ratings could not load', body: 'Please try again.' }} onRetry={page.refresh} onEmptyAction={page.allTime} />
    {list.rows.length ? <Grid rows={list.rows} scale={page.scale} palette={palette} mobileGridLayout={mobileGridLayout}
      onOpen={page.startSession} /> : null}
    {list.rows.length && list.hasMore ? <View style={styles.more}>
      {page.moreError ? <Text style={{ color: palette.danger }}>More titles could not load.</Text> : null}
      <Button label={text.loadMore} tone="surface" palette={palette} busy={page.loadingMore} onPress={page.loadMore} />
    </View> : null}
  </>;
}

// Fewer titles than this make no curve.
const SPREAD_MINIMUM = 3;

/** One chart for everything, then one for each media type, in a row that swipes when it does not fit. */
function Spreads({ data, others, scale, palette, Rail }) {
  const [available, setAvailable] = useState(0);
  const types = data.types.length > 1 ? data.types.filter(type => type.count >= SPREAD_MINIMUM) : [];
  const charts = [{ key: 'all', label: data.types.length === 1 ? data.types[0].label : 'All titles', ...data.summary },
    ...[...types].sort((a, b) => b.count - a.count).map(type => ({ key: type.media_type, ...type }))];
  const across = Math.max(1, Math.min(charts.length, Math.floor((available + 16) / (SPREAD_WIDTH + 16))));
  const fits = across === charts.length;
  // Never wider than a group of rows (L-WIDTH).
  const width = Math.min(720, fits ? (available - 16 * (across - 1)) / across : SPREAD_WIDTH);
  return <View onLayout={event => setAvailable(event.nativeEvent.layout.width)}>
    {available ? <Rail title={`Your ratings and ${others.toLowerCase()}`} items={charts} itemWidth={width} itemGap={16} endPadding={0} palette={palette}
      renderItem={chart => <View style={{ width }}><RatingSpread title={chart.label} yours={chart.yours} theirs={chart.theirs}
        others={others} scale={scale} palette={palette} /></View>} /> : null}
  </View>;
}
const SPREAD_WIDTH = 288;

function Agreement({ page, palette, text, Rail }) {
  const { status, data } = page.agreement;
  const { scale } = page;
  if (!data) return <PageState state={status} labels={text} palette={palette} onRetry={page.refresh}
    error={{ title: 'Agreement could not load', body: 'Please try again.' }} />;
  const people = page.against === 'critics' ? 'critics' : 'audiences';
  const { summary } = data;
  const byType = data.types.length > 1;
  const gap = toDisplay(summary.difference ?? 0, scale);
  const lead = Math.abs(gap) < 0.05 ? `You rate about the same as ${people}.`
    : `You rate ${Math.abs(gap).toFixed(1)} points ${gap > 0 ? 'higher' : 'lower'} than ${people} on average.`;
  const shelf = (title, rows) => rows.length ? <Rail key={title} title={title} items={rows} itemWidth={144} itemGap={12} palette={palette}
    renderItem={row => <MediaCard variant="grid" readOnly width={144} palette={palette} onOpen={() => page.rateOne(row)}
      model={ratingCardModel(row, { scoreText: scoreLabel(row.score, scale),
        consensus: `${page.against === 'critics' ? 'Critics' : 'Audiences'} ${toDisplay(row.consensus, scale).toFixed(1)}` })} />} /> : null;
  return <>
    <View style={styles.side}>
      <SelectField label="Compare with" value={page.against} onChange={event => page.setAgainst(event.target.value)} palette={palette}
        options={agreementSides.map(side => ({ value: side.key, label: side.label }))} />
    </View>
    {summary.count ? <>
      <PageSection title={lead} palette={palette} copy={page.against === 'critics' ? 'Only games have critic scores in Floppy.' : undefined}>
        <Spreads data={data} others={page.against === 'critics' ? 'Critics' : 'Audiences'} scale={scale} palette={palette} Rail={Rail} />
        <GroupColumns>
          <RowGroup title={byType ? 'Overall' : undefined} variant="inset" palette={palette} headingLevel={3}>
            <GroupedRow label="Average difference" value={signed(gap)} palette={palette} />
            <GroupedRow label={toDisplay(1, scale) === 1 ? 'Within 1 point' : `Within ${toDisplay(1, scale)} points`}
              value={`${summary.close_percent}%`} palette={palette} />
            <GroupedRow label="Titles compared" value={`${count(summary.count)} of ${count(data.rated)} rated`} palette={palette} />
          </RowGroup>
          {byType ? <RowGroup title="By media type" variant="inset" palette={palette} headingLevel={3}>
            {data.types.map(type => <GroupedRow key={type.media_type} label={type.label} palette={palette}
              detail={`${count(type.count)} ${type.count === 1 ? 'title' : 'titles'}`} value={signed(toDisplay(type.difference, scale))} />)}
          </RowGroup> : null}
        </GroupColumns>
      </PageSection>
      {shelf(`You rated higher than ${people}`, data.higher)}
      {shelf(`You rated lower than ${people}`, data.lower)}
      {shelf('Common ground', data.aligned)}
    </> : <PageState state="empty" palette={palette} onEmptyAction={page.allTime} empty={{
      title: 'Nothing to compare yet',
      body: page.against === 'critics' ? 'Rate some games with critic scores to see how you compare.'
        : 'Rate some titles that other people have rated to see how you compare.',
      actionLabel: page.toolbar.range.selected === 'All Time' ? undefined : text.allTime,
    }} />}
  </>;
}

// One Ratings page for web and native: the period and media types apply to every
// tab. `page` is useRatingsPage and `session` useRatingSession; the adapter
// supplies the transport, theme, navigation and any keyboard.
export function RatingsPageView({
  page, session, labels, palette: themePalette = {}, mobileGridLayout, Menu, Rail = SharedRail, renderWheel, renderStar,
  onOpenTitle, newTab, keyboardHint, style, testID,
}) {
  const text = { ...ratingsPageLabels, ...labels };
  // The primary button follows the theme's accent, as it does on Statistics.
  const palette = { ...themePalette, primary: statisticsButtonPalette(themePalette).primary };
  if (session) {
    return <View style={[styles.root, style]} testID={testID}>
      <RatingSession state={session} palette={palette} Rail={Rail} renderWheel={renderWheel} renderStar={renderStar} onOpen={onOpenTitle}
        newTab={newTab} keyboardHint={keyboardHint} />
    </View>;
  }
  const { tab, list, scale } = page;
  const canStart = tab !== 'agreement' && list.rows.length > 0 && Boolean(scale);
  if (scale && !scale.enabled) {
    return <View style={[styles.root, style]} testID={testID}>
      <PageHeading title={text.title} palette={palette} />
      <PageState state="empty" palette={palette} empty={{ title: text.off, body: text.offBody }} />
    </View>;
  }
  return <View style={[styles.root, style]} testID={testID}>
    <PageHeading title={text.title} palette={palette}
      actions={tab !== 'agreement' ? [['compare', text.compare, 'surface'], ['direct', tab === 'mine' ? text.rerate : text.start, 'primary']]
        .map(([mode, label, tone]) => <Button key={mode} label={label} tone={tone} size="lg" palette={palette}
          disabled={!canStart} onPress={() => page.startSession(0, mode)} />) : null} />
    <StatisticsToolbar model={page.toolbar} labels={toolbarLabels} palette={palette} Menu={Menu}
      onChangeRange={page.changeRange} onChangeMediaTypes={page.changeMediaTypes} onRefresh={page.refresh} />
    <Tabs label={text.title} items={ratingTabs} selected={tab} onSelect={page.setTab} palette={palette} />
    {page.coverageFailed ? <PageState state="error" palette={palette} onRetry={page.refresh}
      error={{ title: 'Your rating coverage could not load', body: 'Please try again.' }} /> : null}
    {tab === 'agreement' ? <Agreement page={page} palette={palette} text={text} Rail={Rail} />
      : <Titles page={page} palette={palette} text={text} mobileGridLayout={mobileGridLayout} />}
  </View>;
}

const styles = StyleSheet.create({
  root: { gap: 20, minWidth: 0 },
  grid: { flexDirection: 'row', flexWrap: 'wrap' },
  more: { alignItems: 'center', gap: 8 },
  side: { maxWidth: 280 },
});
