import React, { useState } from 'react';
import { StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { Button } from '../ui/Button';
import { FilterBar } from '../ui/FilterBar';
import { BreakdownCard, BreakdownRow, GroupColumns, GroupedRow, RowGroup } from '../ui/GroupedRows';
import { MediaCard } from '../ui/MediaCard';
import { Rail as SharedRail } from '../ui/Rail';
import { RatingSession } from '../ui/RatingSession';
import { RatingSpread } from '../ui/RatingSpread';
import { StatisticsSectionHeading } from '../ui/StatisticsRankings';
import { StatisticsToolbar, ToolbarMenu } from '../ui/StatisticsToolbar';
import { TextField } from '../ui/TextField';
import { ratingCardModel } from '../ui/cardModels';
import { Tabs } from '../ui/controls/Navigation';
import { RatingScaleEditor } from '../ui/RatingScaleEditor';
import { libraryGridLayout } from '../ui/mediaCardSizing';
import { scoreLabel, toDisplay } from '../ui/ratingSessionModel';
import { PageHeading, PageState } from './PageChrome';
import { agreementSides, agreementTitles, ratingTabs } from './useRatingsPage';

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
  offBody: 'Choose a rating scale in the settings to use this page.',
  settings: 'Rating settings',
  createScale: 'Create rating scale',
  customScales: 'Custom',
  scaleHelpLabel: 'Stars or Decimals?',
  scaleHelp: 'You can pick in between on both. In Compare, Stars suggests whole stars and Decimals suggests tenths.',
  editScale: 'Edit rating scale',
};
const filterLabels = { filters: 'Filters', status: 'Status', allStatuses: 'Status', statuses: 'Statuses', sort: 'Sort' };
const toolbarLabels = { refresh: 'Refresh ratings', refreshing: 'Refreshing ratings' };

const count = value => Number(value || 0).toLocaleString('en-US');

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
    <FilterBar variant="toolbar" filters={page.filters} options={page.filterOptions}
      labels={filterLabels} palette={palette} busy={list.status === 'loading'} onChange={page.changeFilter} />
    <PageState state={list.status === 'refreshing' ? 'ready' : list.status} labels={text} palette={palette} empty={empty}
      error={{ title: 'Your ratings could not load', body: 'Please try again.' }} onRetry={page.refresh} onEmptyAction={page.allTime} />
    {list.rows.length ? <Grid rows={list.rows} scale={page.scale} palette={palette} mobileGridLayout={mobileGridLayout}
      onOpen={page.startSession} /> : null}
    {list.rows.length && list.hasMore ? <View style={styles.more}>
      {page.moreError ? <Text style={{ color: palette.danger }}>More titles could not load.</Text> : null}
      <Button label={text.loadMore} tone="surface" busy={page.loadingMore} onPress={page.loadMore} />
    </View> : null}
  </>;
}

const CARD_WIDTH = 288;
const CARD_GAP = 16;
const people = { audience: 'audiences', critics: 'critics' };

function difference(side, name) {
  return side.difference ? `${Math.abs(side.difference)}% ${side.difference > 0 ? 'higher' : 'lower'} than ${name}` : `the same as ${name}`;
}

const headlineFor = side => (side.difference ? `${Math.abs(side.difference)}% ${side.difference > 0 ? 'higher' : 'lower'}` : 'Even');

/** The three rating curves: your own, then beside critics, then beside audiences. The chip in the heading picks a media type. */
function Curves({ data, scale, palette, Rail, Menu }) {
  const [available, setAvailable] = useState(0);
  const [type, setType] = useState('all');
  const [all, ...types] = data.charts;
  const chart = types.find(item => item.key === type) || all;
  const narrowed = chart !== all;
  const versus = (key, title) => {
    const side = chart[key];
    const name = people[key];
    const label = agreementSides.find(item => item.key === key).label;
    // Only sent when the curves cover everything finished, not just what was rated.
    const wide = chart.finished?.[key];
    if (wide?.count) {
      const theirs = { label, counts: wide.spread };
      if (!side.count) return { key, title, bright: theirs, headline: `${wide.percent}%`,
        sentence: `From ${name}. None rated by you.` };
      return { key, title, shares: true, bright: { label: 'You', counts: side.yours }, faded: theirs, headline: headlineFor(side),
        sentence: `On the ${count(side.count)} you rated: ${side.yours_percent}% vs ${side.theirs_percent}%.` };
    }
    if (!side.count) return { key, title, empty: key === 'critics' && narrowed && chart.key !== 'game'
      ? 'Only games have critic scores in Floppy.' : `None of these titles have a rating from ${name}.` };
    return { key, title, bright: { label: 'You', counts: side.yours }, faded: { label, counts: side.theirs },
      headline: headlineFor(side),
      sentence: side.difference ? `You average ${side.yours_percent}%, ${name} ${side.theirs_percent}%.`
        : `You and ${name} both average ${side.yours_percent}%.` };
  };
  const cards = [
    chart.count ? { key: 'own', title: narrowed ? `${chart.label} against all media` : 'Your ratings',
      bright: { label: narrowed ? chart.label : 'You', counts: chart.spread }, faded: narrowed ? { label: all.label, counts: all.spread } : null }
      : { key: 'own', title: 'Your ratings', empty: 'You have not rated any of these yet.' },
    versus('critics', 'Against critics'), versus('audience', 'Against audiences'),
  ];
  const fits = available >= cards.length * CARD_WIDTH + (cards.length - 1) * CARD_GAP;
  // Never wider than a group of rows (L-WIDTH).
  const width = fits ? Math.min(720, (available - CARD_GAP * (cards.length - 1)) / cards.length) : CARD_WIDTH;
  const lead = ['audience', 'critics'].filter(key => chart[key].count).map(key => difference(chart[key], people[key]));
  return <View style={styles.section} onLayout={event => setAvailable(event.nativeEvent.layout.width)}>
    <StatisticsSectionHeading title="Rating Comparison" icon="star" tint={palette.ratingStar || '#facc15'} palette={palette}
      subtitle={lead.length ? `You rate ${lead.join(' and ')}.` : 'How your ratings spread.'}
      menu={types.length > 1 ? <Menu id="agreement-type" label={chart.label} accessibilityLabel={`Media type: ${chart.label}`} compact align="end"
        closeLabel="Close" palette={palette} items={data.charts.map(item => ({ value: item.key, label: item.label, checked: item === chart,
          onPress: () => setType(item.key) }))} /> : null} />
    {available ? <Rail key={fits ? 'fits' : 'swipes'} accessibilityLabel="Rating comparison" items={cards} itemWidth={width} itemGap={CARD_GAP} endPadding={0} palette={palette}
      renderItem={({ key, ...card }) => <View style={{ width }}><RatingSpread key={`${key}-${chart.key}`} {...card} scale={scale} palette={palette} /></View>} /> : null}
  </View>;
}

