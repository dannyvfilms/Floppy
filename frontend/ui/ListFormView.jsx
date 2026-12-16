import { uiLabels, uiMessage } from './uiText';
import React, { useEffect, useRef, useState } from 'react';
import { ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { RowGroup, GroupedRow, GroupedTextRow, GroupedSelectRow, GroupedSwitchRow, GroupHeading } from './GroupedRows';
import { Badge } from './Badge';
import { Button } from './Button';
import { Dialog } from './controls/Dialog';
import { Chip } from '../settings/Chip';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { FormError } from './MediaCardFormControls';
import { SelectField } from './SelectField';

const DEFAULT_PALETTE = {
  background: '#18181b',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#3f3f46',
  accent: '#6366f1',
  accentStrong: '#4f46e5',
  accentText: '#ffffff',
  danger: '#ef4444',
  focusStyle: {},
};

const DEFAULT_LABELS = uiLabels({
  createTitle: 'Create New List',
  editTitle: 'Edit List',
  close: 'Close list form',
  name: 'Name',
  nameRequired: 'Enter a list name.',
  description: 'Description',
  visibility: 'Visibility',
  public: 'Public',
  unlisted: 'Unlisted',
  private: 'Private',
  publicHelp: 'Listed on your profile. Anyone with the link can view this list.',
  unlistedHelp: 'Only people with the link can view it. It is not listed on your profile.',
  privateHelp: 'Only the owner and the people they share it with can view this list.',
  publicSlug: 'Custom URL',
  publicSlugHelp: 'Lowercase letters, numbers, dashes and underscores. Leave blank to keep the numeric URL.',
  currentUrl: 'Current URL:',
  saveForUrl: 'Save the list to generate its URL.',
  includeNotes: 'Include Notes',
  includeNotesHelp: "Show the owner's notes on public list pages.",
  allowRecommendations: 'Allow recommendations',
  allowRecommendationsHelp: 'Let anyone recommend items for this public list.',
  smart: 'Smart List',
  smartHelp: 'Automatically updates based on media types and filters',
  usernamePlaceholder: 'Username',
  addByUsername: 'Add',
  tags: 'List Tags',
  tagsHelp: 'Separate tags with commas.',
  tagSuggestions: 'Suggested tags',
  collaborators: 'Collaborators',
  collaboratorsHelp: 'People who can view and edit this list.',
  viewers: 'Shared with (view only)',
  viewersHelp: 'People who can open and browse this list, but cannot change it.',
  addCollaborator: 'Add collaborator',
  addViewer: 'Add viewer',
  everyoneIsMember: 'Everyone available is already a member.',
  owner: 'Owner',
  collaborator: 'Collaborator',
  viewer: 'Viewer',
  remove: 'Remove',
  submitCreate: 'Create List',
  submitEdit: 'Save',
  saving: 'Saving…',
  deleting: 'Deleting…',
  discardTitle: 'Discard changes?',
  discardMessage: 'Your changes have not been saved.',
  discardConfirm: 'Discard Changes',
  keepEditing: 'Keep Editing',
  role: 'Role',
  delete: 'Delete',
  deleteConfirm: 'Delete this list? This cannot be undone.',
  deleteYes: 'Delete list',
  cancel: 'Cancel',
  required: 'Required',
  publicOnly: 'Public lists only',
  activity: 'Activity History',
});

function mergePalette(palette) {
  return { ...DEFAULT_PALETTE, ...(palette || {}) };
}

function mergeLabels(labels) {
  return { ...DEFAULT_LABELS, ...(labels || {}) };
}

function badgePalette(colors) {
  return {
    outline: { color: colors.textSecondary, borderColor: colors.border, borderWidth: 1 },
    indigo: { color: colors.accentText, backgroundColor: colors.accentStrong },
    danger: { color: colors.danger, borderColor: colors.danger, borderWidth: 1 },
    success: { color: '#10b981', borderColor: '#10b981', borderWidth: 1 },
  };
}

function chipPalette(colors) {
  return {
    badgeBorder: colors.border,
    badgeBackground: colors.surfaceStrong,
    badgeText: colors.textSecondary,
    badgeHover: colors.surfaceMuted,
    focusStyle: colors.focusStyle,
  };
}

function normalizeTag(text) {
  return String(text || '').trim().replace(/\s+/g, ' ');
}

function slugPreview(value) {
  return String(value || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/-{2,}/g, '-')
    .replace(/^-+|-+$/g, '');
}

function uniqueTags(values) {
  const seen = new Set();
  const result = [];
  (values || []).forEach(value => {
    const tag = normalizeTag(value);
    if (!tag) return;
    const key = tag.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    result.push(tag);
  });
  return result;
}

function UsernameAdder({ role, colors, labels, onAdd }) {
  const [value, setValue] = useState('');
  const name = value.trim();
  function add() {
    if (!name) return;
    onAdd(name, role);
    setValue('');
  }
  return <View style={styles.usernameRow}>
    <TextInput
      accessibilityLabel={role === 'viewer' ? labels.addViewer : labels.addCollaborator}
      value={value}
      onChangeText={setValue}
      onSubmitEditing={add}
      autoCapitalize="none"
      autoCorrect={false}
      placeholder={labels.usernamePlaceholder}
      placeholderTextColor={colors.textMuted}
      selectionColor={colors.accent}
      style={[styles.usernameInput, {
        color: colors.text,
        borderColor: colors.border,
        backgroundColor: colors.surfaceStrong,
      }]} />
    <Button label={labels.addByUsername} tone="surface" disabled={!name} onPress={add} palette={colors} />
  </View>;
}

function MemberRow({ member, colors, badges, copy, onRemove, onChangeRole, renderSelectPicker }) {
  if (member.role === 'owner') return <GroupedRow label={member.name} value={member.handle || undefined} palette={colors}>
    <View style={styles.rowControls}>
      <Badge label={copy.owner} tone="indigo" palette={badges} />
    </View>
  </GroupedRow>;
  // One membership per identity: the role is edited in place with the
  // canonical select control (platform menu where supplied, shared popover
  // elsewhere), so a member moves between the collaborator and viewer
  // groups without a second store or a changed row identity.
  const roleOptions = [
    { value: 'collaborator', label: copy.collaborator },
    { value: 'viewer', label: copy.viewer },
  ];
  const roleName = `${member.name} ${copy.role}`;
  return <GroupedRow label={member.handle ? `${member.name} · ${member.handle}` : member.name} palette={colors}>
    <View style={styles.rowControls}>
      {renderSelectPicker ? renderSelectPicker({ label: roleName, value: member.role, options: roleOptions, palette: colors, onChange: value => onChangeRole?.(member.id, value) })
        : <SelectField label={copy.role} labelHidden value={member.role} options={roleOptions} palette={colors} popover
          accessibilityLabel={roleName} triggerStyle={styles.roleTrigger}
          triggerTextStyle={[styles.roleTriggerText, { color: colors.textSecondary }]}
          onChange={event => onChangeRole?.(member.id, event.target.value)} />}
      <Button label={copy.remove} tone="ghost-danger" onPress={() => onRemove?.(member.id)} palette={colors} />
    </View>
  </GroupedRow>;
}

export function ListForm({
  mode = 'create',
  renderSheet,
  renderSelectPicker,
  list = {},
  tagSuggestions = [],
  collaboratorSuggestions = [],
  errors = {},
  pending = false,
  pendingAction: suppliedPendingAction,
  canDelete = false,
  labels: suppliedLabels,
  palette,
  onSubmit,
  onDelete,
  onClose,
}) {
  const colors = mergePalette(palette);
  const copy = mergeLabels(suppliedLabels);
  const badges = badgePalette(colors);
  const chips = chipPalette(colors);
  const [name, setName] = useState(list.name || '');
  const [description, setDescription] = useState(list.description || '');
  const [visibility, setVisibility] = useState(
    ['public', 'unlisted', 'private'].includes(list.visibility) ? list.visibility : 'private',
  );
  const [publicSlug, setPublicSlug] = useState(list.publicSlug || '');
  const [includeNotes, setIncludeNotes] = useState(!!list.includeNotes);
  const [allowRecommendations, setAllowRecommendations] = useState(!!list.allowRecommendations);
  const [isSmart, setIsSmart] = useState(!!list.isSmart);
  const [tagText, setTagText] = useState((list.tags || []).join(', '));
  const tags = uniqueTags(tagText.split(','));
  const [members, setMembers] = useState(list.members || []);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [discardOpen, setDiscardOpen] = useState(false);
  const scrollRef = useRef(null);
  // Which mutation is running, if any. `pendingAction` is the canonical
  // prop; the legacy boolean `pending` keeps reading as a save in flight.
  const pendingAction = suppliedPendingAction ?? (pending ? 'save' : null);
  const isPublic = visibility === 'public';
  const isLinkVisible = visibility === 'public' || visibility === 'unlisted';
  const isEdit = mode === 'edit';
  const urlPrefix = list.urlPrefix || '';
  const listReference = slugPreview(publicSlug) || list.id || '';
  const currentUrl = urlPrefix && listReference ? `${urlPrefix}${listReference}` : '';

  // Dirty baseline: the normalized persisted form of the initial draft,
  // compared against the same normalization of the current draft (visibility
  // dependent fields collapsed as submit collapses them, tags deduped, slug
  // in its persisted form, memberships as id:role pairs). Reverting every
  // field to its initial value is clean again; focusing or scrolling is not
  // a change because no field value moves.
  function snapshotOf(values) {
    return JSON.stringify({
      name: values.name.trim(),
      description: values.description,
      visibility: values.visibility,
      publicSlug: slugPreview(values.publicSlug),
      includeNotes: values.visibility === 'private' ? false : values.includeNotes,
      allowRecommendations: values.visibility === 'public' ? values.allowRecommendations : false,
      isSmart: values.isSmart,
      tags: uniqueTags(values.tags),
      members: values.members.map(member => `${String(member.id || member.name).toLowerCase()}:${member.role}`).sort(),
    });
  }
  const baselineRef = useRef(null);
  if (baselineRef.current === null) {
    baselineRef.current = snapshotOf({
      name: list.name || '',
      description: list.description || '',
      visibility: ['public', 'unlisted', 'private'].includes(list.visibility) ? list.visibility : 'private',
      publicSlug: list.publicSlug || '',
      includeNotes: !!list.includeNotes,
      allowRecommendations: !!list.allowRecommendations,
      isSmart: !!list.isSmart,
      tags: list.tags || [],
      members: list.members || [],
    });
  }
  const dirty = snapshotOf({
    name, description, visibility, publicSlug, includeNotes, allowRecommendations, isSmart, tags, members,
  }) !== baselineRef.current;

  // Every dismissal route (toolbar Cancel, close button, rail close, Escape,
  // backdrop, swipe where the host still delivers it) comes through here:
  // pending mutations are never interrupted, a dirty draft asks first, and
  // a clean draft closes immediately.
  function requestClose() {
    if (pendingAction) return;
    if (dirty) {
      setDiscardOpen(true);
      return;
    }
    onClose?.();
  }

  useEffect(() => {
    if (errors.form) scrollRef.current?.scrollTo?.({ y: 0, animated: true });
  }, [errors.form]);

  // A delete that settles without closing the editor failed (success closes
  // the editor in the consumer); drop the confirmation so the error shows.
  const wasDeletingRef = useRef(false);
  useEffect(() => {
    if (pendingAction === 'delete') wasDeletingRef.current = true;
    if (wasDeletingRef.current && !pendingAction) {
      wasDeletingRef.current = false;
      setConfirmDelete(false);
    }
  }, [pendingAction]);

  function submit() {
    if (pendingAction) return;
    onSubmit?.({
      name,
      description,
      visibility,
      publicSlug,
      includeNotes: isLinkVisible ? includeNotes : false,
      allowRecommendations: isPublic ? allowRecommendations : false,
      isSmart,
      tags,
      members,
    });
  }

  function addTag(tag) {
    setTagText(uniqueTags([...tags, tag]).join(', '));
  }

  function removeMember(id) {
    setMembers(current => current.filter(member => member.id !== id));
  }

  function changeRole(id, role) {
    if (role !== 'collaborator' && role !== 'viewer') return;
    setMembers(current => current.map(member => member.id === id ? { ...member, role } : member));
  }

  function addMember(name, role = 'collaborator') {
    const id = name.toLowerCase();
    setMembers(current => current.some(member => member.name.toLowerCase() === id)
      ? current
      : [...current, { id, name, handle: `@${id}`, role }]);
  }

  const availableTags = uniqueTags(tagSuggestions).filter(tag => !tags.includes(tag));
  const availablePeople = (collaboratorSuggestions || []).filter(person => !members.some(member => member.id === person.id));
  const title = isEdit ? copy.editTitle : copy.createTitle;
  const visibilityHelp = visibility === 'public' ? copy.publicHelp
    : visibility === 'unlisted' ? copy.unlistedHelp : copy.privateHelp;
  // Fallback Dialog footer: a quiet Cancel beside the one full-width primary
  // action, pinned by the Dialog's actions slot. The sheet path uses the
  // editor toolbar instead (below), so no second action bar is rendered there.
  const ghostPalette = { ...colors, ghost: {
    background: 'transparent', pressed: colors.surfaceStrong, hovered: colors.surfaceStrong,
    text: colors.textSecondary, border: colors.border,
  } };
  const submitLabel = isEdit ? copy.submitEdit : copy.submitCreate;
  const footer = <View style={[styles.footer, { borderColor: colors.border }]}>
    <View style={styles.footerButton}><Button label={copy.cancel} tone="ghost" size="lg" width="full"
      disabled={Boolean(pendingAction)} onPress={requestClose} palette={ghostPalette} /></View>
    <View style={styles.footerButton}><Button label={submitLabel} pendingLabel={copy.saving}
      size="lg" width="full" busy={pendingAction === 'save'} disabled={Boolean(pendingAction)} onPress={submit} palette={colors} /></View>
  </View>;
  // One confirmation mechanism for both hosts: ConfirmDialog renders through
  // the platform Modal, which registers with the sheet host when inside a
  // sheet and presents as a modal on the fallback path.
  const confirm = <ConfirmDialog visible={confirmDelete} title={copy.delete}
    message={copy.deleteConfirm} confirmLabel={copy.deleteYes} cancelLabel={copy.cancel}
    busy={pendingAction === 'delete'} palette={colors} onCancel={() => setConfirmDelete(false)}
    onConfirm={() => { if (!pendingAction) onDelete?.(list); }} />;
  const discard = <ConfirmDialog systemAlert visible={discardOpen} title={copy.discardTitle}
    message={copy.discardMessage} confirmLabel={copy.discardConfirm} cancelLabel={copy.keepEditing}
    palette={colors} onCancel={() => setDiscardOpen(false)}
    onConfirm={() => { setDiscardOpen(false); onClose?.(); }} />;
  // The native host owns the close control. Keep one form body for both hosts:
  // the sheet scrolls it above the footer, the fallback Dialog scrolls it too.
  const body = <View style={styles.body}>
    <RowGroup variant="inset" palette={colors}>
      <GroupedTextRow label={copy.name} required value={name} onChangeText={setName}
        error={errors.name} palette={colors} />
      <GroupedTextRow label={copy.description} value={description} multiline
        onChangeText={setDescription} palette={colors} />
      <GroupedSelectRow label={copy.visibility} value={visibility} palette={colors}
        renderPicker={renderSelectPicker} options={[
          { value: 'public', label: copy.public },
          { value: 'unlisted', label: copy.unlisted },
          { value: 'private', label: copy.private },
        ]} onChange={event => setVisibility(event.target.value)} />
    </RowGroup>
    <Text style={[styles.help, { color: colors.textMuted }]}>{visibilityHelp}</Text>

    {isLinkVisible ? <RowGroup variant="inset" palette={colors}>
      <View style={styles.groupPad}>
        <GroupedTextRow label={copy.publicSlug} value={publicSlug} onChangeText={setPublicSlug}
          error={errors.publicSlug} palette={colors} />
        <Text style={[styles.help, { color: colors.textMuted }]}>{copy.publicSlugHelp}</Text>
        <Text style={[styles.help, { color: colors.textMuted }]}>
          {currentUrl ? `${copy.currentUrl} ${currentUrl}` : urlPrefix || copy.saveForUrl}
        </Text>
      </View>
    </RowGroup> : null}

    <RowGroup variant="inset" palette={colors}>
      <GroupedSwitchRow variant="inset" label={copy.includeNotes} value={includeNotes} disabled={!isLinkVisible}
        help={[copy.includeNotesHelp, !isLinkVisible && copy.publicOnly].filter(Boolean).join(' ')}
        onValueChange={setIncludeNotes} palette={colors} />
      <GroupedSwitchRow variant="inset" label={copy.allowRecommendations} value={allowRecommendations} disabled={!isPublic}
        help={[copy.allowRecommendationsHelp, !isPublic && copy.publicOnly].filter(Boolean).join(' ')}
        onValueChange={setAllowRecommendations} palette={colors} />
      <GroupedSwitchRow variant="inset" label={copy.smart} value={isSmart} help={copy.smartHelp}
        onValueChange={setIsSmart} palette={colors} />
    </RowGroup>

    <RowGroup variant="inset" palette={colors}>
      <View style={styles.groupPad}>
        <GroupedTextRow label={copy.tags} value={tagText} onChangeText={setTagText} multiline
          error={errors.tags} palette={colors} />
        <Text style={[styles.help, { color: colors.textMuted }]}>{copy.tagsHelp}</Text>
        {tags.length ? <View style={styles.chipRow}>
          {tags.map(tag => <Badge key={tag} label={tag} tone="outline" palette={badges} />)}
        </View> : null}
        {availableTags.length ? <View style={styles.field}>
          <Text style={[styles.groupLabel, { color: colors.textMuted }]}>{copy.tagSuggestions}</Text>
          <View style={styles.chipRow}>
            {availableTags.map(tag => <Chip key={tag} label={`+ ${tag}`} pill palette={chips}
              onPress={() => addTag(tag)} />)}
          </View>
        </View> : null}
      </View>
    </RowGroup>

    <View style={styles.field}>
      <GroupHeading variant="inset" title={copy.collaborators} palette={colors} />
      <Text style={[styles.help, { color: colors.textMuted }]}>{copy.collaboratorsHelp}</Text>
      <RowGroup variant="inset" palette={colors}>
        {members.filter(member => member.role !== 'viewer').map(member =>
          <MemberRow key={member.id} member={member} colors={colors} badges={badges} copy={copy}
            onRemove={removeMember} onChangeRole={changeRole} renderSelectPicker={renderSelectPicker} />)}
        {availablePeople.length ? <View style={styles.groupPad}>
          <Text style={[styles.groupLabel, { color: colors.textMuted }]}>{copy.addCollaborator}</Text>
          <View style={styles.chipRow}>
            {availablePeople.map(person => <Chip key={person.id} label={`+ ${person.name}`} pill
              palette={chips} onPress={() => addMember(person.name)} />)}
          </View>
        </View> : null}
        <UsernameAdder role="collaborator" colors={colors} labels={copy} onAdd={addMember} />
      </RowGroup>
    </View>

    <View style={styles.field}>
      <GroupHeading variant="inset" title={copy.viewers} palette={colors} />
      <Text style={[styles.help, { color: colors.textMuted }]}>{copy.viewersHelp}</Text>
      <RowGroup variant="inset" palette={colors}>
        {members.filter(member => member.role === 'viewer').map(member =>
          <MemberRow key={member.id} member={member} colors={colors} badges={badges} copy={copy}
            onRemove={removeMember} onChangeRole={changeRole} renderSelectPicker={renderSelectPicker} />)}
        {availablePeople.length ? <View style={styles.groupPad}>
          <View style={styles.chipRow}>
            {availablePeople.map(person => <Chip key={`view-${person.id}`} label={`+ ${person.name}`} pill
              palette={chips} onPress={() => addMember(person.name, 'viewer')} />)}
          </View>
        </View> : null}
        <UsernameAdder role="viewer" colors={colors} labels={copy} onAdd={addMember} />
      </RowGroup>
    </View>

    <FormError message={errors.form} palette={colors} />

    {isEdit ? <View style={styles.deleteRow}>
      <Button label={copy.delete} pendingLabel={copy.deleting} tone="ghost-danger"
        busy={pendingAction === 'delete'} disabled={!canDelete || Boolean(pendingAction)}
        accessibilityLabel={canDelete ? copy.delete : uiMessage("%(value_1)s (%(value_2)s only)", copy.delete, copy.owner)}
        onPress={() => setConfirmDelete(true)} palette={colors} />
    </View> : null}
  </View>;
  // Sheet path: the host toolbar carries Cancel (leading) and the one
  // primary action (trailing, or in the Duo rail), reachable at any scroll
  // position and with the keyboard up. Every dismissal route runs through
  // requestClose, and the host disables gesture dismissal while dirty/pending.
  if (renderSheet) return renderSheet({
    open: true, title, editor: true,
    onClose: requestClose, onRequestClose: requestClose,
    cancelLabel: copy.cancel,
    primaryAction: {
      label: submitLabel, pendingLabel: copy.saving,
      busy: pendingAction === 'save', disabled: Boolean(pendingAction), onPress: submit,
    },
    dismissGuarded: dirty || Boolean(pendingAction),
    children: <>
      <ScrollView ref={scrollRef} keyboardShouldPersistTaps="handled" nestedScrollEnabled
        style={styles.sheetScroll}>{body}</ScrollView>
      {confirm}
      {discard}
    </>,
  });
  return <Dialog open title={title} closeLabel={copy.close} onClose={requestClose} palette={colors} actions={footer}>
    {body}
    {confirm}
    {discard}
  </Dialog>;
}

const styles = StyleSheet.create({
  usernameRow: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 8 },
  usernameInput: { flex: 1, minWidth: 0, minHeight: 40, borderWidth: 1, borderRadius: 8, paddingHorizontal: 10, fontSize: 14 },
  sheetScroll: { flex: 1 },
  body: { paddingHorizontal: 20, paddingBottom: 20, gap: 14 },
  groupPad: { paddingVertical: 10, gap: 8 },
  field: { gap: 6 },
  groupLabel: { fontSize: 12, fontWeight: '700', textTransform: 'uppercase', letterSpacing: 0.5 },
  help: { fontSize: 12, lineHeight: 17 },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  rowControls: { flexDirection: 'row', alignItems: 'center', gap: 8, flexShrink: 1 },
  deleteRow: { alignItems: 'flex-start' },
  roleTrigger: { borderWidth: 0, backgroundColor: 'transparent', paddingHorizontal: 0, paddingVertical: 0 },
  roleTriggerText: { fontSize: 16 },
  footer: { flexDirection: 'row', gap: 8, paddingHorizontal: 20, paddingTop: 12, paddingBottom: 16, borderTopWidth: 1 },
  footerButton: { flex: 1 },
});
