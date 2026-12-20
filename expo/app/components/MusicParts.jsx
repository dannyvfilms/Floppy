import { AdaptivePresentationSheet, renderBrowseSheet } from './AdaptivePresentationSheet';
import React, { useEffect, useState } from 'react';
import {
  Image,
  Pressable,
  StyleSheet,
  Text,
  View,
  useWindowDimensions,
} from 'react-native';
import { Badge } from '../../../frontend/ui/Badge';
import { Button } from '../../../frontend/ui/Button';
import { GroupedRow, RowGroup } from '../../../frontend/ui/GroupedRows';
import { TrackDateRow } from '../../../frontend/ui/TrackDateRow';
import { DropdownItem } from '../../../frontend/ui/DropdownMenu';
import { ConfirmDialog } from '../../../frontend/settings/ConfirmDialog';
import { RatingSheet } from '../../../frontend/ui/RatingSheet';
import { TrackForm } from '../../../frontend/ui/TrackForm';
import { renderMonthYearWheels, renderTimeWheels } from '../surfaces/TrackDatePanels';
import { renderSelectRowPicker } from '../surfaces/SelectRowPicker';
import { MediaCard } from '../../../frontend/ui/MediaCard';
import { musicTrackRowModel, podcastEpisodeRowModel } from '../../../frontend/ui/cardModels';
import { MarkdownNotes } from '../../../frontend/ui/MarkdownNotes';
import { MarkdownPreview } from '../../../frontend/ui/MarkdownPreview';
import { MusicAlbumGrid } from '../../../frontend/ui/MusicAlbumCard';
import { EditorActions, FormError, FormStatus } from '../../../frontend/ui/MediaCardFormControls';
import { MusicRelationCard } from '../../../frontend/ui/MusicRelationCard';
import { ProgressBar } from '../../../frontend/ui/ProgressBar';
import { RatingChip } from '../../../frontend/ui/RatingChip';
import { RatingStars } from '../../../frontend/ui/RatingStars';
import { PodcastEpisodeManager } from '../../../frontend/ui/PodcastEpisodeManager';
import {
  mediaCardPalette,
  palette,
  progressDetailPalette,
  radius,
  ratingPalette,
  spacing,
} from '../theme';
import { actionIcons } from '../../../frontend/ui/actionIcons';

// The date picker's quick actions always reflect the device clock.
function quickActionDate(action, now = new Date()) {
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  const date = `${now.getFullYear()}-${month}-${day}`;
  if (action !== 'just-finished') return date;
  const hours = String(now.getHours()).padStart(2, '0');
  const minutes = String(now.getMinutes()).padStart(2, '0');
  return `${date}T${hours}:${minutes}`;
}

// Django's "N j, Y" month names, as the web prints them.
const MONTHS = ['Jan.', 'Feb.', 'March', 'April', 'May', 'June', 'July',
  'Aug.', 'Sept.', 'Oct.', 'Nov.', 'Dec.'];

export const STATUS_OPTIONS = ['Planning', 'In progress', 'Paused', 'Completed', 'Dropped'];

const STATUS_COLORS = {
  Completed: palette.success,
  'In progress': palette.accent,
  Paused: palette.warning,
  Planning: palette.link,
  Dropped: palette.danger,
};

const statusPalette = STATUS_OPTIONS.reduce((result, option) => {
  result[option] = { color: palette.onAccentStrong, backgroundColor: STATUS_COLORS[option] };
  return result;
}, {});

const outlinePalette = {
  outline: { color: palette.textSecondary, borderColor: palette.surfaceMuted, borderWidth: 1 },
};

const markdownPalette = {
  background: palette.background,
  surface: palette.surface,
  surfaceStrong: palette.surfaceStrong,
  border: palette.border,
  text: palette.text,
  textSecondary: palette.textSecondary,
  textMuted: palette.textMuted,
  accent: palette.accent,
  link: palette.accent,
  danger: palette.danger,
  codeBackground: palette.background,
  codeText: palette.text,
};

const markdownLabels = {
  write: 'Write',
  preview: 'Preview',
  hint: 'Markdown supported',
  heading: 'Heading',
  bold: 'Bold',
  italic: 'Italic',
  code: 'Code',
  link: 'Link',
  quote: 'Quote',
  bulletedList: 'Bulleted list',
  numberedList: 'Numbered list',
  emptyPreview: 'Nothing to preview yet.',
};

export const dateTimeLabels = {
  field: 'Listen date',
  notSet: 'Not set',
  openPicker: 'Open date picker',
  picker: 'Choose date',
  quickActions: 'Quick actions',
  clear: 'Clear date',
  close: 'Close date picker',
  previousMonth: 'Previous month',
  nextMonth: 'Next month',
  selectMonth: 'Select month',
  previousYear: 'Previous year',
  nextYear: 'Next year',
  selectYear: 'Select year',
  previousYears: 'Previous years',
  nextYears: 'Next years',
  year: 'Year',
  back: 'Back',
  time: 'Time',
  now: 'Now',
  none: 'None',
  suggestedDate: 'Suggested date',
  hour: 'Hour',
  minute: 'Minute',
  second: 'Second',
  earlierHour: 'Earlier hour',
  laterHour: 'Later hour',
  earlierMinute: 'Earlier minute',
  laterMinute: 'Later minute',
  earlierSecond: 'Earlier second',
  laterSecond: 'Later second',
  activity: 'View activity for',
};

const quickDateActions = [
  { id: 'today', label: 'Today' },
  { id: 'just-finished', label: 'Just Finished' },
];

