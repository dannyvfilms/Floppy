import React, { useCallback, useEffect, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { ArtworkImage } from './ArtworkImage';
import { Button } from './Button';
import { CardRow } from './CardRow';
import {
  DisclosureRow, GroupNote, GroupedRow, GroupedSelectRow, RowGroup, RowMenu,
} from './GroupedRows';
import { Icon } from './Icon';
import { IconButton } from './IconButton';
import { RatingSheet } from './RatingSheet';
import { Spinner } from './Spinner';
import { TextField } from './TextField';
import { Title } from './Title';
import { TrackDateRow } from './TrackDateRow';
import { actionIcons } from './actionIcons';
import { textRoles } from './textRoles';
import {
  DEFAULT_LABELS, countable, dateSpan, episodeChoices, fill, formatDay, openQuestion, playName, playState,
  playsText, recordItem, showTitle, slices, splitGroups,
} from './netflixTriageModel';

// The Netflix review: what the import could not settle on its own. One entry is
// one title, never one play. Entries Floppy has a good guess for sit on top and
// are added together; the rest open a sheet that asks one thing.
// Props only: the web island and the native screen supply the transport.
//
// transport: { load(), loadGroup(id), preview(body), search(query, mediaType),
//              apply(items), dismiss(ids), restore(ids), history(), rematch() }

const TWO_COLUMNS_FROM = 600;
const PLAY_PAGE = 30;
const COUNTED_CHOICES = 4;

function Poster({ image, title, palette }) {
  return <ArtworkImage src={image} title={title} palette={{ ...palette, placeholder: palette.surfaceStrong }} style={styles.poster} />;
}

function Meta({ children, palette, tone, lines = 1 }) {
  return <Text numberOfLines={lines} style={[textRoles.secondary, { color: tone ? palette[tone] : palette.textMuted }]}>{children}</Text>;
}

function TitleEntry({ group, onOpen, onAdd, onSkip, labels, palette }) {
  const { match, ready, count } = group;
  const title = match ? showTitle(match) : group.name;
  const plays = ready.length && ready.length < count
    ? fill(labels.fits, { fits: ready.length, count }) : playsText(count, labels);
  const renamed = match && match.title.toLowerCase() !== group.name.toLowerCase();
  const actions = [
    ready.length ? { label: fill(labels.add, { count: ready.length }), onPress: onAdd } : null,
    { label: match ? labels.edit : labels.choose, onPress: () => onOpen() },
    match ? { label: labels.change, onPress: () => onOpen(true) } : null,
    { label: labels.skip, onPress: onSkip },
  ].filter(Boolean);
  return <View style={styles.entry}>
    <View style={styles.grow}>
      <CardRow flush accessibilityRole="button" accessibilityLabel={`${title}, ${plays}`} onPress={() => onOpen()}
        leading={<Poster image={match?.image} title={title} palette={palette} />}>
        <Text numberOfLines={2} style={[textRoles.cardTitle, { color: palette.text }]}>{title}</Text>
        <Meta palette={palette}>{[plays, dateSpan(group)].filter(Boolean).join(' · ')}</Meta>
        {ready.length ? renamed ? <Meta palette={palette}>{`Netflix: ${group.name}`}</Meta> : null
          : <Meta palette={palette} tone="warning">{labels[`reason_${openQuestion(group)}`] || labels.reason_unknown}</Meta>}
      </CardRow>
    </View>
    <RowMenu actions={actions} label={`${labels.more}: ${title}`} closeLabel={labels.close} palette={palette} />
  </View>;
}

function Section({ title, accessory, columns, children, palette }) {
  return <View style={styles.section}>
    <View style={styles.sectionHead}>
      <View style={styles.grow}><Title color={palette.text} style={textRoles.sectionTitle}>{title}</Title></View>
      {accessory}
    </View>
    <View style={styles.grid}>
      {React.Children.map(children, child => <View style={columns > 1 ? styles.half : styles.full}>{child}</View>)}
    </View>
  </View>;
}

// One title to choose: its poster, kind, year and how many of the plays it explains.
function Choice({ show, selected, note, onPress, labels, palette }) {
  const kind = show.mediaType === 'movie' ? labels.movie : labels.tv;
  return <CardRow flush accessibilityRole="button" accessibilityState={{ selected }} onPress={onPress}
    accessibilityLabel={[showTitle(show), kind, note].filter(Boolean).join(', ')}
    leading={<Poster image={show.image} title={show.title} palette={palette} />}
    trailing={selected ? <Icon spec={actionIcons.check} size={20} color={palette.accent} /> : null}>
    <Text numberOfLines={2} style={[textRoles.cardTitle, { color: palette.text }]}>{show.title}</Text>
    <Meta palette={palette}>{[kind, show.year, note].filter(Boolean).join(' · ')}</Meta>
  </CardRow>;
}

function TitlePicker({ group, choice, onPick, transport, labels, palette }) {
  const [query, setQuery] = useState(group.name);
  const [results, setResults] = useState(group.candidates || []);
  const [state, setState] = useState('idle');
  const [fits, setFits] = useState({});

  const search = useCallback(async text => {
    if (!text.trim()) return;
    setState('busy');
    try {
      const kinds = group.kind === 'show' ? ['tv', 'movie'] : ['movie', 'tv'];
      const found = await Promise.all(kinds.map(kind => transport.search(text.trim(), kind)));
      setResults(found.flatMap(answer => answer.results || []));
      setState(found.every(answer => answer.unavailable) ? 'unavailable' : 'done');
    } catch {
      setState('unavailable');
    }
  }, [group.kind, transport]);

  useEffect(() => { if (!results.length) search(query); }, []);

  // How many of the plays each show explains is what tells same-name shows apart.
  useEffect(() => {
    let live = true;
    (async () => {
      const shows = group.kind === 'show' ? results.filter(show => show.mediaType === 'tv').slice(0, COUNTED_CHOICES) : [];
      for (const show of shows.length > 1 ? shows : []) {
        try {
          const answer = await transport.preview({ group: group.id, tmdb_id: Number(show.id), media_type: 'tv', count_only: true });
          if (!live) return;
          setFits(current => ({ ...current, [show.id]: answer.fits }));
        } catch { return; /* the count is a hint; every title can still be chosen */ }
      }
    })();
    return () => { live = false; };
  }, [results]);

  return <View style={styles.picker}>
    <TextField label={labels.search} value={query} palette={palette} onChange={event => setQuery(event.target.value)}
      onSubmitEditing={() => search(query)}
      trailing={<IconButton icon={actionIcons.search} label={labels.search} busy={state === 'busy'} shape="square"
        palette={{ ...palette, surface: 'transparent', surfaceHover: palette.surfaceMuted }} onPress={() => search(query)} />} />
    {state === 'unavailable' ? <GroupNote tone="danger" palette={palette}>{labels.unavailable}</GroupNote> : null}
    {state === 'done' && !results.length ? <GroupNote tone="muted" palette={palette}>{labels.noResults}</GroupNote> : null}
    {results.map(show => <Choice key={`${show.mediaType}-${show.id}`} show={show} labels={labels} palette={palette}
      selected={choice?.id === show.id && choice?.mediaType === show.mediaType}
      note={fits[show.id] === undefined || show.mediaType !== 'tv' ? '' : fill(labels.fits, { fits: fits[show.id], count: group.count })}
      onPress={() => onPick(show)} />)}
  </View>;
}

function PlayRow({ row, group, alone, choice, state, result, episodes, edit, onEdit, dateOpen, onDateOpen, renderPicker, labels, palette }) {
  const name = playName(row.title, group.name);
  const day = formatDay(row.watchedAt);
  const choices = choice.mediaType === 'tv' ? episodeChoices(episodes, state.season ?? result?.season, labels) : null;
  const picked = choices && [...choices.options, ...choices.customOptions].find(option => option.value === state.value);
  // A film has no episode to pick, so its date is the whole question.
  const dateLabel = choices || alone ? labels.date : name;
  return <View>
    {choices ? <GroupedSelectRow label={name} detail={day} value={state.value} palette={palette} renderPicker={renderPicker}
      placeholder={labels.chooseEpisode} displayValue={picked?.displayLabel} popover
      options={renderPicker && !state.value ? [{ value: '', label: labels.chooseEpisode }, ...choices.options] : choices.options}
      customOptions={choices.customOptions} customLabel={labels.otherEpisodes} searchPlaceholder={labels.searchEpisodes}
      onChange={event => onEdit({ episode: event.target.value })} /> : null}
    {!row.watchedAt && !state.skip ? <TrackDateRow label={dateLabel} value={edit.date || ''} trackTime={false} palette={palette}
      mode={dateOpen ? 'date' : null} onModeChange={onDateOpen}
      onChange={value => onEdit({ date: value.slice(0, 10) })} /> : null}
  </View>;
}

function PlaysSheet({ group, startSearching, onClose, onDone, transport, renderSheet, renderPicker, labels, palette }) {
  const [rows, setRows] = useState(null);
  const [choice, setChoice] = useState(group.match);
  const [preview, setPreview] = useState(null);
  const [edits, setEdits] = useState({});
  const [searching, setSearching] = useState(startSearching || !group.match);
  const [readyOpen, setReadyOpen] = useState(false);
  const [shown, setShown] = useState(PLAY_PAGE);
  const [openDate, setOpenDate] = useState(null);
  const [numbered, setNumbered] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const pick = useCallback(async (show, options = {}) => {
    setChoice(show);
    setSearching(false);
    setEdits({});
    setError('');
    setNumbered(options.start_episode ? options.season : null);
    setPreview(null);
    try {
      setPreview(await transport.preview({ group: group.id, tmdb_id: Number(show.id), media_type: show.mediaType, ...options }));
    } catch {
      setError(labels.failed);
    }
  }, [group.id, transport, labels]);

  useEffect(() => {
    transport.loadGroup(group.id).then(answer => setRows(answer.rows), () => setError(labels.failed));
    if (group.match) pick(group.match).then(() => setSearching(Boolean(startSearching)));
  }, []);

  const results = Object.fromEntries((preview?.rows || []).map(result => [result.id, result]));
  const plays = preview && rows ? rows.map(row => ({
    row, result: results[row.id], state: playState(row, choice, results[row.id], edits[row.id]),
  })) : [];
  const toFix = plays.filter(play => !play.result?.ok);
  const settled = plays.filter(play => play.result?.ok);
  const adding = plays.filter(play => play.state.ok);
  const skipping = plays.filter(play => play.state.skip);
  const seasons = [...new Set((preview?.episodes || []).map(episode => episode.season))];
  const canCount = numbered !== null || countable(preview?.rows || []);

  async function commit() {
    setBusy(true);
    setError('');
    try {
      const failed = [];
      for (const slice of slices(adding)) {
        const answer = await transport.apply(slice.map(({ row, state }) => recordItem(row, choice, state)));
        failed.push(...answer.errors);
      }
      if (skipping.length) await transport.dismiss(skipping.map(({ row }) => row.id));
      onDone({
        added: adding.length - failed.length,
        failed: failed.length,
        skipped: skipping.map(({ row }) => row.id),
        name: group.name,
      });
    } catch {
      setError(labels.failed);
      setBusy(false);
    }
  }

  const playRow = ({ row, result, state }) => <PlayRow key={row.id} row={row} alone={plays.length === 1} result={result} state={state} group={group}
    choice={choice} episodes={preview.episodes} edit={edits[row.id] || {}} labels={labels} palette={palette} renderPicker={renderPicker}
    dateOpen={openDate === row.id} onDateOpen={mode => setOpenDate(mode ? row.id : null)}
    onEdit={change => setEdits(current => ({ ...current, [row.id]: { ...current[row.id], ...change } }))} />;

  return <RatingSheet renderSheet={renderSheet} open title={group.name} palette={palette}
    subtitle={[playsText(group.count, labels), dateSpan(group)].filter(Boolean).join(' · ')}
    onClose={onClose} cancelLabel={labels.cancel} closeLabel={labels.close}
    primaryLabel={adding.length ? fill(labels.add, { count: adding.length }) : skipping.length ? labels.skip : labels.addNone}
    primaryPendingLabel={labels.adding} onPrimary={commit} primaryBusy={busy} primaryDisabled={!adding.length && !skipping.length}>
    {error ? <View style={styles.message}>
      <View style={styles.grow}><GroupNote tone="danger" palette={palette}>{error}</GroupNote></View>
      {!preview && choice ? <Button tone="surface" label={labels.retry} onPress={() => pick(choice)} /> : null}
    </View> : null}
    {searching ? <TitlePicker group={group} choice={choice} onPick={show => pick(show)} transport={transport} labels={labels} palette={palette} />
      : <View style={styles.chosen}>
        <View style={styles.grow}>
          <CardRow flush leading={<Poster image={choice.image} title={choice.title} palette={palette} />}>
            <Text numberOfLines={2} style={[textRoles.cardTitle, { color: palette.text }]}>{choice.title}</Text>
            <Meta palette={palette}>{[choice.mediaType === 'movie' ? labels.movie : labels.tv, choice.year].filter(Boolean).join(' · ')}</Meta>
          </CardRow>
        </View>
        {/* A Button keeps to the top of a row by itself; the View lets the row center it. */}
        <View><Button tone="surface" label={labels.change} onPress={() => setSearching(true)} /></View>
      </View>}
    {!searching && !error && !(preview && rows) ? <View style={styles.loading} accessibilityLabel={labels.loading}>
      <Spinner size={24} color={palette.accent} />
    </View> : null}
    {!searching && canCount ? <RowGroup palette={palette}>
      {numbered === null ? <GroupedRow label={labels.order} tone="accent" palette={palette}
        onPress={() => pick(choice, { season: seasons[0] || 1, start_episode: 1 })} />
        : <GroupedSelectRow label={labels.season} value={String(numbered)} palette={palette} renderPicker={renderPicker} popover
          options={seasons.map(season => ({ value: String(season), label: String(season) }))}
          onChange={event => pick(choice, { season: Number(event.target.value), start_episode: 1 })} />}
    </RowGroup> : null}
    {!searching && toFix.length ? <RowGroup title={labels.toFix} note={plays.length > 1 ? labels.leftHelp : undefined} palette={palette}>
      {toFix.slice(0, shown).map(playRow)}
      {toFix.length > shown ? <GroupedRow label={labels.showMore} tone="accent" palette={palette}
        onPress={() => setShown(count => count + PLAY_PAGE)} /> : null}
    </RowGroup> : null}
    {!searching && settled.length && choice.mediaType === 'tv' ? <RowGroup palette={palette}>
      <DisclosureRow label={`${labels.ready} · ${playsText(settled.length, labels)}`} open={readyOpen} palette={palette}
        onPress={() => setReadyOpen(open => !open)}>
        {settled.slice(0, shown).map(playRow)}
        {settled.length > shown ? <GroupedRow label={labels.showMore} tone="accent" palette={palette}
          onPress={() => setShown(count => count + PLAY_PAGE)} /> : null}
      </DisclosureRow>
    </RowGroup> : null}
  </RatingSheet>;
}

function HistorySheet({ onClose, onRestored, transport, renderSheet, labels, palette }) {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => { transport.history().then(answer => setRows(answer.rows), () => setError(labels.failed)); }, []);
  async function restore(row) {
    try {
      await transport.restore([row.id]);
      setRows(current => current.filter(other => other.id !== row.id));
      onRestored();
    } catch {
      setError(labels.failed);
    }
  }
  const outcome = row => (row.skipped ? labels.historySkipped
    : [row.addedAs, row.episodeNumber ? `S${row.seasonNumber} E${row.episodeNumber}` : ''].filter(Boolean).join(' · '));
  return <RatingSheet renderSheet={renderSheet} open title={labels.history} subtitle={labels.historyNote} onClose={onClose}
    closeLabel={labels.close} palette={palette}>
    {error ? <GroupNote tone="danger" palette={palette}>{error}</GroupNote> : null}
    {!rows && !error ? <View style={styles.loading}><Spinner size={24} color={palette.accent} /></View> : null}
    {rows ? <RowGroup palette={palette}>
      {rows.length ? rows.map(row => <GroupedRow key={row.id} label={row.title} palette={palette}
        detail={[outcome(row), formatDay(row.watchedAt)].filter(Boolean).join(' · ')}>
        {row.skipped ? <Button tone="surface" label={labels.restore}
          accessibilityLabel={`${labels.restore}: ${row.title}`} onPress={() => restore(row)} /> : null}
      </GroupedRow>) : <GroupedRow label={labels.historyEmpty} palette={palette} />}
    </RowGroup> : null}
  </RatingSheet>;
}

