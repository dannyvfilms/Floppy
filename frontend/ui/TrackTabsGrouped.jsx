import React, { useEffect, useState, useRef } from 'react';
import { SelectField } from './SelectField';
import { ALL_TYPES, startingType, tagLabel, tagsOfType, typeOptions, typeSummary } from './tagTypes';
import { StyleSheet, Text, View } from 'react-native';
import { Button } from './Button';
import { RowGroup, GroupedRow, GroupedSelectRow, GroupedSwitchRow, GroupedTextRow, GroupedListRow, GroupNote } from './GroupedRows';
import { EditorActions, FormError } from './MediaCardFormControls';
import { actionIcons } from './actionIcons';
import { lockedInput, useFieldLocks } from './fieldLocks';

// The Tracking tabs in the iOS grouped-list layout the Collection modal and the Media Details
// sidebar use. Native only: web keeps the compact form bodies in TrackFormTabs (see the
// component register entry for TRACK-FORM).

function Empty({ text, palette }) {
  return <Text style={[styles.empty, { color: palette.textMuted }]}>{text}</Text>;
}

// A row with a second muted line beneath it, for entries that carry a detail.
function DetailRow({ label, value, detail, palette }) {
  return <View>
    <GroupedRow label={label} value={value} palette={palette} />
    {detail ? <Text style={[styles.detail, { color: palette.textMuted }]}>{detail}</Text> : null}
  </View>;
}

function TagsBody({ tab, palette, labels, onTagToggle, onTagCreate }) {
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const tags = tab.tags || [];
  const [type, setType] = useState(null);
  const touched = useRef(new Set());
  if (type === null && tags.length) setType(startingType(tags, tab.itemType));
  tags.forEach(tag => { if (tag.hasTag) touched.current.add(tag.id); });
  const options = typeOptions(tags, tab.itemType);
  const shown = tagsOfType(tags, type || ALL_TYPES, touched.current);
  return <View style={styles.stack}>
    {options.length > 2 ? <SelectField label="Media type" labelHidden value={type || ALL_TYPES} options={options}
      onChange={event => setType(event.target.value)} palette={palette} popover testID="tag-type-filter" /> : null}
    {tags.length ? <RowGroup variant="inset" title={labels.tags} palette={palette}>
      {shown.map(tag => <View key={tag.id}>
        <GroupedSwitchRow variant="inset" label={tagLabel(tag)} detail={typeSummary(tag.mediaTypes) || undefined} value={tag.hasTag} disabled={tag.pending}
          onValueChange={() => onTagToggle?.(tag)} palette={palette} />
        {tag.error ? <Text accessibilityRole="alert" style={[styles.detail, { color: palette.danger }]}>{tag.error}</Text> : null}
      </View>)}
    </RowGroup> : <Empty text={labels.noTags} palette={palette} />}
    <RowGroup variant="inset" palette={palette}>
      <GroupedTextRow label={labels.newTag} value={draft} placeholder={labels.newTag} palette={palette}
        onChangeText={value => { setDraft(value); setError(''); }} />
    </RowGroup>
    <View style={styles.actions}>
      <Button label={labels.addTag} busy={busy} disabled={busy || !draft.trim()} onPress={async () => {
        setBusy(true);
        setError('');
        try {
          await onTagCreate?.(draft.trim());
          setDraft('');
        } catch (failure) {
          setError(failure.message || labels.tagFailed);
        }
        setBusy(false);
      }} />
    </View>
    {error ? <FormError message={error} palette={palette} /> : null}
  </View>;
}

// The draft, locks and retry behavior of the Metadata tab's editor.
export function useMetadataEditor(tab, onMetadataSave, labels) {
  const editorFields = tab.canEditMetadata && onMetadataSave ? (tab.editorFields || []) : [];
  const { values: drafts, locked, change, toggle } = useFieldLocks(editorFields);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const clear = () => { setError(''); setNotice(''); };
  const update = (name, value) => { change(name, value); clear(); };
  const toggleLock = name => { toggle(name); clear(); };
  const lockable = Boolean(tab.lockable);
  const save = async () => {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await onMetadataSave?.({ ...drafts, ...(lockable ? { locked_fields: lockedInput(locked) } : {}) });
      setNotice(labels.metadataSaved || 'Metadata saved.');
    } catch (cause) {
      setError(cause.message || labels.metadataFailed || "Couldn't save metadata.");
    }
    setBusy(false);
  };
  return { editorFields, drafts, update, save, busy, error, notice, lockable, locked, toggleLock };
}