export function star(lit, size = 20) {
  return <Text style={[styles.star, { fontSize: size, lineHeight: size, color: lit ? ratingPalette.lit : ratingPalette.unlit }]}>★</Text>;
}

export function dateLabel(value) {
  const [year, month, day] = String(value || '').split('-').map(Number);
  if (!year || !month || !day) return value || 'No date';
  return `${MONTHS[month - 1]} ${day}, ${year}`;
}

export function timeLabel(value) {
  const [hourText, minuteText] = String(value || '00:00').split(':');
  const hour = Number(hourText);
  const suffix = hour >= 12 ? 'PM' : 'AM';
  const shown = hour % 12 || 12;
  return `${shown}:${String(minuteText || '00').padStart(2, '0')} ${suffix}`;
}

export function listenDate(entry) {
  return `${dateLabel(entry.date)} · ${timeLabel(entry.time)}`;
}

function durationLabel(minutes) {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (!hours) return `${rest}m`;
  return rest ? `${hours}h ${rest}m` : `${hours}h`;
}


function countLabel(count, singular, plural) {
  return count === 1 ? `1 ${singular}` : `${count} ${plural}`;
}

export function FilterChips({ options, value, onChange, label }) {
  return <View role="radiogroup" accessibilityLabel={label} style={styles.chipRow}>
    {options.map(option => {
      const selected = option.value === value;
      return <Pressable key={option.value}
        accessibilityRole="radio"
        accessibilityState={{ selected }}
        accessibilityLabel={option.count == null ? option.label : `${option.label}, ${option.count}`}
        onPress={() => onChange(option.value)}
        style={({ pressed }) => [styles.filterChip, selected && styles.filterChipActive, pressed && styles.filterChipPressed]}>
        <Text style={[styles.filterChipText, selected && styles.filterChipTextActive]}>
          {option.label}{option.count == null ? '' : ` ${option.count}`}
        </Text>
      </Pressable>;
    })}
  </View>;
}

export function SectionHeading({ title, meta, copy }) {
  return <View style={styles.sectionHeading}>
    <View style={styles.sectionTitleRow}>
      <Text role="heading" aria-level={2} style={styles.sectionTitle}>{title}</Text>
      {meta ? <Text style={styles.sectionMeta}>{meta}</Text> : null}
    </View>
    {copy ? <Text style={styles.sectionCopy}>{copy}</Text> : null}
  </View>;
}

export function StatCard({ label, value }) {
  return <View style={styles.statCard}>
    <Text style={styles.statLabel}>{label}</Text>
    <Text style={styles.statValue}>{value}</Text>
  </View>;
}

export function FactRow({ label, value }) {
  return <View style={styles.factRow}>
    <Text style={styles.factLabel}>{label}</Text>
    <Text style={styles.factValue}>{value}</Text>
  </View>;
}

export function ScoreChip({ value, onSelect, scaleMax = 10, label = 'Your score' }) {
  const [open, setOpen] = useState(false);
  return <RatingChip
    value={value}
    scaleMax={scaleMax}
    displayValue={value == null ? null : String(value)}
    cardDisplayValue={value == null ? null : `${value}`}
    layout="pill"
    labels={{ yourScore: label, rate: 'Rate', close: 'Close', addRating: 'Add rating', editRating: 'Edit rating' }}
    renderStar={star}
    palette={ratingPalette}
    open={open}
    onOpenChange={setOpen}
    onSelect={onSelect} />;
}

export function MusicBrainzScore({ rating, votes }) {
  if (rating == null) return null;
  return <View style={styles.mbScore}>
    <View style={styles.mbBadge}><Text style={styles.mbBadgeText}>MB</Text></View>
    <Text style={styles.mbValue}>{Number(rating).toFixed(1)}</Text>
    <Text style={styles.mbDivider}>|</Text>
    <Text style={styles.mbVotes}>{countLabel(votes, 'vote', 'votes')}</Text>
  </View>;
}

export function CoverArt({ image, title, shape = 'square', width = 200 }) {
  const [failed, setFailed] = useState(false);
  const aspect = shape === 'poster' ? 2 / 3 : shape === 'landscape' ? 16 / 9 : 1;
  useEffect(() => { setFailed(false); }, [image]);
  return <View style={[styles.cover, { width, aspectRatio: aspect }]}>
    {image && !failed
      ? <Image source={{ uri: image }} style={StyleSheet.absoluteFill} resizeMode="cover"
        accessible={false} accessibilityElementsHidden importantForAccessibility="no-hide-descendants"
        onError={() => setFailed(true)} />
      : <View style={styles.coverFallback}>
        <Text style={styles.coverGlyph}>♪</Text>
        <Text numberOfLines={2} style={styles.coverFallbackText}>{title}</Text>
      </View>}
  </View>;
}

export function MusicHero({ image, title, shape = 'square', eyebrow, subtitle, children }) {
  const { width } = useWindowDimensions();
  const stacked = width < 640;
  return <View style={[styles.hero, stacked && styles.heroStacked]}>
    <CoverArt image={image} title={title} shape={shape} width={stacked ? 168 : 208} />
    <View style={styles.heroBody}>
      {eyebrow ? <Text style={styles.heroEyebrow}>{eyebrow}</Text> : null}
      <Text role="heading" aria-level={1} style={[styles.heroTitle, stacked && styles.heroTitleStacked]}>{title}</Text>
      {subtitle ? <Text style={styles.heroSubtitle}>{subtitle}</Text> : null}
      {children}
    </View>
  </View>;
}

