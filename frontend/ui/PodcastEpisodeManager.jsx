import React, { useState } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import { Button } from './Button';
import { Dialog } from './controls/Dialog';
import { ManagementRow, RowGroup } from './GroupedRows';
import { EditorActions, FormError, FormStatus, FormTextField } from './MediaCardFormControls';

const DEFAULT_LABELS = {
  trigger: 'Manage episodes',
  title: 'Manage episodes',
  add: 'Add episode',
  edit: 'Edit',
  delete: 'Delete',
  save: 'Save',
  cancel: 'Cancel',
  close: 'Close',
  back: 'Back to episodes',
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
  publishedField: 'Publication date',
  durationField: 'Duration',
  durationHelp: 'Minutes, mm:ss or h:mm:ss.',
  audioField: 'Audio URL',
  websiteField: 'Website URL',
  imageField: 'Artwork URL',
  saveFailed: 'Could not save the episode.',
  deleteFailed: 'Could not delete the episode.',
};

const DEFAULT_PALETTE = {
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#3f3f46',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  accent: '#6366f1',
  accentContrast: '#ffffff',
  danger: '#f87171',
  radius: 8,
  focusStyle: {},
};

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

function ManagerForm({ values, errors, labels, palette, onChange }) {
  const fields = [
    ['title', labels.titleField, { required: true }],
    ['description', labels.descriptionField, { multiline: true }],
    ['episode_number', labels.episodeNumberField, { keyboardType: 'number-pad' }],
    ['season_number', labels.seasonNumberField, { keyboardType: 'number-pad' }],
    ['published', labels.publishedField, { placeholder: 'YYYY-MM-DDTHH:MM' }],
    ['duration', labels.durationField, { help: labels.durationHelp }],
    ['audio_url', labels.audioField, { keyboardType: 'url' }],
    ['website_url', labels.websiteField, { keyboardType: 'url' }],
    ['image', labels.imageField, { keyboardType: 'url' }],
  ];
  return <View style={styles.form}>
    {fields.map(([name, label, options]) => <FormTextField
      key={name}
      label={label}
      value={values[name]}
      onChangeText={value => onChange(name, value)}
      error={Array.isArray(errors[name]) ? errors[name].join(' ') : errors[name]}
      palette={palette}
      required={Boolean(options.required)}
      multiline={Boolean(options.multiline)}
      keyboardType={options.keyboardType || 'default'}
      help={options.help}
      placeholder={options.placeholder}
      accessibilityLabel={label}
    />)}
  </View>;
}

export function PodcastEpisodeManager({
  open = false,
  renderSheet,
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

  function resetForm() {
    setFieldErrors({});
    setSaveError('');
    setSaving(false);
  }

  function openList() {
    setView('list');
    setEditing(null);
    resetForm();
  }

  function startAdd() {
    setEditing(null);
    setValues({ ...EMPTY_FORM });
    resetForm();
    setView('form');
  }

  function startEdit(episode) {
    setEditing(episode);
    setValues(episodeFormValues(episode));
    resetForm();
    setView('form');
  }

  function change(name, value) {
    setValues(current => ({ ...current, [name]: value }));
  }

  async function submit() {
    if (saving) return;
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
    openList();
  }

  async function confirmDelete(episode) {
    if (deleting) return;
    setDeleting(true);
    setDeleteError('');
    const result = await onDelete?.(episode);
    if (!result || !result.ok) {
      setDeleteError(result?.error || text(labels, 'deleteFailed'));
      setDeleting(false);
      return;
    }
    setPendingDelete(null);
    setDeleting(false);
  }

  const removing = pendingDelete == null ? null : episodes.find(item => item.id === pendingDelete);
  const actions = removing ? <EditorActions palette={palette} destructive label={labels.delete}
    cancelLabel={labels.cancel} busy={deleting} onCancel={() => { setPendingDelete(null); setDeleteError(''); }}
    onSubmit={() => confirmDelete(removing)} />
    : view === 'form' ? <EditorActions palette={palette} label={labels.save} cancelLabel={labels.cancel}
      busy={saving} disabled={!values.title.trim()} onCancel={openList} onSubmit={submit} />
      : <EditorActions label={labels.add} palette={palette} onSubmit={startAdd} />;

  // The native sheet already provides a single keyboard-aware scroller.
  const EpisodeList = renderSheet ? View : ScrollView;
  const listProps = renderSheet ? { style: styles.stack }
    : { keyboardShouldPersistTaps: 'handled', style: styles.scroll, contentContainerStyle: styles.stack };
  const body = removing ? <View style={styles.stack}>
    <Text style={[styles.subject, { color: palette.text }]}>{removing.title}</Text>
    <Text style={{ color: palette.textSecondary }}>{text(labels, 'deleteNote')}</Text>
    {deleteError ? <FormError message={deleteError} palette={palette} /> : null}
  </View> : view === 'form' ? <View style={styles.stack}>
    {saveError ? <FormError message={saveError} palette={palette} /> : null}
    <ManagerForm
      values={values}
      errors={fieldErrors}
      labels={labels}
      palette={palette}
      onChange={change}
    />
  </View> : <View style={styles.stack}>
    {status === 'loading' ? <FormStatus message={text(labels, 'loading')} tone="loading" palette={palette} /> : null}
    {status === 'error' ? <View style={styles.stack}>
      <FormError message={loadError || text(labels, 'loadFailed')} palette={palette} />
      <View style={styles.actionRow}>
        <Button label={labels.retry} tone="surface" palette={palette} onPress={onRetry} />
      </View>
    </View> : null}
    {deleteError ? <FormError message={deleteError} palette={palette} /> : null}
    {status === 'ready' ? <EpisodeList {...listProps}>
      {episodes.length === 0 ? <Text style={[styles.empty, { color: palette.textSecondary }]}>{text(labels, 'empty')}</Text> : null}
      {episodes.length ? <RowGroup palette={palette}>
        {episodes.map(episode => <ManagementRow key={episode.id} title={episode.title}
          detail={episodeMeta(episode, labels)} palette={palette} closeLabel={labels.close}
          menuLabel={`${labels.title}: ${episode.title}`}
          primary={{ label: `${labels.edit} ${episode.title}`, onPress: () => startEdit(episode) }}
          actions={[{ label: `${labels.delete} ${episode.title}`, destructive: true,
            onPress: () => { setPendingDelete(episode.id); setDeleteError(''); } }]} />)}
      </RowGroup> : null}
    </EpisodeList> : null}
  </View>;
  const title = removing ? text(labels, 'deleteConfirm') : view === 'form'
    ? (editing ? labels.edit : labels.add) : text(labels, 'title');
  if (renderSheet) return renderSheet({ open, title, onClose, actions, children: body });
  return <View>
    <Button label={labels.trigger} tone="primary" palette={palette} onPress={onOpen} />
    {open ? <Dialog open title={title} closeLabel={labels.close} onClose={onClose}
      palette={palette} actions={actions}>{body}</Dialog> : null}
  </View>;
}

const styles = StyleSheet.create({
  stack: { gap: 12 },
  form: { gap: 12 },
  scroll: { flexGrow: 0 },
  subject: { fontSize: 17, fontWeight: '600' },
  actionRow: { flexDirection: 'row', flexWrap: 'wrap', justifyContent: 'flex-end', gap: 8 },
  empty: { fontSize: 13, paddingVertical: 8 },
});