function Agreement({ page, palette, text, Rail, Menu = ToolbarMenu }) {
  const { status, data } = page.agreement;
  const { scale } = page;
  if (!data) return <PageState state={status} labels={text} palette={palette} onRetry={page.refresh}
    error={{ title: 'Agreement could not load', body: 'Please try again.' }} />;
  const chosen = agreementTitles.find(item => item.key === page.titles);
  const wide = data.titles === 'finished';
  // Where the other tabs keep their filters.
  const titles = <View style={styles.titles}>
    <Menu id="agreement-titles" label={chosen.label} accessibilityLabel={`Titles: ${chosen.label}`} compact align="start" closeLabel="Close" palette={palette}
      items={agreementTitles.map(item => ({ value: item.key, label: item.label, checked: item === chosen, onPress: () => page.setTitles(item.key) }))} />
    <Text style={[styles.titlesNote, { color: palette.textMuted }]}>
      {wide ? `Audiences and critics cover all ${count(data.total)} titles you finished or rated. Bars show each side's share.`
        : `Charts cover the ${count(data.total)} ${data.total === 1 ? 'title' : 'titles'} you rated.`}
    </Text>
  </View>;
  if (!data.total) return <>
    {titles}
    <PageState state="empty" palette={palette} onEmptyAction={page.allTime} empty={{
      title: 'Nothing to compare yet', body: wide ? 'Finish or rate some titles first.' : 'Rate some titles to see how you compare.',
      actionLabel: page.toolbar.range.selected === 'All Time' ? undefined : text.allTime,
    }} />
  </>;
  const name = people[page.against];
  const { summary } = data;
  const byType = data.types.length > 1;
  const side = agreementSides.find(item => item.key === page.against).label;
  const versus = item => `${item.yours_percent}% vs ${item.theirs_percent}%`;
  const shelf = (title, rows) => rows.length ? <Rail key={title} title={title} items={rows} itemWidth={144} itemGap={12} palette={palette}
    renderItem={row => <MediaCard variant="grid" readOnly width={144} palette={palette} onOpen={() => page.rateOne(row)}
      model={ratingCardModel(row, { scoreText: scoreLabel(row.score, scale),
        consensus: `${side} ${toDisplay(row.consensus, scale).toFixed(1)}` })} />} /> : null;
  return <>
    {titles}
    <Curves data={data} scale={scale} palette={palette} Rail={Rail} Menu={Menu} />
    <View style={styles.section}>
      <StatisticsSectionHeading title="Where You Differ" icon="pulse" tint={palette.link} palette={palette}
        subtitle={`Your average beside ${name}, and the titles behind it.`}
        menu={<Menu id="agreement-side" label={side} accessibilityLabel={`Compare with: ${side}`} compact align="end" closeLabel="Close" palette={palette}
          items={agreementSides.map(item => ({ value: item.key, label: item.label, checked: item.key === page.against,
            onPress: () => page.setAgainst(item.key) }))} />} />
      {summary.count ? <GroupColumns>
        <RowGroup title={byType ? 'Overall' : undefined} variant="inset" palette={palette} headingLevel={3}>
          <GroupedRow label={`You vs ${name}`} value={versus(summary)} palette={palette} />
          <GroupedRow label="Within 10% of each other" value={`${count(summary.close)} of ${count(summary.count)}`} palette={palette} />
          <GroupedRow label="Titles compared" value={`${count(summary.count)} of ${count(data.rated)} rated`} palette={palette} />
        </RowGroup>
        {byType ? <RowGroup title="By media type" variant="inset" palette={palette} headingLevel={3}>
          {data.types.map(type => <GroupedRow key={type.media_type} label={type.label} palette={palette}
            detail={`${count(type.count)} ${type.count === 1 ? 'title' : 'titles'}`} value={versus(type)} />)}
        </RowGroup> : null}
      </GroupColumns> : <PageState state="empty" palette={palette} empty={{ title: `Nothing to compare with ${name}`,
        body: !data.rated ? 'Rate some titles to see how you compare.' : page.against === 'critics' ? 'Only games have critic scores in Floppy.' : 'None of these titles have a rating from audiences.' }} />}
    </View>
    {summary.count ? <>
      {shelf(`You rated higher than ${name}`, data.higher)}
      {shelf(`You rated lower than ${name}`, data.lower)}
      {shelf('Common ground', data.aligned)}
    </> : null}
  </>;
}