export function BadgeRow({ labels, status }) {
  return <View style={styles.badgeRow}>
    {status ? <Badge label={status} size="sm" tone={status} palette={statusPalette} /> : null}
    {labels.map(label => <Badge key={label} label={label} size="tag" tone="outline" palette={outlinePalette} />)}
  </View>;
}

export function PrimaryActions({ children }) {
  return <View style={styles.primaryActions}>{children}</View>;
}

export function MusicCardGrid({ items, renderItem, minWidth = 110, maxWidth = 178 }) {
  const { width } = useWindowDimensions();
  const columns = width >= 900 ? 6 : width >= 720 ? 4 : width >= 520 ? 3 : 2;
  const cardWidth = Math.floor(Math.min(maxWidth,
    Math.max(minWidth, (width - spacing.lg * 2 - (columns - 1) * spacing.md) / columns)));
  return <View style={styles.cardGrid}>
    {items.map((item, index) => renderItem(item, cardWidth, index))}
  </View>;
}

function MusicRatingPicker({ value, label, scaleMax, palette: colors, onSelect }) {
  return <RatingStars scaleMax={scaleMax} value={value} label={label} onSelect={onSelect}
    palette={colors} renderStar={lit => <Text style={[styles.star, {
      color: lit ? colors.lit : colors.unlit,
    }]}>★</Text>} />;
}




export function TrackRow({ track, onOpen, onAction, onRate }) {
  const model = musicTrackRowModel(track, { ratingEditable: track.musicId != null });
  return <MediaCard model={model}
    labels={{ rate: 'Rate', close: 'Close' }}
    palette={mediaCardPalette}
    onOpen={() => onOpen?.(track)}
    onAction={action => onAction?.(action.key, track)}
    onRate={score => onRate?.(track, score)}
    renderRating={MusicRatingPicker} />;
}

export function EpisodeRow({ episode, showImage, onOpen, onAction, onRate }) {
  const model = podcastEpisodeRowModel(episode, showImage, { ratingEditable: Boolean(episode.episodeId && onRate && (episode.played || episode.inProgress || episode.score != null)) });
  return <MediaCard model={model}
    labels={{ rate: 'Rate', close: 'Close' }}
    palette={mediaCardPalette}
    onOpen={() => onOpen?.(episode)}
    onAction={action => onAction?.(action.key, episode)}
    onRate={score => onRate?.(episode, score)}
    renderRating={MusicRatingPicker} />;
}

// "Played 12 times • Nov. 5, 2026 - Nov. 8, 2026", as the web subtitle prints it.
function activityLine(plays, first, last) {
  const played = plays ? (plays === 1 ? 'Played once' : `Played ${plays} times`) : '';
  const range = first && last && first !== last
    ? `${dateLabel(first)} - ${dateLabel(last)}`
    : dateLabel(first || last || '');
  return [played, first || last ? range : ''].filter(Boolean).join(' \u2022 ');
}

function collectionValue(count, total) {
  const percent = total ? Math.round((count / total) * 100) : 0;
  return `${count}/${total} \u2022 ${percent}%`;
}

export function ArtistPage({ artist, albums, onOpenAlbum, onTrack, onHistory, onRate, onSyncMembers }) {
  const origin = artist.origin || '';
  const formed = artist.formed || '';
  const collection = artist.collection || {};
  const mbRating = artist.musicbrainz?.rating ?? null;
  const mbVotes = artist.musicbrainz?.votes ?? null;
  return <View style={styles.page}>
    <MusicHero image={artist.image} title={artist.name} shape="poster"
      eyebrow={artist.type}
      subtitle={[origin, formed ? `Formed ${formed}` : ''].filter(Boolean).join(' · ')}>
      {activityLine(artist.totalPlays, artist.firstListened, artist.lastListened)
        ? <Text style={styles.bio}>{activityLine(artist.totalPlays, artist.firstListened, artist.lastListened)}</Text>
        : null}
      <BadgeRow labels={artist.genres || []} status={artist.status} />
      <View style={styles.scoreRow}>
        <MusicBrainzScore rating={mbRating} votes={mbVotes} />
        <ScoreChip value={artist.score} onSelect={onRate} />
      </View>
      <PrimaryActions>
        <Button label={artist.status || 'Add to Library'} onPress={onTrack} />
        <Button label="Activity history" tone="surface" onPress={onHistory} />
        {onSyncMembers ? <Button label="Sync members" tone="surface" onPress={onSyncMembers} /> : null}
      </PrimaryActions>
      {artist.bio ? <Text style={styles.bio}>{artist.bio}</Text> : null}
    </MusicHero>

    <View style={styles.panel}>
      <SectionHeading title="Details" />
      {artist.type ? <FactRow label="Type" value={artist.type} /> : null}
      {origin ? <FactRow label="Origin" value={origin} /> : null}
      {formed ? <FactRow label="Formed" value={formed} /> : null}
      <FactRow label="Releases" value={String(albums.length)} />
      {artist.totalPlays != null ? <FactRow label="Plays" value={String(artist.totalPlays)} /> : null}
      {collection.albums != null && collection.totalAlbums != null
        ? <FactRow label="Collected albums" value={collectionValue(collection.albums, collection.totalAlbums)} />
        : null}
      {collection.tracks != null && collection.totalTracks != null
        ? <FactRow label="Collected tracks" value={collectionValue(collection.tracks, collection.totalTracks)} />
        : null}
    </View>

    {(artist.relations?.members || []).length
      ? <View style={styles.section}>
        <SectionHeading title="Members" meta={String(artist.relations.members.length)} />
        <MusicCardGrid items={artist.relations.members}
          renderItem={(relation, width) => <MusicRelationCard key={relation.id} relation={relation} width={width} />} />
      </View>
      : null}

    {(artist.relations?.alsoIn || []).length
      ? <View style={styles.section}>
        <SectionHeading title="Also In" meta={String(artist.relations.alsoIn.length)} />
        <MusicCardGrid items={artist.relations.alsoIn}
          renderItem={(relation, width) => <MusicRelationCard key={relation.id} relation={relation} width={width} />} />
      </View>
      : null}

    <View style={styles.section}>
      <SectionHeading title="Discography" meta={countLabel(albums.length, 'release', 'releases')} />
      {(artist.discography || []).map(group => <View key={group.label} style={styles.group}>
        <View style={styles.groupHeading}>
          <Text style={styles.groupTitle}>{group.label}</Text>
          <Text style={styles.groupCount}>{countLabel(group.albums.length, 'release', 'releases')}</Text>
        </View>
        <MusicAlbumGrid albums={group.albums}
          onOpen={album => onOpenAlbum(album)} />
      </View>)}
    </View>
  </View>;
}

