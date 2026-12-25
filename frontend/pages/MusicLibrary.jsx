import React, { useEffect, useRef, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { PageHeading, PageSection, PageState } from './PageChrome';
import { ArtworkImage } from '../ui/ArtworkImage';
import { CardRow } from '../ui/CardRow';
import { Button } from '../ui/Button';
import { IconButton } from '../ui/IconButton';
import { actionIcons } from '../ui/actionIcons';
import { SelectField } from '../ui/SelectField';
import { TextField } from '../ui/TextField';
import { Tabs, ScrollRow } from '../ui/controls/Navigation';
import { Title } from '../ui/Title';
import { textRoles } from '../ui/textRoles';

const tabs = ['Overview', 'Tracks', 'Artists', 'Albums', 'History'].map(label => ({ label, key: label.toLowerCase() }));
const periods = [{ value: '1', label: 'Today' }, { value: '7', label: 'Last 7 days' },
  { value: '30', label: 'Last 30 days' }, { value: 'all', label: 'All time' }];
const sorts = [{ value: 'recent', label: 'Recently played' }, { value: 'plays', label: 'Most played' },
  { value: 'title', label: 'A–Z' }];
const initial = { view: 'overview', days: '30', sort: 'recent', offset: 0 };
const limit = 24;
const count = (n, name) => n + ' ' + name + (n === 1 ? '' : 's');
const kind = row => row.key.split(':')[0];
const minutes = ms => {
  const total = Math.round(ms / 60000);
  return (total >= 60 ? Math.floor(total / 60) + 'h ' : '') + total % 60 + 'm';
};
const day = iso => {
  if (!iso) return 'Unplayed';
  const date = new Date(iso);
  if (date.toDateString() === new Date().toDateString()) return 'Today';
  return date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
};
const time = iso => new Date(iso).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
const api = '/api/v1/music/';

function useLibrary(request, navigation) {
  const [query, setQuery] = useState(navigation?.initial || initial);
  const [search, setSearch] = useState(query.q || '');
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState('');
  const [undo, setUndo] = useState(null);
  const [revision, refresh] = useState(0);
  const stack = useRef([]);
  const update = patch => setQuery(old => ({ ...old, offset: 0, ...patch }));
  function go(next, push = true) {
    if (push) {
      stack.current.push(query);
      navigation?.push?.(next, query);
    }
    setSearch(next.q || '');
    setMessage('');
    setUndo(null);
    setData(null);
    setQuery(next);
  }
  function back() {
    if (navigation?.back && stack.current.length) navigation.back();
    else go(stack.current.pop() || initial, false);
  }
  useEffect(() => navigation?.onBack?.(() => {
    if (!stack.current.length) return false;
    go(stack.current.pop(), false);
    return true;
  }), [navigation]);
  useEffect(() => navigation?.subscribe?.(next => {
    stack.current.pop();
    go(next || initial, false);
  }), [navigation]);
  useEffect(() => {
    if (search === (query.q || '')) return undefined;
    const timer = setTimeout(() => update({ q: search }), 250);
    return () => clearTimeout(timer);
  }, [search, query.q]);
  useEffect(() => {
    let active = true;
    setError('');
    request(api + 'library/', { query: { ...query, limit } }).then(result => {
      if (active) setData(result);
    }).catch(reason => {
      if (active) setError(reason.message || 'Could not load music.');
    });
    return () => { active = false; };
  }, [query, request, revision]);

  async function save(row, action) {
    if (pending) return;
    setPending(true);
    setMessage('');
    try {
      if (action === 'favourite') {
        await request(api + 'library/', { method: 'POST', json: { key: row.key, favourite: !row.favourite } });
      } else if (action === 'log') {
        const result = await request(api + 'songs/plays/', { method: 'POST',
          json: { album_id: row.album, track_id: row.track } });
        setUndo({ key: row.key, date: result.end_date });
        setMessage('Listen logged.');
      } else {
        await request(api + 'tracks/' + row.track + '/plays/' + data.rows[0].history + '/', { method: 'DELETE' });
        setUndo(null);
        setMessage('Listen removed.');
      }
      refresh(n => n + 1);
    } catch (reason) {
      setMessage(reason.message || 'Could not save. Try again.');
    } finally {
      setPending(false);
    }
  }
  const canUndo = undo && undo.key === data?.item?.key && data.rows?.[0]?.history &&
    Date.parse(undo.date) === Date.parse(data.rows[0].played);
  return { data, query, update, go, back, search, setSearch, error, message, pending, save, canUndo,
    retry: () => refresh(n => n + 1) };
}

/** Shared library presentation. Adapters own session, browser history and image URLs. */
export function MusicLibrary({ request, navigation, palette, resolveImage, onAdvanced }) {
  const [width, measure] = useState(0);
  const { data, query, update, go, back, search, setSearch, error, message, pending, save, canUndo, retry } =
    useLibrary(request, navigation);
  const { view, sort, days, detail, offset, section } = query;
  const overview = view === 'overview' && !detail;
  const history = view === 'history' && !detail;
  const compact = width < 680;
  const columns = width >= 900 ? 6 : width >= 680 ? 5 : width >= 475 ? 4 : width >= 295 ? 3 : 2;
  const size = Math.max(72, Math.floor((width - 12 * (columns - 1)) / columns));
  const colors = { ...palette,
    ghost: { background: 'transparent', pressed: palette.surfaceStrong, hovered: palette.surfaceMuted,
      text: palette.textSecondary, border: palette.border },
    placeholder: palette.surfaceMuted, surfaceHover: palette.surfaceStrong,
    accentText: palette.accentText || palette.accentContrast };
  const primary = { color: colors.text };
  const muted = { color: colors.textMuted };
  const home = (target, order = 'recent') => go({ ...initial, view: target, sort: order, days });
  const open = key => { if (key !== detail) go({ view, days, sort, detail: key, offset: 0 }); };
  const seeAll = field => data[field + '_count'] > limit ?
    link('View all →', () => go({ ...query, offset: 0, section: field })) : null;
  const pick = (label, field, value, options) => <SelectField label={label} labelHidden value={value}
    options={options} palette={colors} onChange={event => update({ [field]: event.target.value })} />;
  const range = pick('Listening period', 'days', days, periods);
  const link = (label, onPress) => <Button tone="ghost" label={label} onPress={onPress} palette={colors} />;
  const heart = row => <IconButton label={(row.favourite ? 'Unfavourite ' : 'Favourite ') + row.title}
    icon={row.favourite ? actionIcons.heartFilled : actionIcons.heart} toggled={row.favourite}
    disabled={pending} onPress={() => save(row, 'favourite')} size={40}
    palette={{ ...colors, surface: 'transparent', text: row.favourite ? colors.favorite || colors.accent : colors.textMuted }} />;
  function artwork(row, dimension) {
    const round = kind(row) === 'artist';
    const frame = { width: dimension, height: dimension, borderRadius: round ? dimension / 2 : 9 };
    if (round && !row.image) return <View style={[styles.initials, frame, { backgroundColor: colors.surfaceStrong }]}>
      <Text style={[dimension > 60 ? textRoles.sectionTitle : textRoles.secondary, primary]}>
        {row.title.split(/\s+/).slice(0, 2).map(word => word[0]).join('').toUpperCase()}
      </Text>
    </View>;
    return <ArtworkImage src={row.image ? resolveImage(row.image) : null} variant="music" style={frame} palette={colors} />;
  }
  function credits(row) {
    if (!row.artists?.length) return null;
    return <Text style={[textRoles.caption, muted]} numberOfLines={detail ? undefined : 2}>
      {row.artists.map((key, i) => <Text key={key} accessibilityRole="link" onPress={() => open(key)}>
        {i ? ', ' : ''}{data.credits[key]}</Text>)}
    </Text>;
  }
  function grid(entries, shelf = false) {
    const tiles = entries.map(row => {
      const artist = kind(row) === 'artist';
      const dimension = shelf ? Math.max(103, size) : size;
      return <View key={row.key} style={[styles.tile, { width: dimension }]}>
        <Pressable accessibilityRole="link" accessibilityLabel={row.title} onPress={() => open(row.key)}
          style={({ pressed, hovered }) => ({ gap: 8, opacity: pressed || hovered ? 0.8 : 1 })}>
          {artwork(row, dimension)}
          <Text numberOfLines={2} style={[textRoles.body, styles.strong, primary, artist && styles.center]}>{row.title}</Text>
        </Pressable>
        {kind(row) === 'track' ? credits(row) : <Text style={[textRoles.caption, muted, artist && styles.center]}>
          {artist ? count(row.tracks, 'track') + ' · ' + count(row.plays, 'play') : row.kind + ' · ' + count(row.tracks, 'track')}
        </Text>}
      </View>;
    });
    return shelf ? <ScrollRow gap={12} palette={colors}>{tiles}</ScrollRow> : <View style={styles.grid}>{tiles}</View>;
  }
  function line(row, rank) {
    const artist = kind(row) === 'artist';
    return <View key={row.history || row.key} style={{ borderBottomColor: colors.border, borderBottomWidth: StyleSheet.hairlineWidth }}>
      <CardRow leading={<View style={styles.leading}>{rank && !artist ? <Text style={[textRoles.caption, muted]}>{rank}</Text> : null}
        <Pressable accessibilityRole="link" accessibilityLabel={row.title} onPress={() => open(row.key)}>
          {artwork(row, 44)}
        </Pressable></View>}
        trailing={<View style={styles.trailing}>
          {!compact && !rank && row.album ? <Text accessibilityRole="link" numberOfLines={1}
            onPress={() => open('album:' + row.album)} style={[styles.album, textRoles.secondary, muted]}>{row.release}</Text> : null}
          <View style={styles.end}><Text style={[textRoles.secondary, primary]}>
            {row.played ? time(row.played) : count(row.plays, 'play')}
          </Text>{!rank && !row.played ? <Text style={[textRoles.caption, muted]}>{day(row.last)}</Text> : null}</View>
          {!artist && !row.played ? heart(row) : null}
        </View>}>
        <Text accessibilityRole="link" onPress={() => open(row.key)} style={[textRoles.body, styles.strong, primary]}>{row.title}</Text>
        {artist ? <Text style={[textRoles.caption, muted]}>{count(row.tracks, 'track')}</Text> : credits(row)}
      </CardRow>
    </View>;
  }
  function dashboard() {
    const { stats, recent, albums, top, most } = data;
    const metrics = [[stats.plays, 'Plays'], [stats.timed ? minutes(stats.duration) : '—', 'Est. listening'],
      [stats.tracks, 'Tracks'], [stats.artists, 'Artists']];
    return <>
      <PageSection title="Listening activity" palette={colors} actions={range}>
        <View style={[styles.stats, { backgroundColor: colors.surface }]}>
          {metrics.map(([value, label]) => <View key={label} style={[styles.stat, { width: width < 480 ? '50%' : '25%' }]}>
            <Text style={[textRoles.metric, primary]}>{value}</Text><Text style={[textRoles.secondary, muted]}>{label}</Text>
          </View>)}
        </View>
        {stats.timed < stats.plays ? <Text style={[textRoles.caption, muted]}>
          Duration available for {stats.timed} of {stats.plays} plays.
        </Text> : null}
      </PageSection>
      {recent.length ? <>
        <PageSection title="Recently played" actions={link('History →', () => home('history'))} palette={colors}>
          {grid(recent, true)}
        </PageSection>
        <View style={[styles.sections, !compact && styles.side]}>
          <View style={styles.column}><PageSection title="Top artists" actions={link('View all →', () => home('artists', 'plays'))} palette={colors}>
            <View>{top.map((a, i) => line(a, i + 1))}</View>
          </PageSection></View>
          <View style={styles.column}><PageSection title="Most played" actions={link('View all →', () => home('tracks', 'plays'))} palette={colors}>
            <View>{most.map((r, i) => line(r, i + 1))}</View>
          </PageSection></View>
        </View>
      </> : <PageState state="empty" palette={colors} empty={{ title: 'No listens in this period', body: 'Try a longer period or log a listen from Tracks.' }} />}
      {albums.length ? <PageSection title="Albums in your library" actions={link('View all →', () => home('albums'))} palette={colors}>
        {grid(albums, true)}
      </PageSection> : null}
    </>;
  }
  function rows() {
    if (!data.rows.length) return <PageState state="empty" palette={colors}
      empty={{ title: 'Nothing here yet', body: 'Try another period or clear your filters.' }} />;
    if (section || (!detail && ['artists', 'albums'].includes(view))) return grid(data.rows);
    return <View>{data.rows.map((row, i) => <React.Fragment key={row.history || row.key}>
      {row.played && (!i || day(data.rows[i - 1].played) !== day(row.played)) ?
        <Title size="compact" color={colors.textSecondary} style={styles.day}>{day(row.played)}</Title> : null}
      {line(row)}
    </React.Fragment>)}</View>;
  }
  function profile(row) {
    const track = kind(row) === 'track';
    return <View style={styles.hero}>
      {artwork(row, Math.min(size, 164))}
      <View style={styles.info}>
        <Text style={[textRoles.caption, muted]}>{row.kind || (track ? 'Track' : 'Artist')} · In your library</Text>
        <Title size={compact ? 'sheet' : 'page'} color={colors.text}>{row.title}</Title>
        {credits(row)}
        {track && row.album ? <Text accessibilityRole="link" style={{ color: colors.accent }} onPress={() => open('album:' + row.album)}>{row.release}</Text> : null}
        <Text style={[textRoles.secondary, muted]}>{track ? (row.duration ? Math.floor(row.duration / 60000) + ':' + String(Math.floor(row.duration / 1000) % 60).padStart(2, '0') + ' · ' : '') : count(row.tracks, 'track') + ' · '}{count(row.plays, 'play')}</Text>
        <View style={styles.tools}>{heart(row)}
          {track && row.track && row.album ? <Button label="Log listen" tone="surface" palette={colors}
            disabled={pending} onPress={() => save(row, 'log')} /> : null}
          {canUndo ? link('Undo', () => save(row, 'undo')) : null}
        </View>
      </View>
    </View>;
  }
  return <View style={styles.sections} onLayout={event => measure(event.nativeEvent.layout.width)} testID="music-library">
    <PageHeading title="Music" actions={link('Advanced library', onAdvanced)} palette={colors} />
    <Tabs items={tabs} label="Music" selected={view} onSelect={key => home(key)} palette={colors} />
    {detail ? <View style={styles.tools}>{link('← Back', back)}</View> : null}
    {!overview && !detail ? <View style={styles.filters}>
      <View style={styles.tools}>
        <View style={styles.search}><TextField label={'Search ' + view} placeholder={'Search ' + view + '…'} labelHidden
          value={search} onChangeText={setSearch} palette={colors} /></View>
        {history ? null : pick('Sort by', 'sort', sort, sorts)}
        {history || sort === 'plays' ? range : null}
        {!history ? <Button tone={query.liked === '1' ? 'primary' : 'surface'} label="Favourites" icon={actionIcons.heart}
          onPress={() => update({ liked: query.liked === '1' ? '0' : '1' })} palette={colors} /> : null}
      </View>
      {data?.kinds?.length ? <View style={styles.tools}>
        {['', ...data.kinds].map(group => <Button key={group} palette={colors} label={group || 'All'}
          tone={(query.kind || '') === group ? 'primary' : 'surface'} onPress={() => update({ kind: group })} />)}
      </View> : null}
    </View> : null}
    {message ? <Text accessibilityLiveRegion="polite" style={[textRoles.body, primary]}>{message}</Text> : null}
    {error ? <PageState state="error" error={{ body: error }} onRetry={retry} palette={colors} />
      : !data ? <PageState state="loading" palette={colors} /> : overview ? dashboard() : <>
        {data.item ? profile(data.item) : null}
        <PageSection title={section === 'albums' ? 'Albums & releases' : section === 'collaborators' ? 'Collaborators' : detail ? (kind(data.item) === 'track' ? 'Listening history' : 'Your tracks') :
          view === 'history' ? count(data.count, 'listen') : count(data.count, view.slice(0, -1))} palette={colors}>{rows()}</PageSection>
        {data.count > limit ? <View style={styles.tools}>
          <IconButton icon={actionIcons.chevronLeft} disabled={!offset} label="Previous" palette={colors} onPress={() => update({ offset: offset - limit })} />
          <Text style={muted}>{offset + 1}–{offset + data.rows.length} of {data.count}</Text>
          <IconButton icon={actionIcons.chevronRight} disabled={offset + limit >= data.count} label="Next" palette={colors} onPress={() => update({ offset: offset + limit })} />
        </View> : null}
        {data.albums?.length ? <PageSection title="Albums & releases" actions={seeAll('albums')} palette={colors}>{grid(data.albums)}</PageSection> : null}
        {data.collaborators?.length ? <PageSection title="Collaborators" actions={seeAll('collaborators')} palette={colors}>{grid(data.collaborators)}</PageSection> : null}
      </>}
  </View>;
}

const styles = StyleSheet.create({
  sections: { gap: 22, minWidth: 0 },
  side: { flexDirection: 'row', alignItems: 'flex-start' },
  column: { flex: 1, minWidth: 0 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 12, rowGap: 22 },
  tile: { gap: 4 },
  center: { textAlign: 'center' },
  initials: { alignItems: 'center', justifyContent: 'center' },
  strong: { fontWeight: '600' },
  leading: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  trailing: { flexDirection: 'row', gap: 6, alignItems: 'center' },
  end: { alignItems: 'flex-end', gap: 2 },
  album: { width: 140 },
  stats: { flexDirection: 'row', flexWrap: 'wrap', borderRadius: 12, paddingVertical: 10 },
  stat: { paddingHorizontal: 18, paddingVertical: 9, gap: 3 },
  hero: { flexDirection: 'row', alignItems: 'center', gap: 18 },
  info: { flex: 1, minWidth: 0, gap: 5 },
  filters: { gap: 10 },
  tools: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, alignItems: 'center' },
  search: { minWidth: 165, flexGrow: 1 },
  day: { marginVertical: 12 },
});
