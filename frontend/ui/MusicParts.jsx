import { uiCount, uiMessage, uiText } from './uiText';
import React, { useContext, useEffect, useRef, useState } from 'react';
import { Image, Pressable, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { Button } from './Button';
import { Badge } from './Badge';
import { DropdownItem, DropdownMenu } from './DropdownMenu';
import { actionIcons } from './actionIcons';
import { GroupedRow, GroupedSelectRow, RowGroup } from './GroupedRows';
import { IconButton } from './IconButton';
import { DetailActionBar } from './DetailPage';
import { DetailMetadata } from './DetailSecondary';
import { DetailSynopsis } from './DetailComposition';
import { MusicAlbumGrid } from './MusicAlbumCard';
import { MusicRelationGrid } from './MusicRelationCard';
import { ShellBackContext } from './PageBack';

function fact(key, label, value) {
  return value == null || value === '' ? null : { key, label, values: [{ text: String(value) }] };
}

function dates(first, last, formatDate) {
  return [first, last && last !== first ? last : null].filter(Boolean).map(formatDate).join(' - ');
}

function Section({ title, palette, children, large = false, action }) {
  return <View style={styles.section}>
    <View style={styles.headingRow}>
      <Text accessibilityRole="header" style={[styles.heading, large && styles.largeHeading, { color: palette.text }]}>{title}</Text>
      {action}
    </View>
    {children}
  </View>;
}

/** PWA music headers use the 768px breakpoint and a cover bounded to 250px. */
export function MusicDetailHero({ image, title, subtitle, onTitle, onSubtitle, palette, poster = false, coverAction, children }) {
  const { width } = useWindowDimensions();
  const compact = width < 768;
  const [failed, setFailed] = useState(false);
  useEffect(() => { setFailed(false); }, [image]);
  return <View style={[styles.hero, compact ? styles.heroCompact : styles.heroWide]}>
    <View style={[styles.coverColumn, compact && styles.coverCentered]}>
      <View style={[styles.cover, { aspectRatio: poster ? 2 / 3 : 1, backgroundColor: palette.surface }]}>
        {image && !failed ? <Image source={{ uri: image }} resizeMode="cover" style={StyleSheet.absoluteFill}
          accessibilityLabel={title} onError={() => setFailed(true)} />
          : <Text style={[styles.placeholder, { color: palette.textMuted }]}>♪</Text>}
      </View>
      {coverAction ? <View style={styles.coverAction}>{coverAction}</View> : null}
    </View>
    <View style={[styles.heroBody, !compact && styles.heroBodyWide]}>
      <Pressable disabled={!onTitle} onPress={onTitle} accessibilityRole={onTitle ? 'link' : 'header'}>
        <Text style={[styles.title, compact && styles.centered, { color: palette.text }]}>{title}</Text>
      </Pressable>
      {subtitle ? <Pressable disabled={!onSubtitle} onPress={onSubtitle} accessibilityRole={onSubtitle ? 'link' : undefined}>
        <Text style={[styles.subtitle, compact && styles.centered, { color: palette.textMuted }]}>{subtitle}</Text>
      </Pressable> : null}
      {children}
    </View>
  </View>;
}

/** Presentation slots keep native dialogs, row actions and transport in the adapter. */
export function MusicDetailLayout({ sidebar, children }) {
  const { width } = useWindowDimensions();
  const wide = width >= 768;
  return <View style={[styles.layout, wide && styles.layoutWide]}>
    <View style={[styles.sidebar, wide && styles.sidebarWide]}>{sidebar}</View>
    <View style={[styles.content, wide && styles.contentWide]}>{children}</View>
  </View>;
}

function Notes({ value, palette, renderNotes, onOpenNotes }) {
  if (!value && !onOpenNotes) return null;
  return <Section title={uiText("Notes")} palette={palette} action={onOpenNotes ? <Button label={uiText("Edit notes")} tone="surface" onPress={onOpenNotes} /> : null}>
    {value ? renderNotes ? renderNotes(value) : <Text style={[styles.body, { color: palette.textSecondary }]}>{value}</Text> : null}
  </Section>;
}

function Genres({ values, palette }) {
  return values?.length ? <Section title={uiText("Genres")} palette={palette}>
    <View style={styles.actions}>{values.map(value => <Badge key={value} label={value} size="tag" tone="outline"
      palette={{ outline: { color: palette.textSecondary, borderColor: palette.border, borderWidth: 1 } }} />)}</View>
  </Section> : null;
}

export function ArtistPage({ artist, albums = [], palette, cardPalette, formatDate, renderScore, renderProviderScore,
  renderNotes, onOpenAlbum, onOpenArtist, onOpenTrack, onTrack, onHistory, onRate, onSyncMembers, onOpenNotes, onMoreAlbums, onMergeAlbums }) {
  const collection = artist.collection || {};
  const facts = [fact('type', uiText('TYPE'), artist.type), fact('origin', uiText('ORIGIN'), artist.origin),
    fact('formed', artist.type === 'Group' ? uiText('FORMED') : uiText('BORN'), artist.formed),
    fact('ended', artist.type === 'Group' ? uiText('DISBANDED') : uiText('DIED'), artist.ended),
    fact('releases', uiText('RELEASES'), artist.totalReleases ?? albums.length)].filter(Boolean);
  const collectionFacts = [
    collection.albums != null && collection.totalAlbums != null
      ? fact('albums', uiText('COLLECTED ALBUMS'), `${collection.albums} / ${collection.totalAlbums}`) : null,
    collection.tracks != null && collection.totalTracks != null
      ? fact('tracks', uiText('COLLECTED TRACKS'), `${collection.tracks} / ${collection.totalTracks}`) : null,
  ].filter(Boolean);
  const activity = [artist.totalPlays ? uiMessage('Listens: %(value_1)s', artist.totalPlays) : '',
    dates(artist.firstListened, artist.lastListened, formatDate)].filter(Boolean).join(' • ');
  return <View>
    <MusicDetailHero image={artist.image} title={artist.name} poster palette={palette} subtitle={activity} onSubtitle={onHistory}>
      <View style={styles.scores}>
        {renderProviderScore?.(artist.musicbrainz?.rating, artist.musicbrainz?.votes)}
        {renderScore(artist.score, onRate)}
        {onMergeAlbums ? <ArtistMoreMenu palette={palette} onMergeAlbums={onMergeAlbums} /> : null}
      </View>
      <DetailActionBar palette={palette} primary={{ label: artist.status ? uiText(artist.status) : uiText('Add to Library'), onPress: onTrack }}
        quick={[
          { key: 'history', icon: 'history', label: uiText("Activity history"), onPress: onHistory },
          ...(onSyncMembers ? [{ key: 'members', icon: 'sync', label: uiText("Sync members"), onPress: onSyncMembers }] : []),
        ]} />
      {artist.bio ? <DetailSynopsis model={{ synopsis: { text: artist.bio, previewLines: 3 } }} palette={palette} /> : null}
    </MusicDetailHero>
    <MusicDetailLayout sidebar={<>
      <DetailMetadata title={uiText("Details")} facts={facts} palette={palette} />
      <Genres values={artist.genres} palette={palette} />
      {collectionFacts.length ? <DetailMetadata title={uiText("Collection")} facts={collectionFacts} palette={palette} /> : null}
    </>}>
      <Notes value={artist.notes} palette={palette} renderNotes={renderNotes} onOpenNotes={onOpenNotes} />
      {[[uiText('Members'), artist.relations?.members], [uiText('Also In'), artist.relations?.alsoIn]].map(([title, relations]) => relations?.length
        ? <Section key={title} title={title} palette={palette}>
          <MusicRelationGrid relations={relations} palette={cardPalette} onOpen={onOpenArtist} />
        </Section> : null)}
      {artist.standaloneTracks?.length ? <Section title={uiText("Tracks without an album")} palette={palette}>
        <RowGroup palette={palette}>
          {artist.standaloneTracks.map(track => <GroupedRow key={track.id} label={track.title} value={track.duration || undefined}
            palette={palette} chevron onPress={() => onOpenTrack?.(track)} />)}
        </RowGroup>
      </Section> : null}
      <Section title={uiText("Discography")} palette={palette}>
        {(artist.discography || []).map(group => <View key={group.label} style={styles.section}>
          <Text accessibilityRole="header" style={[styles.groupHeading, { color: palette.text }]}>{group.label}</Text>
          <MusicAlbumGrid albums={group.albums} palette={cardPalette} onOpen={onOpenAlbum} />
          {onMoreAlbums && group.nextOffset != null && group.count > group.albums.length
            ? <View style={styles.more}>
              <Button label={uiMessage("Show more (%(value_1)s remaining)", group.count - group.albums.length)} tone="surface"
                onPress={() => onMoreAlbums(group)} />
            </View>
            : null}
        </View>)}
      </Section>
    </MusicDetailLayout>
  </View>;
}

/** Duplicate-album picker content; the host supplies the sheet, its Merge commit and the confirmation (C-ACTION.5). */
export function AlbumMergePicker({ groups = [], palette, sourceId, survivorId, plan, busy = false, error,
  onPickSource, onPickSurvivor, onPreview }) {
  const ready = sourceId != null && survivorId != null && sourceId !== survivorId;
  // Preview as soon as a valid pair is chosen, so the sheet needs no separate Preview button.
  useEffect(() => { if (ready && !plan && !error) onPreview?.(); }, [sourceId, survivorId]); // eslint-disable-line react-hooks/exhaustive-deps
  const albumLine = album => [album.releaseType || uiText('Unknown type'), album.year,
    album.trackCount != null ? uiCount('%(count)s track', '%(count)s tracks', album.trackCount) : null].filter(Boolean).join(' · ');
  // Duplicates share a title, so a row names type, year and tracks; the title is added only when groups differ.
  const options = groups.flatMap(group => group.albums.map(album => ({
    value: album.id, label: groups.length > 1 ? `${albumLine(album)} · ${group.title}` : albumLine(album) })));
  const pick = (label, value, onPick) => <GroupedSelectRow label={label} name={label} options={options} value={value}
    placeholder={uiText("Choose")} palette={palette} onChange={event => onPick(event.target.value)} />;
  const notes = plan ? [...(plan.warnings || []), ...(plan.blockedReasons || [])] : [];
  return <View style={styles.section}>
    {error ? <Text accessibilityRole="alert" style={[styles.body, { color: palette.danger || palette.textSecondary }]}>{error}</Text> : null}
    {!groups.length
      ? <Text style={[styles.body, { color: palette.textMuted }]}>{uiText('No duplicate albums for this artist.')}</Text>
      : <>
        <RowGroup palette={palette} note={uiText("Permanent. Affects every user's library.")}>
          {pick(uiText('Remove'), sourceId, onPickSource)}
          {pick(uiText('Keep'), survivorId, onPickSurvivor)}
        </RowGroup>
        {plan ? <RowGroup palette={palette} title={uiText("Result")} note={notes.length ? notes.join(' ') : undefined}>
          <GroupedRow label={uiText("Tracks matched")} value={String(plan.counts.matchedTracks)} palette={palette} />
          <GroupedRow label={uiText("Tracks moved over")} value={String(plan.counts.movedTracks)} palette={palette} />
          <GroupedRow label={uiText("Your plays moved")} value={String(plan.viewer.sourceListens)} palette={palette} />
        </RowGroup> : null}
        {plan && !plan.eligible ? <Text style={[styles.body, { color: palette.textSecondary }]}>{uiText('Blocked. Nothing was changed.')}</Text> : null}
      </>}
  </View>;
}

export function ArtistMoreMenu({ palette, onMergeAlbums, triggerStyle }) {
  const [open, setOpen] = useState(false);
  const [anchor, setAnchor] = useState(null);
  const trigger = useRef(null);
  function show() {
    if (trigger.current?.measureInWindow) {
      trigger.current.measureInWindow((x, y, width, height) => { setAnchor({ x, y, width, height }); setOpen(true); });
    } else { setAnchor(null); setOpen(true); }
  }
  return <View ref={trigger} collapsable={false}>
    <IconButton icon={actionIcons.ellipsis} label={uiText("More actions")} size={44} palette={palette} style={triggerStyle} onPress={show} />
    <DropdownMenu open={open} anchor={anchor} palette={palette} closeLabel={uiText("Close menu")} onClose={() => setOpen(false)}>
      <DropdownItem label={uiText("Merge albums")} palette={palette} onPress={() => { setOpen(false); onMergeAlbums?.(); }} />
    </DropdownMenu>
  </View>;
}

export function AlbumPage({ album, palette, formatDate, renderScore, renderTrack, renderNotes,
  onBack, onOpenTrack, onTrack, onHistory, onRate, onAction, onTrackRate, onSyncMetadata, onChooseRelease, onOpenNotes }) {
  const railBack = useContext(ShellBackContext)?.shown;
  const facts = [fact('format', uiText('FORMAT'), album.format), fact('released', uiText('RELEASE DATE'), album.releaseDate ? formatDate(album.releaseDate) : ''),
    fact('tracks', uiText('TRACKS'), album.totalTracks ?? album.tracks.length), fact('runtime', uiText('TOTAL RUNTIME'), album.runtime)].filter(Boolean);
  const collectionFacts = album.libraryTracks != null && album.totalTracks != null
    ? [fact('tracks', uiText('COLLECTED TRACKS'), `${album.libraryTracks} / ${album.totalTracks}`)] : [];
  const subtitle = [album.title, album.totalTracks != null ? uiMessage('Progress: %(value_1)s/%(value_2)s', album.libraryTracks ?? 0, album.totalTracks) : '',
    dates(album.firstListened, album.lastListened, formatDate)].filter(Boolean).join(' • ');
  return <View>
    <MusicDetailHero image={album.image} title={album.artistName || uiText('Unknown Artist')} onTitle={railBack ? undefined : onBack}
      subtitle={subtitle} onSubtitle={onHistory} palette={palette}>
      <View style={styles.scores}>{renderScore(album.score, onRate)}</View>
      <DetailActionBar palette={palette} primary={{ label: album.status ? uiText(album.status) : uiText('Add to Library'), onPress: onTrack }}
        quick={[
          { key: 'history', icon: 'history', label: uiText("Activity history"), onPress: onHistory },
          ...(onSyncMetadata ? [{ key: 'metadata', icon: 'sync', label: uiText("Sync metadata"), onPress: onSyncMetadata }] : []),
          ...(onChooseRelease ? [{ key: 'release', icon: 'disc', label: uiText("Choose release"), onPress: onChooseRelease }] : []),
        ]} />
    </MusicDetailHero>
    <MusicDetailLayout sidebar={<>
      <DetailMetadata title={uiText("Details")} facts={facts} palette={palette} />
      <Genres values={album.genres} palette={palette} />
      {collectionFacts.length ? <DetailMetadata title={uiText("Collection")} facts={collectionFacts} palette={palette} /> : null}
    </>}>
      <Notes value={album.notes} palette={palette} renderNotes={renderNotes} onOpenNotes={onOpenNotes} />
      <Section title={uiText("Tracks")} palette={palette}>
        <View style={[styles.rows, { backgroundColor: palette.surface }]}>
          {album.tracks.map(track => renderTrack(track, album, {
            onOpen: () => onOpenTrack(track), onAction: (key, target) => onAction(key, album, target), onRate: onTrackRate,
          }))}
        </View>
      </Section>
    </MusicDetailLayout>
  </View>;
}

export function TrackPage({ album, track, palette, formatDate, formatListenDate, renderScore, renderNotes,
  onBack, onRate, onAddListen, onOpenNotes, onDeleteListen, onOpenHistory }) {
  const railBack = useContext(ShellBackContext)?.shown;
  const listens = track.listens || [];
  const trackNumber = track.number && track.disc > 1
    ? uiMessage('%(value_1)s (Disc %(value_2)s)', track.number, track.disc) : track.number;
  const facts = [fact('track', uiText('TRACK'), trackNumber),
    fact('duration', uiText('DURATION'), track.duration), fact('released', uiText('RELEASE DATE'), album?.releaseDate ? formatDate(album.releaseDate) : '')].filter(Boolean);
  return <View>
    <MusicDetailHero image={album?.image} title={track.title} palette={palette}
      subtitle={[album?.artistName, album?.title].filter(Boolean).join(' • ')} onSubtitle={railBack ? undefined : onBack}>
      <View style={styles.scores}>{renderScore(track.score, onRate)}</View>
      <DetailActionBar palette={palette} primary={{ label: uiText("Add listen"), onPress: onAddListen }}
        quick={[
          { key: 'notes', icon: 'page', label: uiText("Notes"), onPress: onOpenNotes },
          { key: 'history', icon: 'history', label: uiText("Activity history"), onPress: onOpenHistory },
        ]} />
    </MusicDetailHero>
    <MusicDetailLayout sidebar={<><DetailMetadata title={uiText("Details")} facts={facts} palette={palette} /><Genres values={track.genres || album?.genres} palette={palette} /></>}>
      <Notes value={track.notes} palette={palette} renderNotes={renderNotes} onOpenNotes={onOpenNotes} />
      <Section title={uiText("Play history")} palette={palette}>
        <View style={[styles.rows, { backgroundColor: palette.surface }]}>
          {listens.length ? listens.map(entry => <View key={entry.id} style={[styles.historyRow, { borderBottomColor: palette.border }]}>
            <Text style={[styles.body, styles.historyText, { color: palette.textSecondary }]}>{formatListenDate(entry)}</Text>
            <Button label={uiText("Delete")} tone="ghost-danger" onPress={() => onDeleteListen(entry.id)} />
          </View>) : <Text style={[styles.body, styles.empty, { color: palette.textMuted }]}>{uiText("No plays recorded yet.")}</Text>}
        </View>
      </Section>
    </MusicDetailLayout>
  </View>;
}

export function ShowPage({ show, episodes = [], episodeTotal, episodeFilter, palette, renderScore, renderEpisode, renderFilters,
  onFilter, onLoadMore, hasMore, loadingEpisodes, onTrack, onHistory, onRate, onAction, onVisitWebsite, onRateEpisode, onManageEpisodes }) {
  const total = episodeTotal ?? show.episodeTotal ?? episodes.length;
  const listened = show.listenedCount ?? episodes.filter(episode => episode.played && !episode.inProgress).length;
  const filters = [
    { value: 'all', label: uiText('All'), count: total },
    { value: 'unplayed', label: uiText('Not listened to') },
    { value: 'in_progress', label: uiText('In progress') },
    { value: 'played', label: uiText('Listened') },
  ];
  const stats = [[uiText("PODCAST EPISODES"), total], [uiText("LISTENED"), listened]];
  if (show.totalMinutes) stats.push([uiText("TIME"), uiMessage("%(value_1)smin", show.totalMinutes)]);
  const filtered = episodes.filter(episode => episodeFilter === 'played' ? episode.played && !episode.inProgress
    : episodeFilter === 'in_progress' ? episode.inProgress : episodeFilter === 'unplayed' ? !episode.played : true);
  return <View>
    <MusicDetailHero image={show.image} title={show.title} subtitle={show.author ? uiMessage('by %(value_1)s', show.author) : ''} palette={palette}
      coverAction={<Button label={show.status ? uiText(show.status) : uiText('Add to Library')} onPress={onTrack} size="lg" />}>
      <Genres values={show.genres} palette={palette} />
      {onVisitWebsite ? <Pressable accessibilityRole="link" onPress={onVisitWebsite}>
        <Text style={[styles.website, { color: palette.textSecondary }]}>{uiText("Visit show website")}</Text>
      </Pressable> : null}
      <View style={styles.stats}>
        {stats.map(([label, value]) => <View key={label} style={[styles.stat, { backgroundColor: palette.surface }]}>
          <Text style={[styles.statLabel, { color: palette.textMuted }]}>{label}</Text>
          <Text style={[styles.statValue, { color: palette.text }]}>{value}</Text>
        </View>)}
        {renderScore(show.score, onRate)}
      </View>
      <Button label={uiText("Activity history")} tone="surface" onPress={onHistory} />
    </MusicDetailHero>
    <Section title={uiText("Podcast episodes")} large palette={palette} action={onManageEpisodes ? <Button label={uiText("Manage podcast episodes")} tone="surface" onPress={onManageEpisodes} /> : null}>
      {renderFilters(filters, episodeFilter, onFilter)}
      <View style={[styles.rows, { backgroundColor: palette.surface }]}>
        {filtered.map(episode => renderEpisode(episode, show, {
          onOpen: () => onAction('play', episode), onRate: onRateEpisode, onAction,
        }))}
        {!filtered.length ? <Text style={[styles.body, styles.empty, { color: palette.textMuted }]}>{uiText("No podcast episodes match this filter.")}</Text> : null}
      </View>
      {hasMore ? <Button label={uiText('Load more')} busy={loadingEpisodes} pendingLabel={uiText('Loading…')} tone="surface" onPress={onLoadMore} /> : null}
    </Section>
  </View>;
}

const styles = StyleSheet.create({
  hero: { marginBottom: 32 }, heroCompact: { gap: 32, marginBottom: 48 }, heroWide: { flexDirection: 'row', gap: 40 },
  coverColumn: { width: '25%', maxWidth: 250 }, coverCentered: { width: '100%', alignSelf: 'center' },
  cover: { width: '100%', borderRadius: 8, overflow: 'hidden', alignItems: 'center', justifyContent: 'center' },
  coverAction: { marginTop: 16 }, placeholder: { fontSize: 72 }, heroBody: { minWidth: 0 }, heroBodyWide: { flex: 1 },
  title: { fontSize: 30, lineHeight: 36, fontWeight: '700', marginBottom: 4 },
  subtitle: { fontSize: 14, lineHeight: 20, fontWeight: '500', marginBottom: 12 }, centered: { textAlign: 'center' },
  body: { fontSize: 16, lineHeight: 24 }, scores: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 16, marginBottom: 20 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 8, marginBottom: 24 },
  layout: { gap: 48 }, layoutWide: { flexDirection: 'row', gap: 40 }, sidebar: { gap: 24 },
  sidebarWide: { width: '25%', maxWidth: 250 }, content: { minWidth: 0, gap: 32 }, contentWide: { flex: 1 },
  section: { gap: 16 }, headingRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  heading: { fontSize: 20, lineHeight: 28, fontWeight: '700' }, largeHeading: { fontSize: 24, lineHeight: 32 },
  groupHeading: { fontSize: 18, lineHeight: 28, fontWeight: '600' }, more: { flexDirection: 'row', justifyContent: 'center', alignSelf: 'stretch' }, rows: { borderRadius: 8, overflow: 'hidden' },
  historyRow: { flexDirection: 'row', alignItems: 'center', gap: 16, padding: 16, borderBottomWidth: 1 }, historyText: { flex: 1 },
  empty: { padding: 16 }, stats: { flexDirection: 'row', flexWrap: 'wrap', gap: 16, marginBottom: 24 },
  stat: { padding: 12, borderRadius: 8, alignItems: 'center' }, statLabel: { fontSize: 12, lineHeight: 16, fontWeight: '600', marginBottom: 4 },
  statValue: { fontSize: 18, lineHeight: 28, fontWeight: '700' }, website: { fontSize: 14, lineHeight: 20, marginBottom: 16 },
});