export function AlbumPage({ album, onBack, onOpenTrack, onTrack, onHistory, onRate, onAction, onTrackRate, onSyncMetadata, onChooseRelease }) {
  const subtitle = [album.artistName, album.year].filter(Boolean).join(' · ');
  return <View style={styles.page}>
    <View style={styles.inlineNav}>
      <Button label="Back to artist" tone="surface" onPress={onBack} />
    </View>
    <MusicHero image={album.image} title={album.title} shape="square"
      eyebrow={album.releaseType}
      subtitle={subtitle}>
      {album.totalTracks
        ? <Text style={styles.bio}>{[`Progress: ${album.libraryTracks}/${album.totalTracks}`,
          activityLine(0, album.firstListened, album.lastListened)].filter(Boolean).join(' \u2022 ')}</Text>
        : null}
      <BadgeRow labels={album.genres || []} status={null} />
      <View style={styles.scoreRow}>
        <ScoreChip value={album.score} onSelect={onRate} />
        {album.format ? <Badge label={album.format} size="sm" tone="outline" palette={outlinePalette} /> : null}
      </View>
      <PrimaryActions>
        <Button label={album.status || 'Add to Library'} onPress={onTrack} />
        <Button label="Activity history" tone="surface" onPress={onHistory} />
        {onSyncMetadata ? <Button label="Sync metadata" tone="surface" onPress={onSyncMetadata} /> : null}
        {onChooseRelease ? <Button label="Choose release" tone="surface" onPress={onChooseRelease} /> : null}
      </PrimaryActions>
    </MusicHero>

    <View style={styles.panel}>
      <SectionHeading title="Details" />
      {album.format ? <FactRow label="Format" value={album.format} /> : null}
      {album.releaseDate ? <FactRow label="Release date" value={dateLabel(album.releaseDate)} /> : null}
      <FactRow label="Tracks" value={String(album.tracks.length)} />
      {album.runtime ? <FactRow label="Total runtime" value={album.runtime} /> : null}
      {album.plays != null ? <FactRow label="Plays" value={String(album.plays)} /> : null}
    </View>

    {album.firstListened || album.lastListened || album.libraryTracks
      ? <View style={styles.panel}>
        <SectionHeading title="Your History" />
        {album.firstListened ? <FactRow label="First listened:" value={dateLabel(album.firstListened)} /> : null}
        {album.lastListened ? <FactRow label="Last listened:" value={dateLabel(album.lastListened)} /> : null}
        <FactRow label="Progress:" value={`${album.libraryTracks} / ${album.totalTracks}`} />
      </View>
      : null}

    <View style={styles.section}>
      <SectionHeading title="Tracks" meta={countLabel(album.tracks.length, 'track', 'tracks')}
        copy="Tap a track for its notes, score and play history. The action row records another listen and opens notes or history." />
      <View style={styles.rowList}>
        {album.tracks.map(track => <TrackRow key={track.id} track={{ ...track, image: album.image }}
          onOpen={() => onOpenTrack(track)}
          onAction={(key, target) => onAction(key, album, target)}
          onRate={onTrackRate} />)}
      </View>
    </View>
  </View>;
}

