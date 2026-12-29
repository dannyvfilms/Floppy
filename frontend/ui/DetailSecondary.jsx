import { uiLabels, uiText } from './uiText';
import React from 'react';
import { Image, Pressable, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { MarkdownPreview } from './MarkdownPreview';
import { ExpandableRow, RowGroup, GroupedRow } from './GroupedRows';
import { Button } from './Button';
import { Icon } from './Icon';
import { actionIcons } from './actionIcons';
import { MediumExtras, PersonalMediaList } from './People';
import { detailSecondaryOrder } from './detailSecondaryModel';
import { BulkGameDialog } from './BulkActions';
import { Dialog } from './controls/Dialog';
import { TextField } from './TextField';

function Value({ value, palette, onOpenLink, onOpenPerson, variant }) {
  const text = <Text numberOfLines={1} style={[styles.factValue, variant === 'web' && styles.factValueWeb, styles.endText, { color: palette.textSecondary }]}>{value.text}</Text>;
  // Native apps open a person in their own screen; the browser follows the href.
  const open = value.identity && onOpenPerson ? () => onOpenPerson(value.identity)
    : value.href && onOpenLink ? () => onOpenLink(value.href, value.identity) : null;
  return open
    ? <Pressable accessibilityRole="link" accessibilityLabel={value.text} onPress={open}>{text}</Pressable> : text;
}

// A detail's leading icon, by its key; unknown keys get the info glyph.
const FACT_ICONS = [
  [/runtime|duration|length/, 'alarmClock'],
  [/date|air|release|publish|updated|year|season/, 'calendar'],
  [/language|country|countries|origin|locale|broadcast/, 'globe'],
  [/status/, 'pulse'],
  [/format|type|source/, 'disc'],
  [/episode|chapter|volume|page|player/, 'list'],
  [/author|people|creator|network/, 'edit'],
  [/budget|revenue|price/, 'dollar'],
  [/genre/, 'tag'],
  [/studio/, 'building'],
];
function factIcon(key) {
  const name = String(key || '').toLowerCase();
  return actionIcons[(FACT_ICONS.find(([pattern]) => pattern.test(name)) || [null, 'info'])[1]];
}

// The server labels some facts in capitals (RUNTIME); rows read better in title case.
// A count in brackets ("RUNTIME (1 season)") is left as written. Rows are one line each, so the
// longest detail names get a shorter form.
const SHORT_LABELS = uiLabels({ 'Release Date': 'Released', 'First Air Date': 'Premiered', 'Last Air Date': 'Ended', 'Original Language': 'Language' });
const factLabel = label => {
  const text = (label || '').replace(/^[^(]+/, head => (head === head.toUpperCase()
    ? (/[А-ЯЁ]/.test(head) ? head[0] + head.slice(1).toLowerCase() : head.toLowerCase().replace(/\b\w/g, letter => letter.toUpperCase())) : head));
  return SHORT_LABELS[text] || text;
};

// Platform opens the Summary-style breakdown: each platform with how many of the viewer's other
// games are collected on it. The collected platform for this game leads the list.
function PlatformsRow({ names, collected, counts, palette }) {
  const all = [...new Set([...collected, ...names])];
  return <ExpandableRow icon={actionIcons.monitor} label={uiText("Platform")} palette={palette}
    items={all.map(name => ({ key: name, label: name, count: counts[name] }))} />;
}

// Long name lists fold away like Platform, each name on its own line.
const FOLDED_FACTS = { companies: actionIcons.building, tags: actionIcons.tag };

function FoldedRow({ fact, palette, onOpenLink, onOpenPerson }) {
  const items = fact.values.map((value, index) => ({ key: `${value.text}-${index}`, label: value.text,
    onPress: value.identity && onOpenPerson ? () => onOpenPerson(value.identity)
      : value.href && onOpenLink ? () => onOpenLink(value.href, value) : undefined }));
  return <ExpandableRow icon={FOLDED_FACTS[fact.key]} label={factLabel(fact.label)} palette={palette} items={items} />;
}

export function DetailMetadata({ facts = [], title = uiText('Details'), emptyLabel = uiText('No details available'),
  palette, onOpenLink, onOpenPerson, promoted = false, variant, collectedPlatforms = [], platformCounts = {},
  videoGame, onVideoGameSearch, onVideoGameChange, onOpenGame, relatedMedia, onPersonalAction, children }) {
  const rows = promoted ? facts.filter(fact => !fact.promoted) : facts;
  if (promoted && !rows.length && !children && !videoGame && !relatedMedia) return null;
  return <View style={styles.stack}>
    {children}
    {rows.length || !promoted || videoGame || relatedMedia ? <RowGroup title={title} palette={palette} variant={variant}>
      {videoGame ? <VideoGameRow key={videoGame.video.media_id} initial={videoGame} palette={palette}
        onSearch={onVideoGameSearch} onChange={onVideoGameChange} onOpenGame={onOpenGame || onOpenLink} /> : null}
      {relatedMedia && onPersonalAction ? <RelatedMediaRow key={`${relatedMedia.source.source}:${relatedMedia.source.media_id}`}
        initial={relatedMedia} palette={palette} onAction={onPersonalAction} /> : null}
      {rows.length ? rows.map(fact => fact.key === 'platforms' && (fact.values || []).length
        ? <PlatformsRow key={fact.key} names={fact.values.map(value => value.text)} collected={collectedPlatforms} counts={platformCounts} palette={palette} />
        : FOLDED_FACTS[fact.key] && (fact.values || []).length
          ? <FoldedRow key={fact.key} fact={fact} palette={palette} onOpenLink={onOpenLink} onOpenPerson={onOpenPerson} />
          : <GroupedRow key={fact.key} icon={factIcon(fact.key)} label={factLabel(fact.label)}
        palette={palette} multiline singleLine>
        <View style={styles.factValues}>
          {(fact.values || []).map((value, index) => <Value key={`${fact.key}-${index}`} value={value}
            palette={palette} variant={variant} onOpenLink={onOpenLink} onOpenPerson={onOpenPerson} />)}
        </View>
      </GroupedRow>) : <GroupedRow key="empty" icon={actionIcons.info} label={emptyLabel} palette={palette} />}
    </RowGroup> : null}
  </View>;
}

const associationTypes = uiLabels({
  movie: 'Movie', tv: 'TV Show', anime: 'Anime', game: 'Game',
  book: 'Book', manga: 'Manga', comic: 'Comic', boardgame: 'Board Game',
});

// The editor retains its search and existing links if a write fails.
export function RelatedMediaRow({ initial, palette, onAction }) {
  const [rows, setRows] = React.useState(initial.rows || []);
  const [open, setOpen] = React.useState(false);
  const [query, setQuery] = React.useState('');
  const [results, setResults] = React.useState([]);
  const [searching, setSearching] = React.useState(false);
  const [error, setError] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const source = initial.source;
  React.useEffect(() => {
    let current = true;
    setResults([]);
    if (!open || query.trim().length < 2) {
      setSearching(false);
      return () => { current = false; };
    }
    setSearching(true);
    const timer = setTimeout(() => {
      Promise.all(['item', 'person'].map(type => onAction('search', source, { type, query: query.trim() })))
        .then(values => { if (current) setResults(values.flatMap(value => value.results || [])); })
        .catch(cause => { if (current) setError(cause.detail || cause.message || uiText('Search failed.')); })
        .finally(() => { if (current) setSearching(false); });
    }, 250);
    return () => { current = false; clearTimeout(timer); };
  }, [open, query, onAction, source]);
  async function change(action, data) {
    setBusy(true); setError('');
    try {
      const result = await onAction(action, source, data);
      setRows(old => action === 'add' ? [...old, result] : old.filter(row => row.id !== data.id));
      if (action === 'add') { setQuery(''); setResults([]); }
    } catch (cause) { setError(cause.detail || cause.message || uiText('Could not update related media.')); }
    finally { setBusy(false); }
  }
  const label = row => row.target_item?.title || row.target_person?.name || uiText('Unknown');
  return <>
    <GroupedRow icon={actionIcons.link || actionIcons.info} label={uiText('Related')} value={rows.length ? String(rows.length) : uiText('None')} multiline
      palette={palette} onPress={() => { setError(''); setOpen(true); }} chevron />
    {open ? <Dialog open title={uiText('Related Media')} palette={palette} onClose={busy ? undefined : () => setOpen(false)}>
      <RowGroup title={uiText('Linked to this media')} palette={palette}>
        {rows.length ? rows.map(row => <GroupedRow key={row.id} label={label(row)} palette={palette}
          accessory={<Button label={uiText('Remove')} tone="surface" disabled={busy} onPress={() => change('remove', row)} />} />)
          : <GroupedRow label={uiText('No related media')} palette={palette} />}
      </RowGroup>
      <TextField label={uiText('Search titles or people')} value={query} maxLength={120} palette={palette}
        onChangeText={value => { setError(''); setQuery(value); }} />
      {searching ? <Text style={{ color: palette.textMuted }}>{uiText('Searching…')}</Text>
        : query.trim().length >= 2 && !results.length && !error ? <Text style={{ color: palette.textMuted }}>{uiText('No matching titles or people.')}</Text> : null}
      {results.length ? <RowGroup title={uiText('Search results')} palette={palette}>
        {results.map(row => <GroupedRow key={`${row.target_type}:${row.target_item?.source || row.target_person?.source}:${row.target_item?.media_id || row.target_person?.source_person_id}`}
          label={label(row)} detail={row.target_type === 'person' ? uiText('Person') : associationTypes[row.target_item?.media_type] || row.target_item?.media_type}
          palette={palette} accessory={<Button label={uiText('Add')} tone="surface" disabled={busy} onPress={() => change('add', row)} />} />)}
      </RowGroup> : null}
      {error ? <Text accessibilityRole="alert" style={{ color: palette.danger }}>{error}</Text> : null}
    </Dialog> : null}
  </>;
}

// A single metadata row owns its changes, so saving never reloads the detail page.
function VideoGameRow({ initial, palette, onSearch, onChange, onOpenGame }) {
  const [game, setGame] = React.useState(initial);
  const [dialog, setDialog] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState('');
  const search = React.useCallback(query => onSearch?.(query), [onSearch]);
  const provenance = uiLabels({ youtube: 'Tagged by YouTube', manual: 'Linked by you', inferred: 'Inferred from series' });
  const detail = game.lookup_status === 'rejected' ? uiText('Not about a game')
    : game.game ? provenance[game.source] : game.lookup_status === 'ambiguous' ? uiText('Conflicting YouTube tags')
      : game.lookup_status === 'unresolved' ? [uiText('Unresolved'), game.youtube_tag?.title].filter(Boolean).join(' · ')
        : game.lookup_status === 'unchecked' ? uiText('Not yet checked') : uiText('Not linked');
  async function change(mode, choice) {
    setBusy(true);
    setError('');
    try {
      const next = await onChange(game.video, mode, choice);
      setGame({ ...next, video: game.video });
      setDialog('');
    } catch (cause) {
      setError(cause?.message || uiText('Could not update the game.'));
      if (mode !== 'link') setDialog('manage');
      if (mode === 'link') throw cause;
    } finally {
      setBusy(false);
    }
  }
  const open = game.game && onOpenGame ? () => onOpenGame(game.game.href, game.game) : undefined;
  const manage = onChange && onSearch ? () => { setError(''); setDialog('manage'); } : undefined;
  const gameLabel = uiText('Game');
  const value = game.game?.title || uiText('Not linked');
  const action = game.game ? uiText('Change game') : uiText('Link game');
  return <>
    <GroupedRow icon={actionIcons.info} iconHint={detail} label={gameLabel} value={value} singleLine
      palette={palette} onPress={manage || open} accessibilityLabel={[gameLabel, value, detail].filter(Boolean).join(', ')} />
    {dialog === 'manage' ? <Dialog open title={gameLabel} palette={palette} onClose={busy ? undefined : () => setDialog('')}>
      <RowGroup palette={palette}>
        {open ? <GroupedRow label={uiText('View game')} palette={palette} disabled={busy} chevron
          onPress={() => { setDialog(''); open(); }} /> : null}
        <GroupedRow label={action} palette={palette} disabled={busy}
          onPress={() => { setError(''); setDialog('pick'); }} chevron />
        {game.operations?.reject ? <GroupedRow label={uiText('Not about a game')} palette={palette} disabled={busy}
          onPress={() => change('reject')} /> : null}
        {game.operations?.reset ? <GroupedRow label={uiText('Reset to automatic')} palette={palette} disabled={busy}
          onPress={() => change('auto')} /> : null}
      </RowGroup>
      {error ? <Text accessibilityRole="alert" style={{ color: palette.danger }}>{error}</Text> : null}
    </Dialog> : null}
    {dialog === 'pick' ? <BulkGameDialog title={action}
      description={uiText('Choose a known game for this video.')} palette={palette} onSearch={search}
      onAssign={(_, choice) => change('link', choice)} onClose={() => setDialog('')} /> : null}
  </>;
}

export function DetailWatchProviders({ providers, region, title = uiText('Streaming'), emptyLabel = uiText('No watch providers'), palette, variant }) {
  if (region === 'UNSET' || providers === null || providers === undefined) return null;
  return <RowGroup title={title} palette={palette} variant={variant}>
    <GroupedRow icon={actionIcons.play} label={providers.length ? '' : emptyLabel} palette={palette} multiline>
      <View style={styles.providers}>
        {providers.map((provider, index) => provider.image
          ? <Image key={provider.provider_id || provider.provider_name || index}
            source={{ uri: provider.image }} resizeMode="contain" accessibilityLabel={provider.provider_name || provider.name}
            style={styles.providerImage} />
          : <Text key={provider.provider_id || provider.provider_name || index}
            style={[styles.value, { color: palette.textSecondary }]}>{provider.provider_name || provider.name}</Text>)}
      </View>
    </GroupedRow>
  </RowGroup>;
}

// Provider franchise/collection memberships, each row opening the shared
// catalogue page for that entity; native apps intercept via `onOpenGameGroup`.
export function DetailGameGroups({ franchises = [], collections = [], franchiseTitle = uiText('Franchises'),
  collectionTitle = uiText('Series'), palette, onOpenLink, onOpenGameGroup, variant }) {
  if (!franchises.length && !collections.length) return null;
  const group = (items, title, icon) => items.length ? <RowGroup key={title} title={title} palette={palette} variant={variant}>
    {items.map((entry, index) => <GroupedRow key={`${entry.kind}-${entry.id || index}`} icon={icon}
      label={entry.label || entry.name || 'Unknown'} palette={palette}
      onPress={onOpenGameGroup ? () => onOpenGameGroup(entry) : entry.href && onOpenLink ? () => onOpenLink(entry.href, entry) : undefined}
      chevron={!!(onOpenGameGroup || (entry.href && onOpenLink))} />)}
  </RowGroup> : null;
  return <View style={styles.stack}>
    {group(franchises, franchiseTitle, actionIcons.layers)}
    {group(collections, collectionTitle, actionIcons.grid)}
  </View>;
}

// Native apps open a studio in their own screen (`onOpenStudio`); the browser follows the href.
export function DetailStudios({ studios = [], title = 'Studios', palette, onOpenLink, onOpenStudio, variant }) {
  if (!studios.length) return null;
  return <RowGroup title={title} palette={palette} variant={variant}>
    {studios.slice(0, 12).map((studio, index) => <GroupedRow key={studio.studio_id || index} icon={actionIcons.building}
      image={studio.logo || undefined} label={studio.name || uiText('Unknown Studio')} palette={palette}
      onPress={onOpenStudio ? () => onOpenStudio(studio) : studio.href && onOpenLink ? () => onOpenLink(studio.href, studio) : undefined}
      chevron={!!(onOpenStudio || (studio.href && onOpenLink))} />)}
  </RowGroup>;
}

export function DetailPromotedFacts({ facts = [], palette }) {
  const { width } = useWindowDimensions();
  if (!facts.length) return null;
  return <View style={[styles.promoted, { borderBottomColor: palette.border }]}>
    {facts.map(fact => <View key={fact.key} style={[styles.promotedFact, width < 768 && styles.promotedCompact]}>
      <Text style={[styles.promotedLabel, { color: palette.textMuted }]}>{fact.label}</Text>
      <Text style={[styles.value, { color: palette.textSecondary }]}>{fact.value}</Text>
    </View>)}
  </View>;
}

export function DetailMediumExtras({ gameLengths, youtubeWatch, playedLabel, labels, palette, onOpenLink, onOpenItem, variant }) {
  return <MediumExtras gameLengths={gameLengths} youtubeWatch={youtubeWatch} playedLabel={playedLabel}
    labels={labels} palette={palette} onOpenSource={onOpenLink} onOpenItem={onOpenItem} variant={variant} />;
}

// Genre opens the Summary-style breakdown: each genre with how many of the viewer's other items carry it.
export function DetailGenres({ genres = [], title = 'Genres', palette, variant }) {
  if (!genres.length) return null;
  return <RowGroup title={title} palette={palette} variant={variant}>
    <ExpandableRow key="genres" icon={actionIcons.tag} label={uiText("Genre")} palette={palette}
      items={genres.map((genre, index) => ({ key: `${genre.label}-${index}`, label: genre.label, count: genre.count }))} />
  </RowGroup>;
}

export function DetailTrackingHistory({ entries = [], count = entries.length + 1, hasMore = false,
  title = uiText('Your History'), repeatsLabel = uiText('Show Repeats'), palette, onEdit, onOpenHistory, variant }) {
  const [expanded, setExpanded] = React.useState(false);
  if (count < 2) return null;
  return <View style={styles.stack}>
    <RowGroup title={title} palette={palette} variant={variant}>
      <GroupedRow icon={actionIcons.repeat} label={`${repeatsLabel} (${Math.max(0, count - 1)})`} palette={palette}
        onPress={() => setExpanded(value => !value)}>
        <View style={expanded ? { transform: [{ rotate: '180deg' }] } : undefined}>
          <Icon spec={actionIcons.chevronDown} size={16} color={palette.textMuted} />
        </View>
      </GroupedRow>
    </RowGroup>
    {expanded ? entries.map(entry => <RowGroup key={entry.id} palette={palette} variant={variant}>
      <GroupedRow icon={actionIcons.star} label={entry.scoreLabel || uiText('Not rated')} palette={palette}
        onPress={entry.editable && onEdit ? () => onEdit(entry) : undefined} chevron={!!(entry.editable && onEdit)}
        accessibilityLabel={entry.editable && onEdit ? uiText('Edit tracking entry') : undefined} />
      {[[entry.statusLabel, actionIcons.pulse], [entry.progressLabel, actionIcons.list],
        [entry.startedLabel, actionIcons.calendar], [entry.finishedLabel, actionIcons.circleCheck]]
        .filter(([line]) => line).map(([line, icon]) => <GroupedRow key={line} icon={icon} label={line} palette={palette} />)}
      {entry.notes ? <View key="notes" style={styles.historyNotes}><MarkdownPreview markdown={entry.notes} palette={palette} /></View> : null}
    </RowGroup>) : null}
    {expanded && hasMore && onOpenHistory ? <Button label={uiText("View all history")} tone="surface" onPress={onOpenHistory} /> : null}
  </View>;
}

/** Section slots keep requests, permissions and editable content in their adapters. */
export function DetailSecondary({ model = {}, sections = {}, layout = model.layout,
  palette, onOpenLink, onOpenPerson, onOpenStudio, onOpenGameGroup, onOpenGame, onVideoGameSearch,
  onVideoGameChange, onPersonalAction, onOpenItem, promote = false, variant, collectedPlatforms = [] }) {
  const { width } = useWindowDimensions();
  const wide = width >= 768;
  const promoted = promote && width >= 600 && model.promoted?.length > 0;
  const providers = model.watchProviderRegion !== 'UNSET' && Array.isArray(model.watchProviders)
    ? <DetailWatchProviders providers={model.watchProviders} region={model.watchProviderRegion}
      title={model.labels?.streaming} emptyLabel={model.labels?.noWatchProviders} palette={palette} variant={variant} /> : null;
  const showDetails = !promoted || (model.facts || []).some(fact => !fact.promoted) || (wide && providers) || model.videoGame || model.relatedMedia;
  const slots = {
    details: showDetails ? <DetailMetadata facts={model.facts} title={model.labels?.details} emptyLabel={model.labels?.noDetails}
      palette={palette} onOpenLink={onOpenLink} onOpenPerson={onOpenPerson} promoted={promoted} variant={variant} collectedPlatforms={collectedPlatforms}
      platformCounts={model.platformCounts} videoGame={model.videoGame} onVideoGameSearch={onVideoGameSearch}
      onVideoGameChange={onVideoGameChange} onOpenGame={onOpenGame} relatedMedia={model.relatedMedia}
      onPersonalAction={onPersonalAction}>{wide ? providers : null}</DetailMetadata> : null,
    personal_media: model.personalMedia?.length ? <PersonalMediaList items={model.personalMedia}
      palette={palette} variant={variant} onOpen={onOpenItem} /> : null,
    genres: model.genres?.length && !(wide && promote && !model.publicView)
      ? <DetailGenres genres={model.genres} palette={palette} onOpenLink={onOpenLink} variant={variant} /> : null,
    studios: model.studios?.length ? <DetailStudios studios={model.studios} palette={palette} onOpenLink={onOpenLink} onOpenStudio={onOpenStudio} variant={variant} /> : null,
    game_groups: (model.franchises?.length || model.collections?.length)
      ? <DetailGameGroups franchises={model.franchises} collections={model.collections}
        franchiseTitle={model.labels?.franchises} collectionTitle={model.labels?.series || model.labels?.collections}
        palette={palette} onOpenLink={onOpenLink} onOpenGameGroup={onOpenGameGroup} variant={variant} /> : null,
    // One Time card holds played, watched and time to beat; the youtube_watch slot folds into it.
    game_lengths: model.gameLengths || model.youtubeWatch || model.playedLabel
      ? <DetailMediumExtras gameLengths={model.gameLengths} youtubeWatch={model.youtubeWatch} playedLabel={model.playedLabel}
        palette={palette} onOpenLink={onOpenLink} onOpenItem={onOpenItem ? item => onOpenItem({ ...item, href: item.href }) : undefined}
        variant={variant} /> : null,
    ...sections,
  };
  const available = Object.keys(slots).filter(key => slots[key]);
  const sidebar = detailSecondaryOrder(layout, available, 'sidebar');
  const content = detailSecondaryOrder(layout, available, 'content');
  const railSections = ['seasons', 'cast', 'crew', 'recommendations'];
  const rows = (keys, compact = false, gap = 32) => keys.map((key, index) => <View key={key}
    style={[
      compact ? (['genres', 'studios', 'game_groups', 'collection'].includes(key) ? styles.compactSection : styles.fullSection) : undefined,
      railSections.includes(key) && railSections.includes(keys[index - 1]) ? { marginTop: 12 - gap } : undefined,
    ]}>{slots[key]}</View>);
  return <View style={styles.secondary}>
    {promoted && sidebar.includes('details') ? <DetailPromotedFacts facts={model.promoted} palette={palette} /> : null}
    <View style={[styles.columns, wide && styles.columnsWide]}>
      {!wide ? providers : null}
      {sidebar.length ? <View style={[styles.sidebar, wide && styles.sidebarWide,
        width >= 600 && !wide && styles.sidebarCompact]}>{rows(sidebar, width >= 600 && !wide, width >= 600 && !wide ? 16 : 24)}</View> : null}
      {content.length ? <View style={[styles.content, wide && styles.contentWide]}>{rows(content)}</View> : null}
    </View>
  </View>;
}

const styles = StyleSheet.create({
  secondary: { gap: 24, width: '100%' },
  columns: { gap: 24, minWidth: 0 },
  columnsWide: { flexDirection: 'row', gap: 40, alignItems: 'flex-start' },
  sidebar: { gap: 24, minWidth: 0 },
  sidebarWide: { width: '25%', maxWidth: 250, flexShrink: 0 },
  sidebarCompact: { flexDirection: 'row', flexWrap: 'wrap', gap: 16 },
  compactSection: { flexBasis: '30%', flexShrink: 1, minWidth: 0 },
  fullSection: { width: '100%' },
  content: { minWidth: 0, gap: 32 },
  contentWide: { flex: 1 },
  stack: { gap: 24, minWidth: 0 },
  factValues: { flexShrink: 1, minWidth: 0, alignItems: 'flex-end', gap: 2 },
  endText: { textAlign: 'right' },
  // Matches the grouped rows' trailing value size (GroupedRow).
  factValue: { fontSize: 16, lineHeight: 22 },
  // The website's sidebar is narrow and uses the web secondary size (F-TYPE); phones keep theirs.
  factValueWeb: { fontSize: 14 },
  historyNotes: { paddingVertical: 12 },
  value: { fontSize: 14, lineHeight: 20 },
  providers: { flex: 1, flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'flex-end', gap: 8 },
  providerImage: { width: 40, height: 40, borderRadius: 6 },
  promoted: { flexDirection: 'row', flexWrap: 'wrap', columnGap: 32, rowGap: 16,
    paddingBottom: 20, marginBottom: 4, borderBottomWidth: 1 },
  promotedFact: { maxWidth: 384, minWidth: 0, gap: 6 },
  promotedCompact: { flexBasis: '21%', flexGrow: 1 },
  promotedLabel: { fontSize: 14, lineHeight: 20, fontWeight: '600' },
});