function MetadataBody({ tab, palette, labels, onArtworkSave, onMetadataSave, onCancel }) {
  const [imageUrl, setImageUrl] = useState(tab.imageUrl || '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => { setImageUrl(tab.imageUrl || ''); }, [tab.imageUrl]);
  const editor = useMetadataEditor(tab, onMetadataSave, labels);
  const editing = editor.editorFields.length > 0;
  const editsImage = editor.editorFields.some(field => field.name === 'image_url');
  // A field the editor below already shows is not listed twice (C-ROW: one heading per group).
  const edited = new Set(editor.editorFields.map(field => field.label));
  const shown = (tab.fields || []).filter(field => !edited.has(field.label));
  return <View style={styles.stack}>
    {shown.length ? <RowGroup variant="inset" title={labels.metadata} palette={palette}>
      {shown.map(field => <GroupedRow key={field.label} label={field.label} value={field.value}
        multiline={field.value.length <= 30} wrap={field.value.length > 30} palette={palette} />)}
    </RowGroup> : null}
    {/* The editor's Image URL row replaces this one, so there is one place to save. */}
    {editsImage ? null : <>
      <RowGroup variant="inset" palette={palette}
        note={!tab.canEditArtwork ? labels.artworkUnavailable : undefined}>
        <GroupedTextRow label={labels.artwork} value={imageUrl} editable={Boolean(tab.canEditArtwork)}
          placeholder="https://" palette={palette} onChangeText={value => { setImageUrl(value); setError(''); }} />
      </RowGroup>
      <View style={styles.actions}>
        <Button label={labels.saveArtwork} busy={busy}
          disabled={busy || !tab.canEditArtwork}
          onPress={async () => {
            setBusy(true);
            setError('');
            try {
              await onArtworkSave?.(imageUrl.trim());
            } catch (failure) {
              setError(failure.message || labels.artworkFailed);
            }
            setBusy(false);
          }} />
      </View>
      {error ? <FormError message={error} palette={palette} /> : null}
    </>}
    {editing ? <View style={styles.stack}>
      <RowGroup variant="inset" title={labels.editMetadata || 'Edit metadata'} palette={palette}
        intro={labels.editMetadataHelp || 'Tap a field icon to lock it.'}>
        {editor.editorFields.map(field => {
          const shared = {
            label: field.label, value: editor.drafts[field.name] ?? '', icon: actionIcons[field.icon], palette,
            lock: editor.lockable ? { label: field.label, locked: editor.locked.has(field.name),
              onPress: () => editor.toggleLock(field.name) } : undefined,
            onChangeText: value => editor.update(field.name, value),
          };
          return field.list ? <GroupedListRow key={field.name} {...shared} />
            : <GroupedTextRow key={field.name} {...shared} placeholder={field.placeholder || undefined}
              multiline={field.widget === 'textarea'}
              keyboardType={field.widget === 'number' ? 'decimal-pad' : undefined}
              help={field.help || undefined} />;
        })}
      </RowGroup>
      {editor.error ? <FormError message={editor.error} palette={palette} /> : null}
      {editor.notice ? <GroupNote tone="success" palette={palette}>{editor.notice}</GroupNote> : null}
      {onCancel ? <EditorActions label={labels.save || 'Save'} busy={editor.busy}
        cancelLabel={labels.cancel || 'Cancel'} onCancel={onCancel} onSubmit={editor.save} />
        : <View style={styles.actions}>
          <Button label={labels.saveMetadata || 'Save metadata'} busy={editor.busy} disabled={editor.busy}
            onPress={editor.save} />
        </View>}
    </View> : null}
  </View>;
}

function EntriesBody({ tab, palette, title, emptyText }) {
  const entries = tab.entries || [];
  if (!entries.length) return <Empty text={emptyText} palette={palette} />;
  return <RowGroup variant="inset" title={title} palette={palette}>
    {entries.map(entry => <DetailRow key={entry.id} label={entry.title} value={entry.date}
      detail={entry.detail} palette={palette} />)}
  </RowGroup>;
}

function StatusHistoryBody({ tab, palette, labels }) {
  const changes = tab.changes || [];
  if (!changes.length) return <Empty text={labels.noStatusChanges} palette={palette} />;
  return <RowGroup variant="inset" title={labels.statusHistory} palette={palette}>
    {changes.map(change => <DetailRow key={change.id}
      label={`${change.old ? `${change.old} → ` : ''}${change.next || labels.noStatus}`}
      value={change.date} palette={palette}
      detail={change.reason ? `by ${change.reason}` : labels.sourceNotRecorded} />)}
  </RowGroup>;
}

function DiscoverBody({ tab, palette, labels, onDiscoverToggle, renderSelectPicker }) {
  const initial = tab.hidden ? 'hidden' : 'visible';
  const [value, setValue] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => { setValue(initial); }, [initial]);
  const changed = value !== initial;
  return <View style={styles.stack}>
    <RowGroup variant="inset" title={labels.discoverTitle || labels.discover} palette={palette}>
      <GroupedSelectRow label={labels.discoverStatus || 'Status'} value={value} palette={palette}
        renderPicker={renderSelectPicker} filter popover
        options={[{ value: 'visible', label: labels.discoverVisible || 'Visible' },
          { value: 'hidden', label: labels.discoverHiddenOption || 'Hidden' }]}
        onChange={event => setValue(event.target.value)} />
    </RowGroup>
    {labels.discoverHelp ? <GroupNote palette={palette}>{labels.discoverHelp}</GroupNote> : null}
    <View style={styles.actions}>
      <Button label={labels.save || 'Save'} tone={changed ? 'primary' : 'surface'} busy={busy}
        disabled={busy || !tab.canToggle || !changed} onPress={async () => {
          setBusy(true);
          setError('');
          try {
            await onDiscoverToggle?.(value === 'hidden', tab.itemId);
          } catch (failure) {
            setError(failure.message || labels.discoverFailed);
          }
          setBusy(false);
        }} />
    </View>
    {error ? <FormError message={error} palette={palette} /> : null}
  </View>;
}

