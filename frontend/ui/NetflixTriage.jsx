import React, { useCallback, useEffect, useState } from 'react';
import { Pressable, StyleSheet, Text, TextInput, View, useWindowDimensions } from 'react-native';
import { Icon } from './Icon';
import { actionIcons } from './actionIcons';
import {
  DEFAULT_LABELS, fill, filterGroups, groupName, isDate, pad, recordItem, rowState, showTitle, slices,
} from './netflixTriageModel';

// The Netflix review: parked rows grouped by show, one decision per group, and
// only the rows that still fail left to look at. Cards follow the media-details
// episode card (a panel on the left, circle actions on the right); the panel
// shows what Netflix reported because an unmatched row has no artwork.
// Props only: the web island and the native screen supply the transport.
//
// transport: { load(), loadGroup(id), preview(body), search(query, mediaType),
//              apply(items), dismiss(ids) }

const GROUP_PAGE = 20;
const ROW_PAGE = 50;
const FITS_FOR = 4;
const FILLS = { go: '#059669', no: '#dc2626', plain: '#475569' };

function Circle({ label, onPress, tone = 'plain', icon, text, badge, disabled, palette }) {
  const fillColor = tone === 'primary' ? palette.accentStrong : FILLS[tone];
  return <Pressable accessibilityRole="button" accessibilityLabel={label} accessibilityState={{ disabled: Boolean(disabled) }}
    disabled={disabled} onPress={onPress} style={[styles.circle, { backgroundColor: fillColor, opacity: disabled ? 0.4 : 1 }]}>
    {icon ? <Icon spec={icon} size={16} color="#ffffff" /> : <Text style={styles.circleText}>{text}</Text>}
    {badge ? <View style={[styles.badge, { backgroundColor: palette.text }]}>
      <Text style={[styles.badgeText, { color: palette.surface }]}>{badge}</Text>
    </View> : null}
  </Pressable>;
}

function Menu({ options, onPick, palette }) {
  return <View style={[styles.menu, { backgroundColor: palette.surfaceStrong, borderColor: palette.border }]}>
    {options.map(option => <Pressable key={String(option.value)} accessibilityRole="button" onPress={() => onPick(option.value)}
      style={styles.menuItem}><Text style={[styles.small, { color: palette.text }]}>{option.label}</Text></Pressable>)}
  </View>;
}

// A TMDB search with its results, used to choose a group's show or one row's title.
function Picker({ initialQuery, initialType, typeToggle, seed, fits, onSearch, onPick, labels, palette }) {
  const [query, setQuery] = useState(initialQuery);
  const [mediaType, setMediaType] = useState(initialType);
  const [results, setResults] = useState(seed.length ? seed : null);
  const [busy, setBusy] = useState(false);
  const [counts, setCounts] = useState({});

  const run = useCallback(async (text, type) => {
    if (!text.trim()) return;
    setBusy(true);
    try {
      setResults(await onSearch(text.trim(), type));
    } catch {
      setResults([]);
    } finally {
      setBusy(false);
    }
  }, [onSearch]);

  useEffect(() => { if (!seed.length) run(initialQuery, initialType); }, []);

  useEffect(() => {
    let live = true;
    (async () => {
      for (const show of (fits && results ? results.slice(0, FITS_FOR) : [])) {
        try {
          const count = await fits(show);
          if (live) setCounts(current => ({ ...current, [show.id]: count }));
        } catch { /* the count is a hint; picking still previews */ }
      }
    })();
    return () => { live = false; };
  }, [results]);

  const input = { color: palette.text, borderColor: palette.border, backgroundColor: palette.surface };
  return <View style={[styles.picker, { borderColor: palette.border, backgroundColor: palette.surfaceStrong }]}>
    <View style={styles.pickerBar}>
      <TextInput value={query} onChangeText={setQuery} onSubmitEditing={() => run(query, mediaType)}
        accessibilityLabel={labels.searchRow} style={[styles.input, styles.grow, input]} />
      {typeToggle ? <Pressable accessibilityRole="button" onPress={() => {
        const next = mediaType === 'movie' ? 'tv' : 'movie';
        setMediaType(next);
        run(query, next);
      }} style={[styles.button, { borderColor: palette.border }]}>
        <Text style={[styles.small, { color: palette.text }]}>{mediaType === 'movie' ? labels.movie : labels.tv}</Text>
      </Pressable> : null}
      <Pressable accessibilityRole="button" onPress={() => run(query, mediaType)}
        style={[styles.button, { borderColor: palette.border }]}>
        <Text style={[styles.small, { color: palette.text }]}>{busy ? labels.searching : labels.search}</Text>
      </Pressable>
    </View>
    {results && !results.length ? <Text style={[styles.small, styles.pad, { color: palette.textMuted }]}>{labels.noResults}</Text> : null}
    {(results || []).map(show => <Pressable key={`${show.mediaType}-${show.id}`} accessibilityRole="button"
      onPress={() => onPick(show)} style={[styles.result, { borderTopColor: palette.border }]}>
      <Text style={[styles.small, styles.grow, { color: palette.text }]}>{showTitle(show)}</Text>
      {counts[show.id] ? <Text style={[styles.small, { color: counts[show.id].fits ? palette.success : palette.danger }]}>
        {fill(labels.fits, counts[show.id])}
      </Text> : null}
    </Pressable>)}
  </View>;
}

