import { uiLabels } from './uiText';
import React, { useState } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import { Button } from './Button';
import { Dialog } from './controls/Dialog';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { GroupedRow, GroupedTextRow, ManagementRow, RowGroup } from './GroupedRows';
import { FormError, FormStatus } from './MediaCardFormControls';
import { RatingSheet } from './RatingSheet';
import { TrackDateRow } from './TrackDateRow';
import { renderTimeSteppers } from './trackDatePanels';
import { themePalette } from './themePalette';

const DEFAULT_LABELS = uiLabels({
  trigger: 'Manage episodes',
  title: 'Manage episodes',
  add: 'Add episode',
  edit: 'Edit',
  editTitle: 'Edit episode',
  delete: 'Delete',
  save: 'Save',
  cancel: 'Cancel',
  close: 'Close',
  loading: 'Loading episodes…',
  loadFailed: 'Could not load episodes.',
  retry: 'Try again',
  empty: 'No episodes yet.',
  deleteConfirm: 'Delete this episode?',
  deleteNote: 'Its play history stays in your account.',
  titleField: 'Episode title',
  descriptionField: 'Description',
  episodeNumberField: 'Episode number',
  seasonNumberField: 'Season number',
  publishedField: 'Published',
  durationField: 'Duration',
  durationHelp: 'mm:ss',
  linksGroup: 'Links',
  discardTitle: 'Discard changes?',
  discardMessage: 'Your changes have not been saved.',
  discard: 'Discard',
  keepEditing: 'Keep Editing',
  audioField: 'Audio URL',
  websiteField: 'Website URL',
  imageField: 'Artwork URL',
  saveFailed: 'Could not save the episode.',
  deleteFailed: 'Could not delete the episode.',
});

const DEFAULT_PALETTE = themePalette([
  'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted', 'accent',
  'accentContrast:onAccentStrong', 'danger',
], {
  radius: 8,
  focusStyle: {},
});

const EMPTY_FORM = {
  title: '',
  description: '',
  episode_number: '',
  season_number: '',
  published: '',
  duration: '',
  audio_url: '',
  website_url: '',
  image: '',
};

function text(labels, key) {
  return labels[key] || DEFAULT_LABELS[key] || '';
}

function episodeFormValues(episode) {
  if (!episode) return { ...EMPTY_FORM };
  return {
    title: episode.title || '',
    description: episode.description || '',
    episode_number: episode.episodeNumber ?? '',
    season_number: episode.seasonNumber ?? '',
    published: episode.published || '',
    duration: episode.duration || '',
    audio_url: episode.audioUrl || '',
    website_url: episode.websiteUrl || '',
    image: episode.imageUrl || '',
  };
}

function episodeMeta(episode, labels) {
  const parts = [];
  if (episode.episodeNumber) {
    parts.push(`${text(labels, 'episodeNumberField')} ${episode.episodeNumber}`);
  }
  if (episode.published) parts.push(episode.published.replace('T', ' '));
  if (episode.duration) parts.push(episode.duration);
  return parts.join(' · ');
}

function ManagerForm({ use12Hour, values, errors, labels, palette, onChange, renderMonthYear, renderTime }) {
  const [dateMode, setDateMode] = useState(null);
  const message = name => (Array.isArray(errors[name]) ? errors[name].join(' ') : errors[name]);
  const row = (name, label, options = {}) => <GroupedTextRow key={name} label={text(labels, label)}
    value={values[name]} onChangeText={value => onChange(name, value)} error={message(name)}
    palette={palette} {...options} />;
  return <>
    <RowGroup variant="inset" palette={palette}>
      {row('title', 'titleField', { required: true })}
      {row('description', 'descriptionField', { multiline: true })}
    </RowGroup>
    <RowGroup variant="inset" palette={palette}>
      {row('season_number', 'seasonNumberField', { keyboardType: 'number-pad' })}
      {row('episode_number', 'episodeNumberField', { keyboardType: 'number-pad' })}
    </RowGroup>
    <RowGroup variant="inset" palette={palette}>
      <TrackDateRow label={text(labels, 'publishedField')} value={values.published} trackTime use12Hour={use12Hour}
        error={message('published')} mode={dateMode} onModeChange={setDateMode} palette={palette} labels={labels}
        onChange={value => onChange('published', value)} renderMonthYear={renderMonthYear} renderTime={renderTime} />
      {row('duration', 'durationField', { placeholder: text(labels, 'durationHelp') })}
    </RowGroup>
    <RowGroup variant="inset" title={text(labels, 'linksGroup')} palette={palette}>
      {row('audio_url', 'audioField', { keyboardType: 'url' })}
      {row('website_url', 'websiteField', { keyboardType: 'url' })}
      {row('image', 'imageField', { keyboardType: 'url' })}
    </RowGroup>
  </>;
}

