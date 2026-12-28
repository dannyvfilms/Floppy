import { AdaptivePresentationSheet, renderBrowseSheet } from './AdaptivePresentationSheet';
import React, { useEffect, useState } from 'react';
import {
  Image,
  Pressable,
  StyleSheet,
  Text,
  View,
  } from 'react-native';
import { Badge } from '../../../frontend/ui/Badge';
import { Button } from '../../../frontend/ui/Button';
import { GroupedRow, RowGroup } from '../../../frontend/ui/GroupedRows';
import { useAccountDisplay } from '../data/accountDisplay';
import { TrackDateRow } from '../../../frontend/ui/TrackDateRow';
import { DropdownItem } from '../../../frontend/ui/DropdownMenu';
import { ConfirmDialog } from '../../../frontend/settings/ConfirmDialog';
import { RatingSheet } from '../../../frontend/ui/RatingSheet';
import { TrackForm } from '../../../frontend/ui/TrackForm';
import { renderMonthYearWheels, renderTimeWheels } from '../surfaces/TrackDatePanels';
import { renderSelectRowPicker } from '../surfaces/SelectRowPicker';
import { trackSnapPoints } from '../surfaces/TrackPresentation';
import { draftKey } from '../../../frontend/ui/trackWhen';
import { MediaCard } from '../../../frontend/ui/MediaCard';
import { musicTrackRowModel, podcastEpisodeRowModel } from '../../../frontend/ui/cardModels';
import { MarkdownNotes } from '../../../frontend/ui/MarkdownNotes';
import { MarkdownPreview } from '../../../frontend/ui/MarkdownPreview';
import { EditorActions, FormError, FormStatus } from '../../../frontend/ui/MediaCardFormControls';
import { MusicRelationCard } from '../../../frontend/ui/MusicRelationCard';
import { ProgressBar } from '../../../frontend/ui/ProgressBar';
import { RatingChip } from '../../../frontend/ui/RatingChip';
import { RatingStars } from '../../../frontend/ui/RatingStars';
import { PodcastEpisodeManager } from '../../../frontend/ui/PodcastEpisodeManager';
import {
  mediaCardPalette,
  palette,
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

const STATUS_OPTIONS = ['Planning', 'In progress', 'Paused', 'Completed', 'Dropped'];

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

const dateTimeLabels = {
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

function star(lit, size = 20) {
  return <Text style={[styles.star, { fontSize: size, lineHeight: size, color: lit ? ratingPalette.lit : ratingPalette.unlit }]}>★</Text>;
}

function dateLabel(value) {
  const [year, month, day] = String(value || '').split('-').map(Number);
  if (!year || !month || !day) return value || 'No date';
  return `${MONTHS[month - 1]} ${day}, ${year}`;
}

function timeLabel(value) {
  const [hourText, minuteText] = String(value || '00:00').split(':');
  const hour = Number(hourText);
  const suffix = hour >= 12 ? 'PM' : 'AM';
  const shown = hour % 12 || 12;
  return `${shown}:${String(minuteText || '00').padStart(2, '0')} ${suffix}`;
}

export function listenDate(entry) {
  return `${dateLabel(entry.date)} · ${timeLabel(entry.time)}`;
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

function CoverArt({ image, title, shape = 'square', width = 200 }) {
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
  const { use12Hour } = useAccountDisplay();
  return <PodcastEpisodeManager use12Hour={use12Hour} open={open} episodes={state.episodes} palette={palette}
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
    <EditorActions label={label} cancelLabel="Cancel" onCancel={onClose} onSubmit={onConfirm} />
  </> });
}

export function DateEntryModal({ open, title, subtitle, value, onChange, onClose, onConfirm, confirmLabel = 'Save', suggestionDate = '', initialMode = null }) {
  const { use12Hour } = useAccountDisplay();
  const [mode, setMode] = useState(initialMode);
  useEffect(() => { if (!open) setMode(null); }, [open]);
  function choose(next) {
    setMode(null);
    onChange(next);
  }
  return <RatingSheet renderSheet={renderBrowseSheet} open={open} title={title} subtitle={subtitle}
    palette={palette} primaryLabel={confirmLabel} primaryDisabled={!value} onPrimary={onConfirm} onClose={onClose}>
    <RowGroup palette={palette}>
      <TrackDateRow use12Hour={use12Hour} label="End" value={value && !value.includes('T') ? `${value}T12:00` : value} trackTime mode={mode} onModeChange={setMode}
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
  const [discarding, setDiscarding] = useState(false);
  useEffect(() => {
    if (open) setDraft({ status, score, notes });
    setDiscarding(false);
  }, [open, status, score, notes]);
  const dirty = open && draftKey(draft) !== draftKey({ status, score, notes });
  const requestClose = () => (dirty ? setDiscarding(true) : onClose());
  // Framed like the main Tracking sheet: TrackForm owns the scrolling and its own Cancel and Save.
  return <AdaptivePresentationSheet isPresented={open} title={title} subtitle={subtitle} titleColor={palette.text}
    subtitleColor={palette.textMuted} containerColor={palette.sidebar} onDismiss={requestClose} onClose={requestClose} snapPoints={trackSnapPoints()}
    dismissGuarded={dirty} stableDismissGuard>
    <View style={styles.trackingBody}>
      <TrackForm model={musicTracking} embedded grouped showHeader={false} palette={palette}
        values={draft} onChange={(name, value) => setDraft(current => ({ ...current, [name]: value }))}
        onClose={requestClose} MarkdownRenderer={MarkdownPreview} renderSelectPicker={renderSelectRowPicker}
        onSubmit={values => onSave({ ...values, score: values.score == null || values.score === '' ? null : Number(values.score) })} />
      <ConfirmDialog systemAlert visible={discarding} title="Discard changes?" message="Your changes have not been saved."
        confirmLabel="Discard Changes" cancelLabel="Keep Editing" palette={palette}
        onCancel={() => setDiscarding(false)} onConfirm={() => { setDiscarding(false); onClose(); }} />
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
  rowList: { gap: spacing.md },
  historyDate: { color: palette.text, fontSize: 13, fontWeight: '600' },
  historyMeta: { color: palette.textMuted, fontSize: 11 },
  emptyPanel: { borderWidth: 1, borderColor: palette.border, borderRadius: radius.md, backgroundColor: palette.surface, padding: spacing.lg, alignItems: 'center' },
  emptyText: { color: palette.textMuted, fontSize: 13 },
  browseRow: { flexDirection: 'row', alignItems: 'center', gap: spacing.md, borderWidth: 1, borderColor: palette.border, borderRadius: radius.md, backgroundColor: palette.surface, padding: spacing.md },
  browsePressed: { opacity: 0.8 },
  browseCopy: { flex: 1, minWidth: 0, gap: 2 },
  trackingBody: { flex: 1, paddingHorizontal: spacing.lg },
});