function Row({ row, group, state, seasons, selected, edit, onSelect, onEdit, onDismiss, transport, labels, palette, wide }) {
  const [menu, setMenu] = useState(false);
  const [searching, setSearching] = useState(false);
  const [dateText, setDateText] = useState('');
  const muted = { color: palette.textMuted };
  const matched = state.show ? `${showTitle(state.show)}${state.mediaType === 'tv' && state.episode != null && state.season != null
    ? ` · S${pad(state.season)}E${pad(state.episode)}${state.episodeName ? ` · ${state.episodeName}` : ''}` : ''}` : '';
  return <View style={[styles.rowBlock, { borderTopColor: palette.border }]}>
    <View style={[styles.row, wide ? null : styles.rowNarrow]}>
      <Pressable accessibilityRole="checkbox" accessibilityLabel={`${labels.selectRow}: ${row.title}`}
        accessibilityState={{ checked: selected }} onPress={onSelect}
        style={[styles.check, { borderColor: palette.border, backgroundColor: selected ? palette.accentStrong : 'transparent' }]}>
        {selected ? <Icon spec={actionIcons.check} size={12} color="#ffffff" /> : null}
      </Pressable>
      <Text style={[styles.raw, wide ? styles.colReported : styles.grow, muted]}>{row.title}</Text>
      <View style={wide ? styles.colMatched : styles.full}>
        {matched ? <Text style={[styles.small, { color: palette.text }]}>{matched}</Text> : null}
        {state.problem ? <Text style={[styles.small, { color: palette.danger }]}>! {labels[`problem_${state.problem}`]}</Text> : null}
      </View>
      <View style={wide ? styles.colDate : styles.full}>
        {row.watchedAt ? <Text style={[styles.small, { color: palette.text }]}>{row.watchedAt}</Text>
          : <TextInput value={dateText} placeholder={row.rawDate} placeholderTextColor={palette.textMuted}
            accessibilityLabel={`${labels.watchedDate}: ${row.title}`}
            onChangeText={text => { setDateText(text); onEdit({ date: isDate(text) ? text : undefined }); }}
            style={[styles.input, { color: palette.text, borderColor: palette.danger, backgroundColor: palette.surface }]} />}
      </View>
      <View style={styles.rowActions}>
        {state.mediaType === 'tv' ? <>
          <Circle label={`${labels.season}: ${row.title}`} text={state.season != null ? `S${pad(state.season)}` : 'S–'}
            onPress={() => setMenu(open => !open)} palette={palette} />
          <TextInput value={edit.episode != null ? String(edit.episode) : state.episode != null ? String(state.episode) : ''}
            placeholder="E" placeholderTextColor="rgba(255, 255, 255, 0.7)" keyboardType="number-pad"
            accessibilityLabel={`${labels.episode}: ${row.title}`}
            onChangeText={text => onEdit({ episode: Number.parseInt(text, 10) || undefined })}
            style={[styles.episodeInput, { color: palette.text, backgroundColor: FILLS.plain }]} />
        </> : null}
        <Circle label={`${labels.searchRow}: ${row.title}`} icon={actionIcons.search} tone={state.show ? 'plain' : 'primary'}
          onPress={() => setSearching(open => !open)} palette={palette} />
        <Circle label={`${labels.dismissRow}: ${row.title}`} icon={actionIcons.x} tone="no" onPress={onDismiss} palette={palette} />
      </View>
    </View>
    {menu ? <Menu palette={palette} onPick={season => { setMenu(false); onEdit({ season: season ?? undefined }); }}
      options={[{ value: null, label: labels.auto }, ...seasons.map(season => ({ value: season, label: `${labels.season} ${season}` }))]} /> : null}
    {searching ? <Picker initialQuery={group.kind === 'show' ? group.name : row.title}
      initialType={row.candidates[0]?.mediaType || row.mediaType} typeToggle
      seed={group.kind === 'show' ? [] : row.candidates} onSearch={transport.search} labels={labels} palette={palette}
      onPick={pick => { setSearching(false); onEdit({ pick }); }} /> : null}
  </View>;
}