// One Ratings page for web and native: the period and media types apply to every
// tab. `page` is useRatingsPage and `session` useRatingSession; the adapter
// supplies the transport, theme, navigation and any keyboard.
export function RatingsPageView({
  page, session, labels, palette = {}, mobileGridLayout, Menu, Rail = SharedRail, renderWheel, renderStar,
  onOpenTitle, newTab, keyboardHint, style, testID, settings, renderSheet,
}) {
  const text = { ...ratingsPageLabels, ...labels };
  if (session) {
    return <View style={[styles.root, style]} testID={testID}>
      <RatingSession state={session} palette={palette} Rail={Rail} renderWheel={renderWheel} renderStar={renderStar} onOpen={onOpenTitle}
        newTab={newTab} keyboardHint={keyboardHint} />
    </View>;
  }
  const { tab, list, scale } = page;
  // Ratings switched off keeps the toolbar, so its gear can switch them back on.
  const off = Boolean(scale && !scale.enabled);
  const canStart = tab !== 'agreement' && list.rows.length > 0 && Boolean(scale);
  const choice = option => ({ value: option.value, label: option.label, checked: option.value === settings.selected,
    onPress: () => settings.select(option.value) });
  const gear = settings?.ready ? { accessibilityLabel: text.settings, items: [
    ...settings.groups.flatMap((group, index) => [
      // One explanation for the pair, on the first of them.
      { value: group.heading, heading: group.heading, info: index ? undefined : text.scaleHelp, infoLabel: text.scaleHelpLabel },
      ...group.options.map(choice),
    ]),
    { value: 'custom-heading', heading: text.customScales },
    ...settings.custom.map(choice),
    { value: 'create', label: text.createScale, onPress: settings.create },
    ...(settings.edit ? [{ value: 'edit', label: text.editScale, onPress: settings.edit }] : []),
    { value: 'separator', separator: true },
    choice(settings.off),
  ] } : null;
  const editor = settings ? <>
    {settings.error ? <Text accessibilityRole="alert" style={{ color: palette.danger }}>{settings.error}</Text> : null}
    <RatingScaleEditor {...settings.editor} palette={{ ...palette, surfaceDim: palette.background }}
      renderSheet={renderSheet} renderWheel={renderWheel} />
  </> : null;
  return <View style={[styles.root, style]} testID={testID}>
    <PageHeading title={text.title} palette={palette}
      actions={tab !== 'agreement' && !off ? [['compare', text.compare, 'surface'], ['direct', tab === 'mine' ? text.rerate : text.start, 'primary']]
        .map(([mode, label, tone]) => <Button key={mode} label={label} tone={tone} size="lg"
          disabled={!canStart} onPress={() => page.startSession(0, mode)} />) : null} />
    <StatisticsToolbar model={page.toolbar} labels={toolbarLabels} palette={palette} Menu={Menu}
      onChangeRange={page.changeRange} onChangeMediaTypes={page.changeMediaTypes} onRefresh={page.refresh} settings={gear} />
    {editor}
    {off ? <PageState state="empty" palette={palette} empty={{ title: text.off, body: text.offBody }} /> : <>
      <Tabs label={text.title} items={ratingTabs} selected={tab} onSelect={page.setTab} palette={palette} />
      {page.coverageFailed ? <PageState state="error" palette={palette} onRetry={page.refresh}
        error={{ title: 'Your rating coverage could not load', body: 'Please try again.' }} /> : null}
      {tab === 'agreement' ? <Agreement page={page} palette={palette} text={text} Rail={Rail} Menu={Menu} />
        : <Titles page={page} palette={palette} text={text} mobileGridLayout={mobileGridLayout} />}
    </>}
  </View>;
}

const styles = StyleSheet.create({
  root: { gap: 20, minWidth: 0 },
  grid: { flexDirection: 'row', flexWrap: 'wrap' },
  more: { alignItems: 'center', gap: 8 },
  section: { gap: 14, minWidth: 0 },
  titles: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  titlesNote: { flex: 1, minWidth: 0, fontSize: 13, lineHeight: 18 },
});