// Returns the grouped body for a loaded tab, or null for a kind it does not know.
export function GroupedTabBody({ tab, palette, labels, handlers }) {
  if (tab.kind === 'tags') return <TagsBody tab={tab} palette={palette} labels={labels}
    onTagToggle={handlers.onTagToggle} onTagCreate={handlers.onTagCreate} />;
  if (tab.kind === 'metadata') return <MetadataBody tab={tab} palette={palette} labels={labels}
    onArtworkSave={handlers.onArtworkSave} onMetadataSave={handlers.onMetadataSave} onCancel={handlers.onCancel} />;
  if (tab.kind === 'collection') return <EntriesBody tab={tab} palette={palette} title={labels.collection}
    emptyText={labels.noCollection} />;
  if (tab.kind === 'plays') return <EntriesBody tab={tab} palette={palette} title={tab.label || labels.plays}
    emptyText={labels.noPlays} />;
  if (tab.kind === 'status-history') return <StatusHistoryBody tab={tab} palette={palette} labels={labels} />;
  if (tab.kind === 'discover') return <DiscoverBody tab={tab} palette={palette} labels={labels}
    onDiscoverToggle={handlers.onDiscoverToggle} renderSelectPicker={handlers.renderSelectPicker} />;
  return null;
}

const styles = StyleSheet.create({
  stack: { gap: 16 },
  empty: { fontSize: 15, lineHeight: 21, paddingVertical: 8 },
  detail: { fontSize: 13, lineHeight: 18, paddingHorizontal: 16, paddingBottom: 10, marginTop: -4 },
  actions: { flexDirection: 'row', justifyContent: 'flex-end' },
});
