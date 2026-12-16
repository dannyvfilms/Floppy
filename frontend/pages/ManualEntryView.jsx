import { uiText } from '../ui/uiText';
import React, { useEffect, useState } from 'react';
import { Image, StyleSheet, Text, View } from 'react-native';
import { Button } from '../ui/Button';
import { DateTimePicker } from '../ui/DateTimePicker';
import { Icon } from '../ui/Icon';
import { FormError, FormStatus, FormTextField } from '../ui/MediaCardFormControls';
import { ParentPicker } from '../ui/ParentPicker';
import { SelectField } from '../ui/SelectField';
import { TextField } from '../ui/TextField';
import { actionIcons } from '../ui/actionIcons';

// The adapter supplies choices, form values, parent search and save behavior.
export function ManualEntryView({ palette, options, draft, onChange, parent, onSelectParent, onParentQuery, onRetryParent, onSubmit, saving, message, error }) {
  const [imageFailed, setImageFailed] = useState(false);
  useEffect(() => setImageFailed(false), [draft.image]);
  const type = draft.media_type;
  const child = type === 'season' || type === 'episode';
  const episode = type === 'episode';
  const dated = !['tv', 'season'].includes(type);
  const progress = !['tv', 'season', 'episode', 'podcast'].includes(type);
  const fieldPalette = { ...palette, inputBackground: palette.surfaceStrong };
  const field = (name, label, placeholder, fieldType) => <TextField key={name} label={label} value={draft[name] || ''}
    placeholder={placeholder} type={fieldType} onChangeText={value => onChange(name, value)} palette={fieldPalette}
    labelStyle={[styles.label, { color: palette.textSecondary }]} inputStyle={styles.fieldInput} />;
  const textarea = (name, label, placeholder) => <FormTextField label={label} multiline value={draft[name] || ''}
    onChangeText={value => onChange(name, value)} placeholder={placeholder} palette={fieldPalette} />;
  const dateField = (name, label) => <View style={styles.dateField}>
    <Text style={[styles.label, { color: palette.textSecondary }]}>{label}</Text>
    <DateTimePicker value={draft[name] || ''} onChange={value => onChange(name, value)}
      trackTime={false} labels={{ field: label }} palette={palette} />
  </View>;
  return <View style={styles.page}>
    <Text role="heading" aria-level={1} style={[styles.title, { color: palette.text }]}>{uiText("Create Custom Entry")}</Text>
    <Text style={{ color: palette.textMuted }}>{uiText("Add a custom media entry to your collection if it's not available in the database.")}</Text>
    <View style={[styles.form, { backgroundColor: palette.surface }]}>
      <SelectField label={uiText("Media Type")} name="media_type" value={type} options={options.media_types}
        palette={{ ...palette, surface: palette.surfaceStrong }} iconChevron
        labelStyle={[styles.label, { color: palette.textSecondary }]} triggerStyle={styles.fieldInput} triggerTextStyle={{ fontSize: 16 }}
        onChange={event => onChange('media_type', event.target.value)} />
      {child ? <ParentPicker title={episode ? uiText('Parent Season') : uiText('Parent TV Show')}
        plain
        placeholder={episode ? uiText('Search for a season...') : uiText('Search for a TV show...')}
        query={parent.query} selectedId={parent.selectedId} results={parent.results} state={parent.state}
        palette={palette} onQueryChange={onParentQuery} onSelect={onSelectParent} onRetry={onRetryParent} /> : field('title', uiText('Title'), uiText('Enter title'))}
      {child ? field(episode ? 'episode_number' : 'season_number', episode ? uiText('Episode Number') : uiText('Season Number'), '', 'number') : null}
      <View style={styles.imageRow}><View style={styles.imageField}>{field('image', uiText('Image URL'), uiText('Enter image URL'), 'url')}</View>
        <View style={[styles.preview, { backgroundColor: palette.surfaceStrong, borderColor: palette.fieldBorder }]}>
          {draft.image && !imageFailed ? <Image source={{ uri: draft.image }} accessibilityLabel={uiText("Preview")}
            style={StyleSheet.absoluteFill} resizeMode="cover" onError={() => setImageFailed(true)} />
            : <Icon spec={actionIcons.image} color={palette.textMuted} size={32} />}
        </View>
      </View>
      {type === 'podcast' ? field('rss_feed_url', uiText('RSS Feed URL'), '', 'url') : null}
      {!episode && options.ratings_enabled ? field('score', uiText('Score'), `0-${options.rating_scale_max}`, 'decimal') : null}
      {progress ? field('progress', type === 'anime' ? uiText('Progress (Episodes)') : type === 'manga' ? uiText('Progress (Chapters)') : type === 'game' ? uiText('Progress (Play Time)') : type === 'book' ? uiText('Progress (Pages)') : uiText('Progress'), '') : null}
      {!episode ? <SelectField label={uiText("Status")} value={draft.status} options={options.statuses}
        palette={{ ...palette, surface: palette.surfaceStrong }} iconChevron
        labelStyle={[styles.label, { color: palette.textSecondary }]} triggerStyle={styles.fieldInput} triggerTextStyle={{ fontSize: 16 }}
        onChange={event => onChange('status', event.target.value)} /> : null}
      {dated && !episode ? dateField('start_date', uiText('Start Date')) : null}
      {dated ? dateField('end_date', uiText('End Date')) : null}
      {!episode ? textarea('notes', uiText('Notes'), uiText('Add any notes or comments...')) : null}
      {!episode ? textarea('synopsis', uiText('Description'), uiText('Add a description...')) : null}
      <FormError message={error} palette={palette} />
      {message ? <FormStatus message={message} palette={palette} /> : null}
      <Button label={uiText('Create Entry')} pendingLabel={uiText('Creating...')} busy={saving}
        tone="primary" size="lg" width="full" onPress={onSubmit} palette={palette} />
    </View>
  </View>;
}

const styles = StyleSheet.create({
  page: { gap: 12 }, title: { fontSize: 30, fontWeight: '700' },
  form: { padding: 24, borderRadius: 8, gap: 24 }, label: { fontSize: 14, lineHeight: 20, fontWeight: '500' },
  fieldInput: { minHeight: 42, fontSize: 16, paddingVertical: 8 },
  imageRow: { flexDirection: 'row', gap: 16, alignItems: 'flex-end' }, imageField: { flex: 1, minWidth: 0 },
  preview: { width: 80, height: 80, borderWidth: 1, borderRadius: 6, overflow: 'hidden', alignItems: 'center', justifyContent: 'center' },
  dateField: { gap: 8 },
});