export function NetflixTriage({ transport, labels: suppliedLabels, palette, renderSheet, renderPicker }) {
  const labels = { ...DEFAULT_LABELS, ...suppliedLabels };
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [width, setWidth] = useState(0);
  const [open, setOpen] = useState(null);
  const [history, setHistory] = useState(false);
  const [progress, setProgress] = useState(null);
  const [notice, setNotice] = useState(null);

  const load = useCallback(async () => {
    try {
      setData(await transport.load());
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, [transport]);
  useEffect(() => { load(); }, [load]);

  // Each step answers in the page, so nothing interrupts the next one.
  async function run(action) {
    try {
      setNotice(await action());
    } catch {
      setNotice({ text: labels.failed, tone: 'danger' });
    } finally {
      setProgress(null);
      await load();
    }
  }

  const outcome = ({ added = 0, failed: lost = 0, skipped = [], name = '' }) => ({
    text: [
      added ? fill(labels.added, { plays: playsText(added, labels) }) : '',
      lost ? fill(labels.someFailed, { plays: playsText(lost, labels) }) : '',
      skipped.length ? fill(labels.skipped, { name: added ? playsText(skipped.length, labels) : name }) : '',
    ].filter(Boolean).join(' '),
    tone: lost ? 'danger' : 'success',
    undo: skipped.length ? skipped : null,
  });

  const add = items => run(async () => {
    let done = 0;
    let lost = 0;
    for (const slice of slices(items)) {
      setProgress({ done, count: items.length });
      const answer = await transport.apply(slice);
      done += slice.length;
      lost += answer.errors.length;
    }
    return outcome({ added: items.length - lost, failed: lost });
  });

  const skip = group => run(async () => {
    const { rows } = await transport.loadGroup(group.id);
    const { dismissed } = await transport.dismiss(rows.map(row => row.id));
    return outcome({ skipped: dismissed, name: group.name });
  });

  const undo = ids => run(async () => { await transport.restore(ids); return null; });

  if (!data) return failed ? <View style={styles.empty}>
    <GroupNote flush tone="danger" palette={palette}>{labels.failed}</GroupNote>
    <Button tone="surface" label={labels.retry} onPress={load} />
  </View> : <View style={styles.loading} accessibilityLabel={labels.loading}><Spinner size={24} color={palette.accent} /></View>;

  const { likely, needs } = splitGroups(data.groups);
  const ready = likely.flatMap(group => group.ready);
  const columns = width >= TWO_COLUMNS_FROM ? 2 : 1;
  const entries = groups => groups.map(group => <TitleEntry key={group.id} group={group} labels={labels} palette={palette}
    onOpen={searching => setOpen({ group, searching })} onAdd={() => add(group.ready)} onSkip={() => skip(group)} />);

  // Keyed so it mounts apart from the loading view: a reused view never reports its width on the web.
  return <View key="page" style={styles.page} onLayout={event => setWidth(event.nativeEvent.layout.width)}>
    <View style={styles.summary}>
      <View style={styles.grow}>
        {notice?.text ? <GroupNote flush tone={notice.tone} palette={palette}>{notice.text}</GroupNote>
          : <Meta palette={palette}>{data.total ? playsText(data.total, labels) : ' '}</Meta>}
      </View>
      {notice?.undo ? <View><Button tone="surface" label={labels.undo} onPress={() => undo(notice.undo)} /></View> : null}
      <RowMenu label={labels.more} closeLabel={labels.close} palette={palette} actions={[
        data.total ? { label: labels.rematch, onPress: () => run(async () => { await transport.rematch(); return { text: labels.rematchQueued, tone: 'success' }; }) } : null,
        { label: labels.history, onPress: () => setHistory(true) },
      ].filter(Boolean)} />
    </View>
    {failed && notice?.tone !== 'danger' ? <GroupNote flush tone="danger" palette={palette}>{labels.failed}</GroupNote> : null}
    {!data.total ? <View style={styles.empty}>
      <Icon spec={actionIcons.check} size={40} color={palette.textMuted} />
      <Title color={palette.text} style={textRoles.sectionTitle}>{labels.empty}</Title>
      <Meta palette={palette}>{labels.emptyDetail}</Meta>
    </View> : null}
    {likely.length ? <Section title={labels.likely} columns={columns} palette={palette}
      accessory={<View><Button busy={Boolean(progress)}
        label={fill(labels.addAll, { count: ready.length })}
        pendingLabel={progress ? fill(labels.progress, progress) : undefined} onPress={() => add(ready)} /></View>}>
      {entries(likely)}
    </Section> : null}
    {needs.length ? <Section title={labels.needs} columns={columns} palette={palette}>{entries(needs)}</Section> : null}
    {open ? <PlaysSheet key={open.group.id} group={open.group} startSearching={open.searching} transport={transport}
      renderSheet={renderSheet} renderPicker={renderPicker} labels={labels} palette={palette} onClose={() => setOpen(null)}
      onDone={result => { setOpen(null); setNotice(outcome(result)); load(); }} /> : null}
    {history ? <HistorySheet transport={transport} renderSheet={renderSheet} labels={labels} palette={palette}
      onClose={() => setHistory(false)} onRestored={load} /> : null}
  </View>;
}

const styles = StyleSheet.create({
  page: { gap: 16 },
  grow: { flex: 1, minWidth: 0 },
  summary: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 48, marginTop: -8 },
  section: { gap: 8, marginBottom: 16 },
  sectionHead: { flexDirection: 'row', alignItems: 'center', gap: 12, minHeight: 44 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', marginHorizontal: -12 },
  full: { width: '100%', paddingHorizontal: 12 },
  half: { width: '50%', paddingHorizontal: 12 },
  entry: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  poster: { width: 48, height: 72, borderRadius: 6 },
  picker: { gap: 8 },
  chosen: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  message: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  loading: { alignItems: 'center', paddingVertical: 48 },
  empty: { alignItems: 'center', gap: 8, paddingVertical: 48 },
});