function Group({ group, transport, onChanged, onNotice, labels, palette, wide }) {
  const [open, setOpen] = useState(false);
  const [picking, setPicking] = useState(false);
  const [seasonMenu, setSeasonMenu] = useState(false);
  const [rows, setRows] = useState(null);
  const [choice, setChoice] = useState(null);
  const [matches, setMatches] = useState({});
  const [seasons, setSeasons] = useState([]);
  const [season, setSeason] = useState(null);
  const [edits, setEdits] = useState({});
  const [selected, setSelected] = useState({});
  const [showReady, setShowReady] = useState(false);
  const [limit, setLimit] = useState(ROW_PAGE);
  const [start, setStart] = useState('1');
  const [busy, setBusy] = useState('');
  const [note, setNote] = useState('');
  const [armed, setArmed] = useState(false);

  const loadRows = useCallback(async () => {
    if (rows) return rows;
    const loaded = (await transport.loadGroup(group.id)).rows;
    setRows(loaded);
    return loaded;
  }, [rows, group.id, transport]);

  const guarded = async work => {
    setNote('');
    try {
      await work();
    } catch (error) {
      setNote(error?.message || labels.failed);
    } finally {
      setBusy('');
    }
  };

  const preview = async (show, extra = {}) => {
    const result = await transport.preview({ group: group.id, tmdb_id: Number(show.id), ...extra });
    setSeasons(result.seasons || []);
    const found = Object.fromEntries(result.rows.map(match => [match.id, match]));
    setMatches(current => (extra.row_ids ? { ...current, ...found } : found));
    return result;
  };

  const choose = show => guarded(async () => {
    setPicking(false);
    setBusy(labels.loading);
    await loadRows();
    setChoice(show);
    setSeason(null);
    setEdits({});
    await preview(show);
    setOpen(true);
  });

  const states = (rows || []).map(row => ({ row, state: rowState(row, group, choice, matches[row.id], edits[row.id]) }));
  const ready = states.filter(entry => entry.state.ok);
  const failing = states.filter(entry => !entry.state.ok);
  const count = rows ? rows.length : group.count;
  const chosen = states.filter(entry => selected[entry.row.id]).map(entry => entry.row.id);

  const toggle = () => guarded(async () => {
    if (!open) await loadRows();
    setOpen(value => !value);
  });

  const forget = ids => {
    const gone = new Set(ids);
    const left = (rows || []).filter(row => !gone.has(row.id));
    setRows(left);
    setSelected({});
    onChanged(group.id, rows ? left.length : 0, ids.length);
  };

  const record = () => guarded(async () => {
    const items = ready.map(({ row, state }) => recordItem(row, state));
    const recorded = [];
    let errors = 0;
    for (const slice of slices(items)) {
      setBusy(fill(labels.recording, { done: recorded.length + errors, count: items.length }));
      const result = await transport.apply(slice);
      recorded.push(...result.recorded);
      errors += result.errors.length;
    }
    const message = [fill(labels.recorded, { count: recorded.length }),
      errors ? fill(labels.recordErrors, { count: errors }) : ''].filter(Boolean).join(' ');
    onNotice(message);
    forget(recorded);
  });

  const dismiss = ids => guarded(async () => {
    const dismissed = (await transport.dismiss(ids)).dismissed;
    onNotice(fill(labels.dismissedRows, { count: dismissed.length }));
    forget(dismissed);
  });

  const dismissAll = () => {
    if (!armed) {
      setArmed(true);
      return;
    }
    setArmed(false);
    guarded(async () => {
      const ids = (await loadRows()).map(row => row.id);
      const dismissed = [];
      for (const slice of slices(ids)) dismissed.push(...(await transport.dismiss(slice)).dismissed);
      setRows(ids.filter(id => !dismissed.includes(id)).map(id => ({ id })));
      onNotice(fill(labels.dismissedRows, { count: dismissed.length }));
      onChanged(group.id, ids.length - dismissed.length, dismissed.length);
    });
  };

  const number = () => guarded(async () => {
    setBusy(labels.loading);
    await preview(choice, { row_ids: chosen, start_episode: Number.parseInt(start, 10) || 1, season: season || 1 });
    setEdits(current => Object.fromEntries(Object.entries(current)
      .map(([id, edit]) => [id, chosen.includes(Number(id)) ? { date: edit.date } : edit])));
  });

  const pickSeason = value => {
    setSeasonMenu(false);
    setSeason(value);
    guarded(async () => {
      setEdits({});
      await preview(choice, value ? { season: value } : {});
    });
  };

  const name = groupName(group, labels);
  const title = group.kind === 'show' ? (choice ? showTitle(choice) : labels.noShow) : name;
  // Once rows are loaded the dates follow what is still in the group.
  const dates = rows ? rows.map(row => row.watchedAt).filter(Boolean).sort() : [group.firstWatched, group.lastWatched].filter(Boolean);
  const first = dates[0];
  const last = dates[dates.length - 1];
  const meta = [fill(labels.rows, { count }), first && first !== last ? `${first} – ${last}` : first].filter(Boolean).join(' · ');
  const why = choice
    ? (failing.length ? fill(labels.matchSummary, { fits: ready.length, count: states.length }) : labels.allMatch)
    : labels[`reason_${group.reason}`] || labels.reason_unknown;
  const muted = { color: palette.textMuted };
  const visible = [...failing, ...(showReady ? ready : [])];

  return <View style={styles.group}>
    <View style={[styles.card, wide ? styles.cardWide : null, { backgroundColor: palette.surface }]}>
      <View style={[styles.panel, wide ? styles.panelWide : null, { backgroundColor: palette.surfaceStrong }]}>
        <Text style={[styles.eyebrow, muted]}>{labels.netflixReported}</Text>
        <Text style={[styles.panelName, { color: palette.text }]}>{name}</Text>
        {group.samples.map((sample, index) => <Text key={index} numberOfLines={2} style={[styles.raw, muted]}>{sample}</Text>)}
        {group.count > group.samples.length ? <Text style={[styles.small, muted]}>
          {fill(labels.moreRows, { count: group.count - group.samples.length })}
        </Text> : null}
      </View>
      <View style={styles.body}>
        <Text accessibilityRole="header" style={[styles.cardTitle, { color: palette.text }]}>{title}</Text>
        <Text style={[styles.meta, muted]}>{meta}</Text>
        <Text style={[styles.overview, muted]}>{why}</Text>
        <View style={styles.foot}>
          <View style={styles.footText}>
            {rows ? <Text style={[styles.small, muted]}>
              {fill(labels.clean, { count: ready.length })} · {fill(labels.look, { count: failing.length })}
            </Text> : null}
            {busy || note || armed ? <Text accessibilityLiveRegion="polite" style={[styles.small, { color: armed ? palette.danger : palette.text }]}>
              {armed ? fill(labels.confirmDismiss, { count }) : busy || note}
            </Text> : null}
          </View>
          <View style={styles.actions}>
            {group.kind === 'show' ? <Circle label={`${labels.chooseShow}: ${name}`} icon={actionIcons.search}
              tone={choice ? 'plain' : 'primary'} onPress={() => setPicking(value => !value)} palette={palette} /> : null}
            {choice && choice.mediaType !== 'movie' ? <Circle label={`${labels.season}: ${name}`} text={season ? `S${pad(season)}` : 'S–'}
              onPress={() => setSeasonMenu(value => !value)} palette={palette} /> : null}
            <Circle label={`${open ? labels.hideRows : labels.showRows}: ${name}`}
              icon={open ? actionIcons.chevronUp : actionIcons.chevronDown} onPress={toggle} palette={palette} />
            <Circle label={fill(labels.recordClean, { count: ready.length })} icon={actionIcons.check} tone="go"
              badge={ready.length || null} disabled={!ready.length || Boolean(busy)} onPress={record} palette={palette} />
            <Circle label={`${labels.dismissGroup}: ${name}`} icon={actionIcons.x} tone="no"
              disabled={Boolean(busy)} onPress={dismissAll} palette={palette} />
          </View>
        </View>
        {seasonMenu ? <Menu palette={palette} onPick={pickSeason}
          options={[{ value: null, label: labels.auto }, ...seasons.map(value => ({ value, label: `${labels.season} ${value}` }))]} /> : null}
        {picking ? <Picker initialQuery={group.name} initialType="tv"
          seed={group.candidates.filter(candidate => candidate.mediaType === 'tv')}
          onSearch={transport.search} onPick={choose} labels={labels} palette={palette}
          fits={async show => {
            const result = await transport.preview({ group: group.id, tmdb_id: Number(show.id) });
            return { fits: result.fits, count: result.rows.length };
          }} /> : null}
      </View>
    </View>
    {open && rows ? <View style={[styles.detail, { backgroundColor: palette.surface }]}>
      <View style={styles.tools}>
        <Pressable accessibilityRole="checkbox" accessibilityLabel={labels.selectAll}
          accessibilityState={{ checked: chosen.length > 0 && chosen.length === states.length }}
          onPress={() => setSelected(chosen.length === states.length ? {}
            : Object.fromEntries(states.map(entry => [entry.row.id, true])))}
          style={[styles.button, { borderColor: palette.border }]}>
          <Text style={[styles.small, { color: palette.text }]}>{fill(labels.selected, { count: chosen.length })}</Text>
        </Pressable>
        {choice && choice.mediaType !== 'movie' ? <>
          <Pressable accessibilityRole="button" disabled={!chosen.length} onPress={number}
            style={[styles.button, { borderColor: palette.border, opacity: chosen.length ? 1 : 0.4 }]}>
            <Text style={[styles.small, { color: palette.text }]}>{labels.numberInOrder}</Text>
          </Pressable>
          <Text style={[styles.small, muted]}>{labels.fromEpisode}</Text>
          <TextInput value={start} onChangeText={setStart} keyboardType="number-pad" accessibilityLabel={labels.fromEpisode}
            style={[styles.input, styles.startInput, { color: palette.text, borderColor: palette.border }]} />
        </> : null}
        <Pressable accessibilityRole="button" disabled={!chosen.length} onPress={() => dismiss(chosen)}
          style={[styles.button, { borderColor: 'transparent', opacity: chosen.length ? 1 : 0.4 }]}>
          <Text style={[styles.small, { color: palette.danger }]}>{labels.dismissSelected}</Text>
        </Pressable>
      </View>
      {visible.slice(0, limit).map(({ row, state }) => <Row key={row.id} row={row} group={group} state={state} seasons={seasons}
        selected={Boolean(selected[row.id])} edit={edits[row.id] || {}} wide={wide}
        onSelect={() => setSelected(current => ({ ...current, [row.id]: !current[row.id] }))}
        onEdit={change => setEdits(current => ({ ...current, [row.id]: { ...current[row.id], ...change } }))}
        onDismiss={() => dismiss([row.id])} transport={transport} labels={labels} palette={palette} />)}
      {visible.length > limit ? <Pressable accessibilityRole="button" onPress={() => setLimit(limit + ROW_PAGE)} style={styles.pad}>
        <Text style={[styles.small, { color: palette.link }]}>{labels.showMore}</Text>
      </Pressable> : null}
      {ready.length ? <View style={[styles.readyRow, { borderTopColor: palette.border }]}>
        <Text style={[styles.small, muted]}>{fill(labels.readyRows, { count: ready.length })}</Text>
        <Pressable accessibilityRole="button" onPress={() => setShowReady(value => !value)}>
          <Text style={[styles.small, { color: palette.link }]}>{showReady ? labels.hide : labels.review}</Text>
        </Pressable>
      </View> : null}
    </View> : null}
  </View>;
}