export function TrackPage({ album, track, onBack, onRate, onAddListen, onOpenNotes, onSaveNotes, onDeleteListen, onOpenHistory }) {
  const [scoreOpen, setScoreOpen] = useState(false);
  const [notes, setNotes] = useState(track.notes);
  const [saved, setSaved] = useState('');
  useEffect(() => {
    setNotes(track.notes);
  }, [track.id, track.notes]);
  useEffect(() => {
    setSaved('');
  }, [track.id]);
  const listens = track.listens || [];
  const playCount = track.playCount || listens.length;
  const lastPlayed = track.lastPlayed;
  return <View style={styles.page}>
    <View style={styles.inlineNav}>
      <Button label="Back to album" tone="surface" onPress={onBack} />
    </View>
    <MusicHero image={album.image} title={track.title} shape="square"
      eyebrow={`Track ${track.number} · ${album.title}`}
      subtitle={[album.artistName, track.duration].filter(Boolean).join(' · ')}>
      <BadgeRow labels={[`Track ${track.number}`, ...(track.duration ? [track.duration] : [])]} status={null} />
      <View style={styles.scoreRow}>
        <RatingChip value={track.score} scaleMax={10}
          displayValue={track.score == null ? null : String(track.score)}
          cardDisplayValue={track.score == null ? null : String(track.score)}
          labels={{ yourScore: 'Your score', rate: 'Rate', close: 'Close', addRating: 'Add rating', editRating: 'Edit rating' }}
          renderStar={star} palette={ratingPalette} open={scoreOpen} onOpenChange={setScoreOpen}
          onSelect={onRate} />
        <Text style={styles.metaText}>{countLabel(playCount, 'listen', 'listens')}</Text>
      </View>
      <PrimaryActions>
        <Button label="Add listen" onPress={onAddListen} />
        <Button label="Notes" tone="surface" onPress={onOpenNotes} />
        <Button label="Activity history" tone="surface" onPress={onOpenHistory} />
      </PrimaryActions>
    </MusicHero>

    <View style={styles.panel}>
      <SectionHeading title="Notes" copy="Private notes stay attached to this track and never create a listen." />
      <MarkdownNotes
        value={notes}
        onChangeText={value => { setNotes(value); setSaved(''); }}
        label="Track notes"
        labelHidden
        hint="Markdown supported"
        placeholder="What do you want to remember about this track?"
        accessibilityLabel="Track notes"
        labels={markdownLabels}
        palette={{ ...palette, ...markdownPalette }}
        Preview={MarkdownPreview} />
      <View style={styles.inlineEnd}>
        {saved ? <Text style={styles.savedText}>{saved}</Text> : null}
        <Button label="Save notes" onPress={() => { onSaveNotes(notes); setSaved('Notes saved'); }} />
      </View>
    </View>

    <View style={styles.section}>
      <SectionHeading title="Play history" meta={countLabel(playCount, 'listen', 'listens')} />
      {listens.length ? <View style={styles.rowList}>
        {listens.map((entry, index) => <View key={entry.id} style={styles.historyRow}>
          <View style={styles.historyCopy}>
            <Text style={styles.historyDate}>{listenDate(entry)}</Text>
            <Text style={styles.historyMeta}>{index === 0 ? 'Latest listen' : 'Repeat listen'}</Text>
          </View>
          <Button label="Delete" tone="ghost-danger" onPress={() => onDeleteListen(entry.id)} />
        </View>)}
      </View> : <View style={styles.rowList}>
        <View style={styles.historyRow}>
          <View style={styles.historyCopy}>
            <Text style={styles.historyDate}>
              {lastPlayed ? `Last listened ${dateLabel(lastPlayed.date)}` : 'Not listened yet'}
            </Text>
            <Text style={styles.historyMeta}>{countLabel(playCount, 'listen', 'listens')} recorded</Text>
          </View>
        </View>
      </View>}
    </View>
  </View>;
}

export function ShowPage({ show, episodes, episodeTotal, episodeFilter, onFilter, onLoadMore, hasMore,
  loadingEpisodes, onTrack, onHistory, onRate, onAction, onVisitWebsite, onRateEpisode, onManageEpisodes }) {
  const total = episodeTotal != null ? episodeTotal : episodes.length;
  const listened = episodes.filter(episode => episode.played && !episode.inProgress).length;
  const inProgress = episodes.filter(episode => episode.inProgress).length;
  const minutes = episodes.reduce((totalMinutes, episode) => (
    totalMinutes + (episode.played ? (episode.durationSeconds || 0) / 60 : 0)
  ), 0);
  const filtered = episodes.filter(episode => {
    if (episodeFilter === 'played') return episode.played && !episode.inProgress;
    if (episodeFilter === 'in_progress') return episode.inProgress;
    if (episodeFilter === 'unplayed') return !episode.played;
    return true;
  });
  // The web counts the show's play rows for "Progress: N/M".
  const progressListened = show.listenedCount ?? listened;
  const percent = total ? Math.round((progressListened / total) * 100) : 0;
  const filterOptions = [
    { value: 'all', label: 'All', count: total },
    { value: 'unplayed', label: 'Unplayed', count: Math.max(0, total - listened - inProgress) },
    { value: 'in_progress', label: 'In progress', count: inProgress },
    { value: 'played', label: 'Played', count: listened },
  ];
  return <View style={styles.page}>
    <MusicHero image={show.image} title={show.title} shape="square"
      eyebrow="Podcast"
      subtitle={show.author ? `by ${show.author}` : ''}>
      <Text style={styles.bio}>{`Progress: ${progressListened}/${total}`}</Text>
      <BadgeRow labels={show.genres || []} status={show.status} />
      <View style={styles.scoreRow}>
        <ScoreChip value={show.score} onSelect={onRate} />
        <Badge label={`${total} episodes`} size="sm" tone="outline" palette={outlinePalette} />
      </View>
      <PrimaryActions>
        <Button label={show.status || 'Add to Library'} onPress={onTrack} />
        <Button label="Activity history" tone="surface" onPress={onHistory} />
        {onVisitWebsite ? <Button label="Show website" tone="surface" onPress={onVisitWebsite} /> : null}
        {onManageEpisodes ? <Button label="Manage episodes" tone="surface" onPress={onManageEpisodes} /> : null}
      </PrimaryActions>
      {show.description ? <Text style={styles.bio}>{show.description}</Text> : null}
    </MusicHero>

    <View style={styles.statsRow}>
      <StatCard label="Episodes" value={String(total)} />
      <StatCard label="Listened" value={String(listened)} />
      <StatCard label="In progress" value={String(inProgress)} />
      <StatCard label="Time" value={durationLabel(Math.round(minutes))} />
    </View>

    <View style={styles.progressPanel}>
      <View style={styles.progressHeader}>
        <Text style={styles.progressLabel}>Show progress</Text>
        <Text style={styles.progressValue}>{percent}%</Text>
      </View>
      <ProgressBar percent={percent} height={8} palette={progressDetailPalette} label={`${percent}% of episodes played`} />
      <Text style={styles.progressCopy}>{progressListened} of {total} episodes played · {Math.max(0, total - listened - inProgress)} unplayed</Text>
    </View>

    <View style={styles.section}>
      <SectionHeading title="Episodes" meta={`${episodes.length} of ${total} loaded`}
        copy="Filter the feed, load older pages and record plays. Each play is dated and kept in the episode history." />
      <FilterChips label="Filter episodes" options={filterOptions} value={episodeFilter} onChange={onFilter} />
      <View style={styles.rowList}>
        {filtered.map(episode => <EpisodeRow key={episode.id} episode={episode} showImage={show.image}
          onOpen={() => onAction('play', episode)}
          onRate={onRateEpisode}
          onAction={(key, target) => onAction(key, target)} />)}
      </View>
      {!filtered.length ? <View style={styles.emptyPanel}>
        <Text style={styles.emptyText}>No episodes match this filter.</Text>
      </View> : null}
      {hasMore
        ? <View style={styles.loadMore}>
          <Button label={loadingEpisodes ? 'Loading…' : `Load more (${total - episodes.length} left)`}
            tone="surface" onPress={onLoadMore} />
        </View>
        : null}
    </View>
  </View>;
}

