import { uiText } from '../ui/uiText';
import React, { useEffect, useState } from 'react';
import { Image, StyleSheet, Text, View } from 'react-native';
import { Button } from '../ui/Button';
import { DateTimePicker } from '../ui/DateTimePicker';
import { FormField } from '../ui/MediaCardFormControls';
import { GroupNote, GroupedSelectRow, GroupedTextRow, RowGroup } from '../ui/GroupedRows';
import { ParentPicker } from '../ui/ParentPicker.jsx';

// The adapter supplies choices, form values, parent search and save behavior.
export function ManualEntryView({ palette, options, renderPicker, draft, onChange, parent, onSelectParent, onParentQuery, onRetryParent, artist, album, onArtistQuery, onSelectArtist, onRetryArtist, onAlbumQuery, onSelectAlbum, onRetryAlbum, onSubmit, saving, message, error }) {
  const [imageFailed, setImageFailed] = useState(false);
  useEffect(() => setImageFailed(false), [draft.image]);
  const type = draft.media_type;
  const child = type === 'season' || type === 'episode';
  const music = type === 'music';
  const episode = type === 'episode';
  const dated = !['tv', 'season'].includes(type);
  const progress = !['tv', 'season', 'episode', 'podcast', 'music'].includes(type);
  const rowPalette = palette;
  const text = (name, label, placeholder, keyboardType, extra) => <GroupedTextRow key={name} label={label}
    value={draft[name] || ''} placeholder={placeholder} keyboardType={keyboardType} autoCapitalize={keyboardType ? 'none' : undefined}
    onChangeText={value => onChange(name, value)} palette={rowPalette} {...extra} />;
  const picker = (relation, title, placeholder, onQuery, onSelect, onRetry) => <ParentPicker title={title}
    plain placeholder={placeholder} query={relation.query} selectedId={relation.selectedId} results={relation.results}
    state={relation.state} palette={palette} onQueryChange={onQuery} onSelect={onSelect} onRetry={onRetry} />;
  const dateField = (name, label) => <FormField key={name} label={label} palette={palette}>
    <DateTimePicker value={draft[name] || ''} onChange={value => onChange(name, value)}
      trackTime={false} labels={{ field: label }} palette={palette} />
  </FormField>;
  const progressLabel = { anime: uiText('Progress (Episodes)'), manga: uiText('Progress (Chapters)'), game: uiText('Progress (Play Time)'), book: uiText('Progress (Pages)') }[type] || uiText('Progress');
  const parentPicker = child ? <ParentPicker title={episode ? uiText('Parent Season') : uiText('Parent TV Show')}
    plain placeholder={episode ? uiText('Search for a season...') : uiText('Search for a TV show...')}
    query={parent.query} selectedId={parent.selectedId} results={parent.results} state={parent.state}
    palette={palette} onQueryChange={onParentQuery} onSelect={onSelectParent} onRetry={onRetryParent} /> : null;
  const details = [
    music ? text('new_artist_name', uiText('New artist name'), uiText('Enter a name')) : null,
    music ? text('new_album_title', uiText('New album title'), uiText('Optional')) : null,
    child ? null : text('title', music ? uiText('Track title') : uiText('Title'), music ? uiText('Enter the track title') : uiText('Enter title')),
    child ? text(episode ? 'episode_number' : 'season_number', episode ? uiText('Episode Number') : uiText('Season Number'), '', 'number-pad') : null,
    music ? text('track_number', uiText('Track number'), '', 'number-pad') : null,
    music ? text('disc_number', uiText('Disc number'), '', 'number-pad') : null,
    text('image', uiText('Image URL'), uiText('Enter image URL'), 'url'),
    type === 'podcast' ? text('rss_feed_url', uiText('RSS Feed URL'), '', 'url') : null,
    !episode && options.ratings_enabled ? text('score', uiText('Score'), `0-${options.rating_scale_max}`, 'decimal-pad') : null,
    progress ? text('progress', progressLabel, '') : null,
    !episode ? <GroupedSelectRow key="status" label={uiText("Status")} value={draft.status} options={options.statuses.map(({ value, label }) => ({ value, label }))}
      palette={rowPalette} renderPicker={renderPicker} onChange={event => onChange('status', event.target.value)} /> : null,
    !episode ? text('notes', uiText('Notes'), uiText('Add any notes or comments...'), undefined, { multiline: true }) : null,
    !episode ? text('synopsis', uiText('Description'), uiText('Add a description...'), undefined, { multiline: true }) : null,
  ].filter(Boolean);
  return <View style={styles.page}>
    <Text role="heading" aria-level={1} style={[styles.title, { color: palette.text }]}>{uiText("Create Custom Entry")}</Text>
    <Text style={{ color: palette.textMuted }}>{uiText("Add a custom media entry to your collection if it's not available in the database.")}</Text>
    <RowGroup palette={rowPalette}>
      <GroupedSelectRow label={uiText("Media Type")} value={type} options={options.media_types.map(({ value, label }) => ({ value, label }))} palette={rowPalette} renderPicker={renderPicker}
        onChange={event => onChange('media_type', event.target.value)} />
    </RowGroup>
    {music ? <View style={styles.pickers}>
      {picker(artist, uiText('Artist'), uiText('Search for an artist...'), onArtistQuery, onSelectArtist, onRetryArtist)}
      {picker(album, uiText('Album'), uiText('Search for an album...'), onAlbumQuery, onSelectAlbum, onRetryAlbum)}
    </View> : null}
    {parentPicker}
    <RowGroup palette={rowPalette}>{details}</RowGroup>
    {dated ? <View style={styles.pickers}>
      {episode ? null : dateField('start_date', uiText('Start Date'))}
      {dateField('end_date', uiText('End Date'))}
    </View> : null}
    {draft.image && !imageFailed ? <Image source={{ uri: draft.image }} accessibilityLabel={uiText("Preview")}
      style={styles.preview} resizeMode="cover" onError={() => setImageFailed(true)} /> : null}
    {error ? <GroupNote tone="danger" palette={rowPalette}>{error}</GroupNote> : null}
    {message ? <GroupNote tone="success" palette={rowPalette}>{message}</GroupNote> : null}
    <View style={styles.submit}><Button label={uiText("Create Entry")} size="lg" busy={saving} onPress={onSubmit} /></View>
  </View>;
}

const styles = StyleSheet.create({
  page: { gap: 16 }, title: { fontSize: 30, fontWeight: '700' },
  pickers: { gap: 16 }, preview: { width: 80, height: 80, borderRadius: 6 },
  submit: { alignSelf: 'flex-end' },
});