export function NetflixTriage({ transport, labels, palette, onOpenHistory, onRematch }) {
  const copy = { ...DEFAULT_LABELS, ...(labels || {}) };
  const { width } = useWindowDimensions();
  const wide = width >= 768;
  const [model, setModel] = useState(null);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');
  const [notice, setNotice] = useState('');
  const [limit, setLimit] = useState(GROUP_PAGE);

  const load = useCallback(async () => {
    setError('');
    try {
      setModel(await transport.load());
    } catch (failure) {
      setError(failure?.message || copy.failed);
    }
  }, [transport]);

  useEffect(() => { load(); }, [load]);

  const changed = (groupId, left, removed) => setModel(current => ({
    total: Math.max(0, current.total - removed),
    groups: current.groups.filter(group => group.id !== groupId || left > 0),
  }));

  const muted = { color: palette.textMuted };
  const link = (label, onPress) => onPress ? <Pressable accessibilityRole="button" onPress={onPress}
    style={[styles.button, { borderColor: palette.border }]}>
    <Text style={[styles.small, { color: palette.text }]}>{label}</Text>
  </Pressable> : null;
  const groups = model ? filterGroups(model.groups, filter, copy) : [];

  return <View style={styles.page}>
    {copy.intro ? <Text style={[styles.overview, muted]}>{copy.intro}</Text> : null}
    <View style={styles.tools}>
      {model ? <Text style={[styles.small, { color: palette.text }]}>
        {fill(copy.needLook, { count: model.total })} · {fill(copy.groups, { count: model.groups.length })}
      </Text> : null}
      <TextInput value={filter} onChangeText={setFilter} placeholder={copy.filter} placeholderTextColor={palette.textMuted}
        accessibilityLabel={copy.filter}
        style={[styles.input, styles.filter, { color: palette.text, borderColor: palette.border, backgroundColor: palette.surface }]} />
      {link(copy.rematch, onRematch)}
      {link(copy.history, onOpenHistory)}
    </View>
    {notice ? <Text accessibilityLiveRegion="polite" style={[styles.small, { color: palette.text }]}>{notice}</Text> : null}
    {error ? <View style={styles.tools}>
      <Text accessibilityLiveRegion="polite" style={[styles.small, { color: palette.danger }]}>{error}</Text>
      {link(copy.retryLoad, load)}
    </View> : null}
    {!model && !error ? <Text style={[styles.small, muted]}>{copy.loading}</Text> : null}
    {model && !groups.length ? <Text style={[styles.small, muted]}>{copy.empty}</Text> : null}
    {groups.slice(0, limit).map(group => <Group key={group.id} group={group} transport={transport}
      onChanged={changed} onNotice={setNotice} labels={copy} palette={palette} wide={wide} />)}
    {groups.length > limit ? link(copy.showMore, () => setLimit(limit + GROUP_PAGE)) : null}
  </View>;
}