export function PodcastEpisodeManager({
  open = false,
  renderSheet,
  renderMonthYearWheels,
  renderTimeWheels = renderTimeSteppers,
  use12Hour,
  status = 'idle',
  episodes = [],
  loadError = '',
  labels: suppliedLabels,
  palette: suppliedPalette,
  onOpen,
  onClose,
  onRetry,
  onSave,
  onDelete,
}) {
  const labels = { ...DEFAULT_LABELS, ...(suppliedLabels || {}) };
  const palette = { ...DEFAULT_PALETTE, ...(suppliedPalette || {}) };
  const [view, setView] = useState('list');
  const [editing, setEditing] = useState(null);
  const [values, setValues] = useState(EMPTY_FORM);
  const [fieldErrors, setFieldErrors] = useState({});
  const [saveError, setSaveError] = useState('');
  const [saving, setSaving] = useState(false);
  const [pendingDelete, setPendingDelete] = useState(null);
  const [deleteError, setDeleteError] = useState('');
  const [deleting, setDeleting] = useState(false);
  const [baseline, setBaseline] = useState(EMPTY_FORM);
  const [discarding, setDiscarding] = useState(false);

  function resetForm() {
    setFieldErrors({});
    setSaveError('');
    setSaving(false);
    setDiscarding(false);
  }

  function closeForm() {
    setView('list');
    resetForm();
  }

  function startForm(episode) {
    const next = episodeFormValues(episode);
    setEditing(episode);
    setValues(next);
    setBaseline(next);
    resetForm();
    setView('form');
  }

  function change(name, value) {
    setValues(current => ({ ...current, [name]: value }));
  }

  // Cancel, close, Back, Escape and the rail button all come through here.
  const dirty = Object.keys(EMPTY_FORM).some(name => String(values[name] ?? '') !== String(baseline[name] ?? ''));
  function requestCloseForm() {
    if (saving) return;
    if (dirty) setDiscarding(true);
    else closeForm();
  }

  async function submit() {
    if (saving || !values.title.trim()) return;
    setSaving(true);
    setFieldErrors({});
    setSaveError('');
    const result = await onSave?.(values, editing);
    if (!result || !result.ok) {
      setFieldErrors(result?.errors || {});
      setSaveError(result?.error || text(labels, 'saveFailed'));
      setSaving(false);
      return;
    }
    closeForm();
  }

  async function confirmDelete(episode) {
    if (deleting) return;
    setDeleting(true);
    setDeleteError('');
    const result = await onDelete?.(episode);
    setDeleting(false);
    if (!result || !result.ok) {
      setDeleteError(result?.error || text(labels, 'deleteFailed'));
      return;
    }
    setPendingDelete(null);
  }

  const removing = pendingDelete == null ? null : episodes.find(item => item.id === pendingDelete);

  // Its own presentation over the list, so the sheet toolbar (and the Duo rail) never
  // changes shape while one sheet is up.
  const editor = renderSheet || view === 'form' ? <RatingSheet renderSheet={renderSheet} open={open && view === 'form'}
    title={editing ? text(labels, 'editTitle') : text(labels, 'add')} palette={palette}
    cancelLabel={text(labels, 'cancel')} closeLabel={text(labels, 'close')} primaryLabel={text(labels, 'save')}
    primaryBusy={saving} primaryDisabled={!values.title.trim()} dismissGuarded={dirty}
    onPrimary={submit} onClose={requestCloseForm}>
    {saveError ? <FormError message={saveError} palette={palette} /> : null}
    <ManagerForm use12Hour={use12Hour} key={editing?.id ?? 'new'} values={values} errors={fieldErrors} labels={labels} palette={palette}
      onChange={change} renderMonthYear={renderMonthYearWheels} renderTime={renderTimeWheels} />
    <ConfirmDialog visible={view === 'form' && discarding} title={text(labels, 'discardTitle')}
      message={text(labels, 'discardMessage')} confirmLabel={text(labels, 'discard')}
      cancelLabel={text(labels, 'keepEditing')} palette={palette}
      onCancel={() => setDiscarding(false)} onConfirm={closeForm} />
  </RatingSheet> : null;

  // The native sheet already provides a single keyboard-aware scroller.
  const EpisodeList = renderSheet ? View : ScrollView;
  const listProps = renderSheet ? { style: styles.stack }
    : { keyboardShouldPersistTaps: 'handled', style: styles.scroll, contentContainerStyle: styles.stack };
  const body = <View style={styles.stack}>
    {status === 'loading' ? <FormStatus message={text(labels, 'loading')} tone="loading" palette={palette} /> : null}
    {status === 'error' ? <View style={styles.stack}>
      <FormError message={loadError || text(labels, 'loadFailed')} palette={palette} />
      <View style={styles.actionRow}>
        <Button label={text(labels, 'retry')} tone="surface" onPress={onRetry} />
      </View>
    </View> : null}
    {status === 'ready' ? <EpisodeList {...listProps}>
      {episodes.length === 0 ? <Text style={[styles.empty, { color: palette.textSecondary }]}>{text(labels, 'empty')}</Text> : null}
      {episodes.length ? <RowGroup variant="inset" palette={palette}>
        {episodes.map(episode => <ManagementRow key={episode.id} title={episode.title}
          detail={episodeMeta(episode, labels)} palette={palette} closeLabel={text(labels, 'close')}
          menuLabel={`${text(labels, 'title')}: ${episode.title}`}
          primary={{ label: `${text(labels, 'edit')} ${episode.title}`, onPress: () => startForm(episode) }}
          actions={[{ label: `${text(labels, 'delete')} ${episode.title}`, destructive: true,
            onPress: () => { setPendingDelete(episode.id); setDeleteError(''); } }]} />)}
      </RowGroup> : null}
    </EpisodeList> : null}
    {status === 'ready' ? <RowGroup variant="inset" palette={palette}>
      <GroupedRow label={text(labels, 'add')} tone="accent" palette={palette} onPress={() => startForm(null)} />
    </RowGroup> : null}
    {editor}
    <ConfirmDialog visible={Boolean(removing)} title={text(labels, 'deleteConfirm')}
      message={removing ? `${removing.title}. ${text(labels, 'deleteNote')}` : ''}
      confirmLabel={text(labels, 'delete')} cancelLabel={text(labels, 'cancel')} busy={deleting}
      error={deleteError} palette={palette}
      onCancel={() => { setPendingDelete(null); setDeleteError(''); }}
      onConfirm={() => confirmDelete(removing)} />
  </View>;
  const title = text(labels, 'title');
  if (renderSheet) return renderSheet({ open, title, onClose, children: body });
  return <View>
    <Button label={text(labels, 'trigger')} tone="primary" onPress={onOpen} />
    {open ? <Dialog open title={title} closeLabel={text(labels, 'close')} onClose={onClose}
      palette={palette}>{body}</Dialog> : null}
  </View>;
}

const styles = StyleSheet.create({
  stack: { gap: 12 },
  scroll: { flexGrow: 0 },
  actionRow: { flexDirection: 'row', flexWrap: 'wrap', justifyContent: 'flex-end', gap: 8 },
  empty: { fontSize: 13, paddingVertical: 8 },
});
