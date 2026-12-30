import { uiCount, uiLabels, uiMessage, uiText } from './uiText';
import React, { useEffect, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { actionIcons } from './actionIcons';
import { HistoryRow } from './HistoryRow';
import { Icon } from './Icon';
import { RatingSheet } from './RatingSheet';
import { interestRows, timeOrder } from './statisticsInterestRows';
import { dailyActivityMetric } from './statisticsInsights.mjs';
import { ToolbarMenu } from './StatisticsToolbar';

const ROW_HEIGHT = 76;
const VISIBLE_ROWS = 6;
const CONTENT_MODES = uiLabels({ overall: 'Highlight', time: 'Combined', rated: 'Rated', types: 'Media Types' });
const TYPE_COLORS = {
  movie: 'warning', tv: 'success', anime: 'link', game: 'ratingStar',
  podcast: 'link', music: 'streak', book: 'success', manga: 'streak',
};
const LIGHT_TYPE_COLORS = {
  movie: '#994b00', tv: '#087253', anime: '#3546a3', game: '#805600',
  podcast: '#6341ab', music: '#a52a5a', book: '#087253', manga: '#a52a5a',
};
const INTEREST_COLORS = ['game', 'podcast', 'tv', 'movie', 'music', 'anime'];
export const TYPE_ICONS = {
  movie: 'monitor', tv: 'monitor', anime: 'monitor', video: 'play', game: 'gamepad', boardgame: 'cube',
  podcast: 'audioLines', music: 'disc', book: 'book', manga: 'book', comic: 'book',
};
const INTEREST_LABELS = {
  genres: uiText('Genre'), tags: uiText('Tag'), studios: uiText('Studio'), franchises: uiText('Franchise'), authors: uiText('Author'), years: uiText('Release Year'), decades: uiText('Decade'), countries: uiText('Country'),
  languages: uiText('Language'), platforms: uiText('Platform'), artists: uiText('Artist'), albums: uiText('Album'),
};
const INTEREST_UNITS = { platforms: 'game', artists: 'track', albums: 'track' };
const duration = minutes => {
  const total = Math.round(minutes || 0);
  const hours = Math.floor(total / 60);
  const rest = total % 60;
  return hours ? uiMessage("%(value_1)sh %(value_2)smin", hours, String(rest).padStart(2, '0')) : uiMessage("%(value_1)smin", rest);
};
const platformFamily = title => {
  if (/playstation|\bps[1-5pv]\b/i.test(title)) return 'PlayStation';
  if (/nintendo|\bwii\b|\bgame\s?boy\b|\b(?:snes|nes|3ds|ds)\b/i.test(title)) return 'Nintendo';
  if (/xbox/i.test(title)) return 'Xbox';
  if (/sega|dreamcast|genesis|mega drive/i.test(title)) return 'Sega';
  return uiText('Platform');
};

// S-HEAD-SELECT: the heading line is [badge] title + subtitle, with the section's one primary
// selector in the trailing slot (`menu`). A section that needs a second selector passes it as
// `secondaryMenu` with the `secondaryLabel` that names it: it sits on its own line under the
// heading, trailing-aligned, so no page lays out a second control beside the first on its own.
export function StatisticsSectionHeading({ title, subtitle, icon, tint, palette, menu, secondaryMenu, secondaryLabel, testID, singleLine }) {
  return <View testID={testID} style={styles.headingBlock}>
    <View style={styles.heading}>
      <View style={[styles.badge, { backgroundColor: palette.surface }]}>
        {icon ? <Icon spec={actionIcons[icon]} size={15} color={tint} />
          : <Text style={{ color: palette.link, fontSize: 13 }}>{'\u2726'}</Text>}
      </View>
      <View style={styles.headingCopy}>
        <Text accessibilityRole="header" style={[styles.headingTitle, { color: palette.text }]}>{title}</Text>
        {subtitle ? <Text numberOfLines={singleLine ? 1 : undefined}
          style={[styles.headingSubtitle, { color: palette.textMuted }]}>{subtitle}</Text> : null}
      </View>
      {menu}
    </View>
    {secondaryMenu ? <View testID={testID ? `${testID}-secondary` : undefined} style={styles.headingSecondary}>
      {secondaryLabel ? <Text style={[styles.headingSubtitle, { color: palette.textMuted }]}>{secondaryLabel}</Text> : null}
      {secondaryMenu}
    </View> : null}
  </View>;
}

// One row per media type, from complete totals rather than the ranked titles.
function mediaTypeRows(data, kinds) {
  return kinds.filter(kind => data.totals?.[kind] > 0).map(kind => {
    const leaders = data.content?.[kind] || [];
    const art = leaders.find(row => row.image);
    const label = data.typeLabels?.[kind] || leaders[0]?.typeLabel || kind;
    const total = data.counts?.[kind];
    return {
      key: `type:${kind}`,
      kind,
      title: label,
      typeLabel: uiText('Media Type'),
      minutes: data.totals[kind],
      count: total?.count || 0,
      unit: total?.count === 1 ? total.unit.replace(/s$/, '') : total?.unit,
      image: art?.image,
      landscape: art?.landscape,
    };
  }).sort(timeOrder);
}

function countLabel({ count, unit, kind }) {
  if (!unit || !(count > 0)) return '';
  switch (unit.replace(/s$/, '')) {
    case 'play':
      if (kind === 'boardgame') return uiCount('%(count)s play', '%(count)s plays', count, 'board game');
      if (kind === 'music' || kind === 'podcast') return uiCount('%(count)s play', '%(count)s plays', count, 'listening');
      return uiCount('%(count)s play', '%(count)s plays', count);
    case 'episode': return uiCount('%(count)s episode', '%(count)s episodes', count);
    case 'chapter': return uiCount('%(count)s chapter', '%(count)s chapters', count);
    case 'issue': return uiCount('%(count)s issue', '%(count)s issues', count);
    case 'page': return uiCount('%(count)s page', '%(count)s pages', count);
    case 'session': return uiCount('%(count)s session', '%(count)s sessions', count);
    case 'game': return uiCount('%(count)s game', '%(count)s games', count);
    case 'track': return uiCount('%(count)s track', '%(count)s tracks', count);
    case 'title': return uiCount('%(count)s title', '%(count)s titles', count);
    default: return `${count.toLocaleString()} ${unit}`;
  }
}

function supportingText(row) {
  return [
    row.minutes > 0 ? duration(row.minutes) : '',
    countLabel(row),
  ].filter(Boolean).join(' · ');
}

function Metric({ row, denominator, color, palette }) {
  const share = denominator > 0 && row.minutes > 0 ? Math.min(1, row.minutes / denominator) : null;
  if (row.scoreLabel == null && share == null && row.metricLabel == null) return null;
  const percent = share == null ? null : Math.round(share * 100);
  const bar = row.barValue == null ? null : Math.max(0, Math.min(1, Number(row.barValue) || 0));
  const value = row.metricLabel ?? row.scoreLabel ?? (percent === 0 ? '<1%' : `${percent}%`);
  return <View style={[styles.metric, row.metricWide && styles.metricWide]}>
    <Text accessibilityLabel={row.metricAccessibilityLabel ?? (percent == null ? undefined
      : uiMessage('%(value_1)s percent of tracked time', percent === 0 ? uiText('Less than one') : percent))}
      style={[styles.metricValue, { color: palette.text }]}>
      {value}
    </Text>
    {(bar ?? share) == null ? null : <View style={[styles.track, { backgroundColor: palette.border }]}>
      <View style={[styles.track, { backgroundColor: color, width: `${(bar ?? share) * 100}%` }]} />
    </View>}
  </View>;
}

export function RankedRows({ rows, palette, onSelect, denominator, narrow, testID, limit = true, supportingText: rowText, canOpen, metricColor }) {
  const items = rows.map((row, index) => {
    const colorKind = row.group ? INTEREST_COLORS[index % INTEREST_COLORS.length] : row.kind;
    const color = (palette.light && LIGHT_TYPE_COLORS[colorKind]) || palette[TYPE_COLORS[colorKind]] || palette.link;
    const openable = onSelect && (canOpen ? canOpen(row) : (limit || row.href));
    return <HistoryRow key={row.key} entry={{
      ...row,
      image: { src: row.image },
      landscape: row.landscape,
      mediaType: row.artworkKind || row.kind,
      testID: `${testID}-row-${index}`,
      typeColor: color,
      typeIcon: row.group ? 'tag' : TYPE_ICONS[row.kind],
      subtitle: rowText ? rowText(row) : row.subtitle || supportingText(row),
    }} palette={palette} onOpen={openable ? () => onSelect(row) : undefined}
      ranking={{
        narrow,
        style: [styles.row, { borderBottomColor: palette.border }, index === rows.length - 1 && styles.lastRow],
        accessory: <Metric row={row} denominator={denominator} color={metricColor || color} palette={palette} />,
      }} />;
  });
  return limit && rows.length > VISIBLE_ROWS
    ? <ScrollView testID={testID} nestedScrollEnabled style={styles.visibleRows}>{items}</ScrollView>
    : <View testID={testID}>{items}</View>;
}

const SECTION_GAP = 22;

function StatisticsModeMenu({ Menu, id, title, modes, keys, active, change, palette }) {
  return <Menu id={id} label={modes[active]} accessibilityLabel={`${title}: ${modes[active]}`} compact align="end"
    items={keys.map(value => ({ value, label: modes[value], checked: value === active, onPress: () => change(value) }))}
    closeLabel={uiText("Close")} palette={palette} />;
}

// A mode is offered when it has rows for a chosen type, whether those rows came
// with the page or are listed in interestKinds and read on demand.
export function interestModeKeys(data, kinds, rating) {
  const groups = rating ? data?.ratingInterests : data?.interests;
  const listed = rating ? data?.ratingInterestKinds : data?.interestKinds;
  return Object.keys(data?.interestModes || {}).filter(key =>
    kinds.some(kind => groups?.[key]?.[kind]?.length || listed?.[key]?.includes(kind)));
}

export function InterestSection({ data, kinds, mode, onMode, palette, Menu = ToolbarMenu, onSelect, narrow, denominator, rating = false, dailyDays, durationFormat }) {
  const groups = rating ? data?.ratingInterests : data?.interests;
  const contributors = rating ? data?.ratingContributorRows : data?.contributorRows;
  const modes = data?.interestModes || {};
  const keys = interestModeKeys(data, kinds, rating);
  const active = keys.includes(mode) ? mode : keys[0];
  // A mode the page did not carry is read when it is first shown; the loader
  // is absent where the whole model arrived at once (Expo).
  const loaded = Boolean(active && groups?.[active]);
  const requestMode = data?.requestInterestMode;
  useEffect(() => {
    if (active && !loaded) requestMode?.(active, rating);
  }, [active, loaded, rating, requestMode]);
  if (!active) return null;
  const rows = interestRows(groups?.[active], kinds, contributors || {}, active, { rating, scale: data.ratingScale || 10 });
  const daily = dailyDays != null;
  const title = rating ? uiText('Ratings by Interest') : daily ? uiText('Activity by Interest') : uiText('Top Interests');
  const gold = palette.light ? '#805600' : palette.ratingStar;
  return <View>
    <StatisticsSectionHeading title={title}
      subtitle={rating ? uiText('Highest average personal ratings.') : !daily ? uiText('What held your attention this period.')
        : active === 'mediaTypes' ? uiText('Average daily time by interest.') : uiText('Average daily time. Interests can overlap.')}
      icon={rating ? 'star' : 'pulse'} tint={rating ? gold : palette.link} palette={palette}
      menu={<StatisticsModeMenu Menu={Menu} id={rating ? 'rating-interests' : daily ? 'activity-interests' : 'top-interests'} title={title}
        modes={modes} keys={keys} active={active} change={onMode} palette={palette} />} />
    <RankedRows rows={rows.map(row => ({
      ...row,
      typeLabel: active === 'studios' && row.studioCount > 1 ? uiCount('%(count)s Studio', '%(count)s Studios', row.studioCount)
        : active === 'genres' ? (row.artworkTypeLabel || INTEREST_LABELS.genres)
        : active === 'platforms' ? platformFamily(row.title) : INTEREST_LABELS[active] || uiText('Media Type'),
      unit: (INTEREST_UNITS[active] || 'title') + (row.count === 1 ? '' : 's'),
      ...(rating ? { subtitle: uiCount('%(count)s rated title', '%(count)s rated titles', row.count) } : {}),
      ...(daily ? { ...dailyActivityMetric(row, dailyDays, denominator, durationFormat),
        subtitle: uiMessage('%(value_1)s · %(value_2)s of tracked time',
          uiCount('%(count)s title', '%(count)s titles', row.count), dailyActivityMetric(row, dailyDays, denominator, durationFormat).dailyShare) } : {}),
    }))} palette={palette} narrow={narrow} limit={!rating && !daily}
      testID={rating ? 'stats-rating-interests' : daily ? 'stats-activity-interests' : 'stats-top-interests'}
      canOpen={rating || daily ? () => true : undefined}
      denominator={rating ? undefined : denominator} metricColor={rating ? gold : undefined}
      onSelect={row => onSelect(row, active)} />
  </View>;
}

export function StatisticsRankings({ model, palette, Menu = ToolbarMenu, onOpenItem, renderSheet }) {
  const [contentMode, setContentMode] = useState('overall');
  const [interestMode, setInterestMode] = useState('genres');
  const [width, setWidth] = useState(0);
  const [detail, setDetail] = useState(null);
  const [detailOpen, setDetailOpen] = useState(false);
  function openDetail(next) {
    setDetail(next);
    setDetailOpen(true);
  }
  const data = model.rankings;
  if (!data?.available?.length) return null;

  const selected = model.mediaTypes?.selected || [];
  const kinds = data.available.filter(kind => !selected.length || selected.includes(kind));
  const timeRows = kinds.flatMap(kind => data.content?.[kind] || []);
  const ratedRows = kinds.flatMap(kind => data.rated?.[kind] || []);
  const overallRows = kinds.flatMap(kind => data.content?.[kind]?.slice(0, 1) || []);
  const content = {
    overall: overallRows.sort(timeOrder),
    time: timeRows.sort(timeOrder).slice(0, 20),
    rated: ratedRows.sort((a, b) => b.score - a.score || a.title.localeCompare(b.title)).slice(0, 20),
    types: mediaTypeRows(data, kinds),
  };
  // One selected type has nothing to compare.
  if (content.types.length < 2) content.types = [];
  const contentKeys = Object.keys(CONTENT_MODES).filter(key => content[key]?.length);
  const interestKeys = interestModeKeys(data, kinds, false);
  const activeContent = contentKeys.includes(contentMode) ? contentMode : contentKeys[0];
  const activeInterest = interestKeys.includes(interestMode) ? interestMode : interestKeys[0];
  const total = kinds.reduce((sum, kind) => sum + (data.totals?.[kind] || 0), 0);
  const narrow = width < 370;
  const modeMenu = (id, title, modes, keys, active, change) => <StatisticsModeMenu
    {...{ Menu, id, title, modes, keys, active, change, palette }} />;
  const rangeLabel = model.rankingRange || model.range?.label;
  const contentTitle = uiText('Top Content');
  if (!activeContent && !activeInterest) return null;

  const sheet = detail && {
    open: detailOpen,
    title: detail.title,
    subtitle: detail.subtitle,
    onClose: () => setDetailOpen(false),
    onDismissed: () => { if (!detailOpen) setDetail(null); },
    children: <>
      {detail.summary ? <Text style={[styles.detailTotal, { color: palette.link }]}>{detail.summary}</Text> : null}
      {detail.person && onOpenItem ? <Pressable testID="stats-author-profile" accessibilityRole="link"
        onPress={() => { setDetailOpen(false); onOpenItem({ person: detail.person, href: detail.person.href }); }}>
        <Text style={[styles.profileLink, { color: palette.link }]}>{uiText("View author")} {'\u2192'}</Text>
      </Pressable> : null}
      {detail.studios?.length > 1 ? <>
        <Text accessibilityRole="header"
          style={[styles.headingTitle, { color: palette.text }]}>{uiText("Studios")}</Text>
        <Text style={{ color: palette.textSecondary }}>{detail.studios.join(' · ')}</Text>
      </> : null}
      {detail.rows.length ? <Text accessibilityRole="header"
        style={[styles.headingTitle, { color: palette.text }]}>{detail.heading}</Text> : null}
      <RankedRows rows={detail.rows} palette={palette} narrow testID="stats-ranking-detail" limit={false}
        denominator={detail.denominator} onSelect={onOpenItem && (row => { setDetailOpen(false); onOpenItem(row); })} />
      {detail.count > detail.rows.length ? <Text style={{ color: palette.textMuted }}>
        {uiMessage('Titles counted: %(value_1)s', detail.count.toLocaleString())}
      </Text> : null}
    </>,
  };
  // Columns get an explicit half: left to `flex`, iOS sizes them by their text,
  // and the longer genre names push Top Interests under the side rail.
  const paired = width >= 840 && activeContent && activeInterest;
  const column = width >= 840
    ? [styles.column, { width: paired ? (width - SECTION_GAP) / 2 : width }] : styles.section;
  return <View testID="stats-rankings" onLayout={event => setWidth(event.nativeEvent.layout.width)}
    style={[styles.sections, width >= 840 && styles.sideBySide]}>
    {activeContent ? <View style={column}>
      <StatisticsSectionHeading title={contentTitle} subtitle={uiText("Leaders for this period.")} singleLine
        icon="trophy" tint={palette.ratingStar} palette={palette}
        menu={modeMenu('top-content', contentTitle, CONTENT_MODES, contentKeys, activeContent, setContentMode)} />
      <RankedRows rows={content[activeContent]} palette={palette} narrow={narrow} testID="stats-top-content"
        denominator={total} onSelect={row => openDetail(activeContent === 'types' ? {
          title: row.title,
          heading: uiText('Top contributing content'),
          subtitle: rangeLabel,
          summary: supportingText(row),
          rows: data.content?.[row.kind] || [],
          denominator: row.minutes,
        } : {
          title: row.typeLabel,
          heading: uiText('Top ranked content'),
          subtitle: [CONTENT_MODES[activeContent], rangeLabel].filter(Boolean).join(' · '),
          rows: (activeContent === 'rated' ? data.rated : data.content)[row.kind] || [],
          denominator: activeContent === 'rated' ? null : total,
        })} />
    </View> : null}
    {activeInterest ? <View style={column}>
      <InterestSection {...{ data, kinds, palette, Menu, narrow }} mode={interestMode} onMode={setInterestMode}
        denominator={total} onSelect={row => openDetail({
          title: row.title,
          heading: uiText('Top contributing content'),
          subtitle: [row.typeLabel, rangeLabel].filter(Boolean).join(' · '),
          summary: row.minutes > 0 ? duration(row.minutes) : '',
          count: row.count,
          rows: row.rows,
          person: row.person,
          studios: row.studios,
        })} />
    </View> : null}
    {sheet ? (renderSheet ? renderSheet(sheet) : <RatingSheet open={sheet.open} title={sheet.title} subtitle={sheet.subtitle}
      onClose={sheet.onClose} palette={palette} fitContent>{sheet.children}</RatingSheet>) : null}
  </View>;
}

const styles = StyleSheet.create({
  sections: { gap: SECTION_GAP, width: '100%' },
  sideBySide: { flexDirection: 'row' },
  section: { minWidth: 0 },
  column: { minWidth: 0, flexGrow: 0, flexShrink: 0 },
  headingBlock: { marginBottom: 12, gap: 8 },
  heading: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  headingSecondary: { flexDirection: 'row', alignItems: 'center', justifyContent: 'flex-end', gap: 8 },
  badge: { width: 28, height: 28, borderRadius: 14, alignItems: 'center', justifyContent: 'center' },
  headingCopy: { flex: 1, minWidth: 0 },
  headingTitle: { fontSize: 15, lineHeight: 19, fontWeight: '700' },
  headingSubtitle: { fontSize: 12, lineHeight: 16 },
  row: { minHeight: ROW_HEIGHT, paddingVertical: 3, borderBottomWidth: StyleSheet.hairlineWidth },
  lastRow: { borderBottomWidth: 0 },
  visibleRows: { maxHeight: ROW_HEIGHT * VISIBLE_ROWS },
  metric: { width: 47, gap: 5, alignItems: 'flex-end', marginRight: 3 },
  metricWide: { width: 88 },
  metricValue: { fontSize: 15, lineHeight: 18, fontWeight: '700' },
  track: { width: '100%', height: 5, borderRadius: 3 },
  detailTotal: { fontSize: 26, lineHeight: 30, fontWeight: '700' },
  profileLink: { fontSize: 14, lineHeight: 20, fontWeight: '600' },
});