const styles = StyleSheet.create({
  page: { gap: 16 },
  group: { gap: 4 },
  card: { borderRadius: 12, overflow: 'hidden' },
  cardWide: { flexDirection: 'row', minHeight: 180 },
  panel: { padding: 14, gap: 4 },
  panelWide: { width: 256 },
  eyebrow: { fontSize: 11, fontWeight: '600', textTransform: 'uppercase', letterSpacing: 0.8 },
  panelName: { fontSize: 17, fontWeight: '700' },
  raw: { fontSize: 12, lineHeight: 17 },
  body: { flex: 1, minWidth: 0, padding: 16, gap: 6 },
  cardTitle: { fontSize: 20, fontWeight: '700' },
  meta: { fontSize: 14 },
  overview: { fontSize: 14, lineHeight: 21 },
  foot: { marginTop: 'auto', flexDirection: 'row', flexWrap: 'wrap', alignItems: 'flex-end', justifyContent: 'space-between', gap: 12 },
  footText: { flexShrink: 1, gap: 2 },
  actions: { flexDirection: 'row', gap: 8, marginLeft: 'auto' },
  circle: { width: 32, height: 32, borderRadius: 16, alignItems: 'center', justifyContent: 'center' },
  circleText: { color: '#ffffff', fontSize: 11, fontWeight: '700' },
  badge: { position: 'absolute', top: -6, right: -6, minWidth: 18, height: 18, borderRadius: 9, paddingHorizontal: 4, alignItems: 'center', justifyContent: 'center' },
  badgeText: { fontSize: 10, fontWeight: '700' },
  menu: { alignSelf: 'flex-end', borderWidth: 1, borderRadius: 8, minWidth: 140 },
  menuItem: { paddingHorizontal: 12, paddingVertical: 8 },
  picker: { borderWidth: 1, borderRadius: 10, overflow: 'hidden', marginTop: 4 },
  pickerBar: { flexDirection: 'row', gap: 8, padding: 8 },
  result: { flexDirection: 'row', gap: 12, paddingHorizontal: 12, paddingVertical: 10, borderTopWidth: 1 },
  grow: { flex: 1, minWidth: 0 },
  full: { width: '100%' },
  pad: { padding: 10 },
  small: { fontSize: 13 },
  input: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 10, height: 34, fontSize: 13 },
  startInput: { width: 56 },
  filter: { flex: 1, minWidth: 160 },
  button: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 12, height: 34, justifyContent: 'center' },
  tools: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 8 },
  detail: { borderRadius: 12, padding: 12, gap: 4 },
  rowBlock: { borderTopWidth: 1, paddingVertical: 8, gap: 6 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  rowNarrow: { flexWrap: 'wrap' },
  colReported: { flex: 4, minWidth: 0 },
  colMatched: { flex: 5, minWidth: 0 },
  colDate: { width: 110 },
  rowActions: { flexDirection: 'row', gap: 6, marginLeft: 'auto' },
  check: { width: 18, height: 18, borderRadius: 4, borderWidth: 1.5, alignItems: 'center', justifyContent: 'center' },
  episodeInput: { width: 32, height: 32, borderRadius: 16, textAlign: 'center', fontSize: 11, fontWeight: '700', padding: 0 },
  readyRow: { borderTopWidth: 1, flexDirection: 'row', flexWrap: 'wrap', gap: 10, paddingTop: 10 },
});