// Tracked artists, albums or shows: one tappable row each, with the loading,
// empty and error states the browse tabs share.
export function BrowseList({ rows, loading, error, emptyTitle, emptyCopy, onOpen, onRetry }) {
  if (loading) {
    return <View style={styles.emptyPanel}><Text style={styles.emptyText}>Loading…</Text></View>;
  }
  if (error) {
    return <View style={styles.emptyPanel}>
      <Text style={styles.emptyText}>{error}</Text>
      {onRetry ? <Button label="Try again" tone="surface" onPress={onRetry} /> : null}
    </View>;
  }
  if (!rows.length) {
    return <View style={styles.emptyPanel}>
      <Text style={styles.sectionTitle}>{emptyTitle}</Text>
      {emptyCopy ? <Text style={styles.emptyText}>{emptyCopy}</Text> : null}
    </View>;
  }
  return <View style={styles.rowList}>
    {rows.map(row => <Pressable key={row.key} accessibilityRole="button"
      accessibilityLabel={row.subtitle ? `${row.title}, ${row.subtitle}` : row.title}
      onPress={() => onOpen(row)}
      style={({ pressed }) => [styles.browseRow, pressed && styles.browsePressed]}>
      <CoverArt image={row.image} title={row.title} width={56} />
      <View style={styles.browseCopy}>
        <Text numberOfLines={2} style={styles.historyDate}>{row.title}</Text>
        {row.subtitle ? <Text numberOfLines={1} style={styles.historyMeta}>{row.subtitle}</Text> : null}
      </View>
      {row.status ? <Badge label={row.status} size="sm" palette={statusPalette} tone={row.status} /> : null}
    </Pressable>)}
  </View>;
}

// Releases (editions) of an album; picking one stores it for this account.
export function ReleasePickerModal({ open, title, state, onSelect, onClose }) {
  return renderBrowseSheet({ open, title, subtitle: 'Choose the release whose tracklist to use',
    subtitleColor: palette.textMuted, onClose, children: <>
      {state.loading ? <FormStatus message="Loading releases…" tone="loading" palette={palette} /> : null}
      {state.error ? <FormError message={state.error} palette={palette} /> : null}
      {!state.loading && !state.error && !state.releases.length
        ? <FormStatus message="No releases found for this album." palette={palette} /> : null}
      {state.releases.length ? <RowGroup palette={palette}>
        {state.releases.map(release => <DropdownItem key={release.id} label={release.title}
          description={release.detail} accessibilityRole="radio" selectionGutter
          checked={release.id === state.selectedId} disabled={state.saving} palette={palette}
          onPress={() => onSelect(release)} />)}
      </RowGroup> : null}
    </> });
}

export function ManageEpisodesModal({ open, showTitle, state, onSave, onDelete, onClose, onRetry }) {
  return <PodcastEpisodeManager open={open} episodes={state.episodes} palette={palette}
    status={state.loading ? 'loading' : state.error ? 'error' : 'ready'} loadError={state.error}
    onSave={onSave} onDelete={onDelete} onClose={onClose} onRetry={onRetry}
    renderMonthYearWheels={renderMonthYearWheels} renderTimeWheels={renderTimeWheels}
    renderSheet={props => renderBrowseSheet({ subtitle: showTitle, subtitleColor: palette.textMuted, ...props })} />;
}

export function MusicConfirmation({ open, title, message, onClose, onConfirm, label, destructive }) {
  // Only a loss takes ConfirmDialog's destructive emphasis; a regular action asks in a short sheet.
  if (destructive) return <ConfirmDialog visible={open} title={title} message={message} confirmLabel={label}
    palette={palette} onCancel={onClose} onConfirm={onConfirm} />;
  return renderBrowseSheet({ open, title, onClose, children: <>
    <Text style={{ color: palette.text }}>{message}</Text>
    <EditorActions label={label} cancelLabel="Cancel" palette={palette} onCancel={onClose} onSubmit={onConfirm} />
  </> });
}

export function DateEntryModal({ open, title, subtitle, value, onChange, onClose, onConfirm, confirmLabel = 'Save', suggestionDate = '', initialMode = null }) {
  const [mode, setMode] = useState(initialMode);
  useEffect(() => { if (!open) setMode(null); }, [open]);
  function choose(next) {
    setMode(null);
    onChange(next);
  }
  return <RatingSheet renderSheet={renderBrowseSheet} open={open} title={title} subtitle={subtitle}
    palette={palette} primaryLabel={confirmLabel} primaryDisabled={!value} onPrimary={onConfirm} onClose={onClose}>
    <RowGroup palette={palette}>
      <TrackDateRow label="End" value={value && !value.includes('T') ? `${value}T12:00` : value} trackTime mode={mode} onModeChange={setMode}
        onChange={onChange} palette={palette} labels={dateTimeLabels}
        renderMonthYear={renderMonthYearWheels} renderTime={renderTimeWheels} />
    </RowGroup>
    <RowGroup palette={palette}>
      {quickDateActions.map(action => <GroupedRow key={action.id} label={action.label}
        tone="accent" palette={palette} onPress={() => choose(quickActionDate(action.id))} />)}
      {suggestionDate ? <GroupedRow label="Release date" value={dateLabel(suggestionDate)}
        tone="accent" palette={palette} onPress={() => choose(suggestionDate)} /> : null}
    </RowGroup>
  </RatingSheet>;
}

// Music endpoints accept these three fields only. TrackForm owns their controls,
// validation and submit behavior. Keep the server's nullable 0–10 score.
const musicTracking = {
  fields: [
    { name: 'status', label: 'Status', options: STATUS_OPTIONS.map(value => ({ label: value, value })) },
    { name: 'score', label: 'Your score', type: 'number', min: 0, max: 10, scaleMax: 10 },
    { name: 'notes', label: 'Notes', type: 'textarea', help: 'Markdown supported' },
  ],
};

export function TrackingModal({ open, title, subtitle, status, score, notes, onClose, onSave }) {
  const [draft, setDraft] = useState({ status, score, notes });
  useEffect(() => {
    if (open) setDraft({ status, score, notes });
  }, [open, status, score, notes]);
  // Framed like the main Tracking sheet: TrackForm owns the scrolling and its own Cancel and Save.
  return <AdaptivePresentationSheet isPresented={open} title={title} subtitle={subtitle} titleColor={palette.text}
    subtitleColor={palette.textMuted} containerColor={palette.sidebar} onDismiss={onClose} onClose={onClose}>
    <View style={styles.trackingBody}>
      <TrackForm model={musicTracking} embedded grouped showHeader={false} palette={palette}
        values={draft} onChange={(name, value) => setDraft(current => ({ ...current, [name]: value }))}
        onClose={onClose} MarkdownRenderer={MarkdownPreview} renderSelectPicker={renderSelectRowPicker}
        onSubmit={values => onSave({ ...values, score: values.score == null || values.score === '' ? null : Number(values.score) })} />
    </View>
  </AdaptivePresentationSheet>;
}

export function NotesModal({ open, title, subtitle, value, error, onClose, onSave }) {
  const [draft, setDraft] = useState(value);
  const [discarding, setDiscarding] = useState(false);
  useEffect(() => { if (open) setDraft(value); setDiscarding(false); }, [open, value]);
  const dirty = (draft || '') !== (value || '');
  return <RatingSheet renderSheet={renderBrowseSheet} open={open} title={title} subtitle={subtitle}
    palette={palette} primaryLabel="Save" onPrimary={() => onSave(draft)} dismissGuarded={dirty}
    onClose={() => (dirty ? setDiscarding(true) : onClose())}>
    <MarkdownNotes grouped
      value={draft}
      onChangeText={setDraft}
      label="Notes"
      hint="Markdown supported"
      placeholder="What do you want to remember?"
      error={error}
      labels={markdownLabels}
      palette={{ ...palette, ...markdownPalette }}
      Preview={MarkdownPreview} />
    <ConfirmDialog visible={open && discarding} title="Discard changes?" message="Your changes have not been saved."
      confirmLabel="Discard" cancelLabel="Keep Editing" palette={palette}
      onCancel={() => setDiscarding(false)} onConfirm={() => { setDiscarding(false); onClose(); }} />
  </RatingSheet>;
}

const styles = StyleSheet.create({
  page: { gap: spacing.xl },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing.sm },
  filterChip: { borderWidth: 1, borderColor: palette.border, borderRadius: radius.pill, paddingHorizontal: spacing.md, paddingVertical: 6 },
  filterChipActive: { borderColor: palette.accent, backgroundColor: palette.surfaceStrong },
  filterChipPressed: { opacity: 0.75 },
  filterChipText: { color: palette.textMuted, fontSize: 12, fontWeight: '600' },
  filterChipTextActive: { color: palette.text },
  sectionHeading: { gap: 2 },
  sectionTitleRow: { flexDirection: 'row', alignItems: 'baseline', gap: spacing.sm },
  sectionTitle: { color: palette.text, fontSize: 18, fontWeight: '700' },
  sectionMeta: { color: palette.textMuted, fontSize: 12, fontWeight: '600' },
  sectionCopy: { color: palette.textMuted, fontSize: 12, lineHeight: 17 },
  statCard: { flexGrow: 1, minWidth: 92, borderRadius: radius.md, borderWidth: 1, borderColor: palette.border, backgroundColor: palette.surface, padding: spacing.md, gap: 4 },
  statLabel: { color: palette.textMuted, fontSize: 10, fontWeight: '700', letterSpacing: 0.8, textTransform: 'uppercase' },
  statValue: { color: palette.text, fontSize: 20, fontWeight: '700' },
  factRow: { flexDirection: 'row', justifyContent: 'space-between', gap: spacing.md, borderBottomWidth: 1, borderBottomColor: palette.border, paddingVertical: spacing.sm },
  factLabel: { color: palette.textMuted, fontSize: 12, fontWeight: '600' },
  factValue: { color: palette.textSecondary, fontSize: 12, flexShrink: 1, textAlign: 'right' },
  star: { fontWeight: '600' },
  mbScore: { flexDirection: 'row', alignItems: 'center', gap: 6, borderRadius: radius.pill, borderWidth: 1, borderColor: palette.border, backgroundColor: palette.dangerSoft, paddingRight: spacing.md },
  mbBadge: { width: 30, height: 30, borderRadius: 15, alignItems: 'center', justifyContent: 'center', borderWidth: 1, borderColor: palette.border, backgroundColor: palette.dangerSoft },
  mbBadgeText: { color: palette.text, fontSize: 9, fontWeight: '800', letterSpacing: 0.6 },
  mbValue: { color: palette.text, fontSize: 13, fontWeight: '700' },
  mbDivider: { color: palette.textMuted, fontSize: 13 },
  mbVotes: { color: palette.textSecondary, fontSize: 12 },
  cover: { borderRadius: radius.md, overflow: 'hidden', backgroundColor: palette.surfaceStrong },
  coverFallback: { flex: 1, alignItems: 'center', justifyContent: 'center', gap: 6, padding: spacing.md },
  coverGlyph: { color: palette.textMuted, fontSize: 36 },
  coverFallbackText: { color: palette.textMuted, fontSize: 12, textAlign: 'center' },
  hero: { flexDirection: 'row', gap: spacing.lg, alignItems: 'flex-start' },
  heroStacked: { flexDirection: 'column', alignItems: 'center' },
  heroBody: { flex: 1, minWidth: 0, gap: spacing.sm },
  heroEyebrow: { color: palette.accent, fontSize: 11, fontWeight: '700', letterSpacing: 0.8, textTransform: 'uppercase' },
  heroTitle: { color: palette.text, fontSize: 28, fontWeight: '700' },
  heroTitleStacked: { textAlign: 'center' },
  heroSubtitle: { color: palette.textMuted, fontSize: 13 },
  badgeRow: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing.sm, alignItems: 'center' },
  scoreRow: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing.sm, alignItems: 'center' },
  primaryActions: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing.sm },
  bio: { color: palette.textSecondary, fontSize: 13, lineHeight: 20 },
  panel: { borderWidth: 1, borderColor: palette.border, borderRadius: radius.md, backgroundColor: palette.surface, padding: spacing.lg, gap: spacing.xs },
  section: { gap: spacing.md },
  group: { gap: spacing.sm },
  groupHeading: { flexDirection: 'row', alignItems: 'baseline', justifyContent: 'space-between', gap: spacing.sm },
  groupTitle: { color: palette.textSecondary, fontSize: 15, fontWeight: '600' },
  groupCount: { color: palette.textMuted, fontSize: 11 },
  cardGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing.md },
  rowList: { gap: spacing.md },
  inlineNav: { flexDirection: 'row', justifyContent: 'flex-start' },
  inlineEnd: { flexDirection: 'row', alignItems: 'center', justifyContent: 'flex-end', gap: spacing.md },
  metaText: { color: palette.textMuted, fontSize: 12 },
  savedText: { color: palette.success, fontSize: 12 },
  historyRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: spacing.md, borderWidth: 1, borderColor: palette.border, borderRadius: radius.md, backgroundColor: palette.surface, padding: spacing.md },
  historyCopy: { gap: 2, flexShrink: 1 },
  historyDate: { color: palette.text, fontSize: 13, fontWeight: '600' },
  historyMeta: { color: palette.textMuted, fontSize: 11 },
  emptyPanel: { borderWidth: 1, borderColor: palette.border, borderRadius: radius.md, backgroundColor: palette.surface, padding: spacing.lg, alignItems: 'center' },
  emptyText: { color: palette.textMuted, fontSize: 13 },
  statsRow: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing.sm },
  progressPanel: { borderWidth: 1, borderColor: palette.border, borderRadius: radius.md, backgroundColor: palette.surface, padding: spacing.lg, gap: spacing.sm },
  progressHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: spacing.md },
  progressLabel: { color: palette.text, fontSize: 14, fontWeight: '600' },
  progressValue: { color: palette.text, fontSize: 14, fontWeight: '700' },
  progressCopy: { color: palette.textMuted, fontSize: 12 },
  browseRow: { flexDirection: 'row', alignItems: 'center', gap: spacing.md, borderWidth: 1, borderColor: palette.border, borderRadius: radius.md, backgroundColor: palette.surface, padding: spacing.md },
  browsePressed: { opacity: 0.8 },
  browseCopy: { flex: 1, minWidth: 0, gap: 2 },
  loadMore: { flexDirection: 'row', justifyContent: 'center', paddingTop: spacing.sm },
  trackingBody: { flex: 1, paddingHorizontal: spacing.lg },
});
