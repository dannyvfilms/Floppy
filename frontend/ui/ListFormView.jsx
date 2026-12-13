import React, { useState } from 'react';
import { ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { RowGroup, GroupedRow, GroupedTextRow, GroupedSelectRow, GroupedSwitchRow, GroupHeading } from './GroupedRows';
import { Badge } from './Badge';
import { Button } from './Button';
import { Dialog } from './controls/Dialog';
import { Chip } from '../settings/Chip';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { FormError } from './MediaCardFormControls';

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

const DEFAULT_LABELS = {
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
  delete: 'Delete',
  deleteConfirm: 'Delete this list? This cannot be undone.',
  deleteYes: 'Delete list',
  cancel: 'Cancel',
  required: 'Required',
  publicOnly: 'Public lists only',
  activity: 'Activity History',
};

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

function MemberRow({ member, colors, badges, copy, onRemove }) {
  const roleLabel = member.role === 'owner' ? copy.owner
    : member.role === 'viewer' ? copy.viewer : copy.collaborator;
  return <GroupedRow label={member.name} value={member.handle || undefined} palette={colors}>
    <View style={styles.rowControls}>
      <Badge label={roleLabel} tone={member.role === 'owner' ? 'indigo' : 'outline'} palette={badges} />
      {member.role !== 'owner' ? <Button label={copy.remove} tone="ghost-danger"
        onPress={() => onRemove(member.id)} palette={colors} /> : null}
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
  const isPublic = visibility === 'public';
  const isLinkVisible = visibility === 'public' || visibility === 'unlisted';
  const isEdit = mode === 'edit';
  const urlPrefix = list.urlPrefix || '';
  const listReference = slugPreview(publicSlug) || list.id || '';
  const currentUrl = urlPrefix && listReference ? `${urlPrefix}${listReference}` : '';

  function submit() {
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
  // Same footer as the Collection and Tracking editors: a quiet Cancel beside
  // the one full-width primary action, outside the scroll so it stays with
  // the keyboard. Delete is a quiet danger action of its own, never a second primary.
  const ghostPalette = { ...colors, ghost: {
    background: 'transparent', pressed: colors.surfaceStrong, hovered: colors.surfaceStrong,
    text: colors.textSecondary, border: colors.border,
  } };
  const footer = <View style={[styles.footer, { borderColor: colors.border }]}>
    <View style={styles.footerButton}><Button label={copy.cancel} tone="ghost" size="lg" width="full"
      onPress={onClose} palette={ghostPalette} /></View>
    <View style={styles.footerButton}><Button label={isEdit ? copy.submitEdit : copy.submitCreate}
      size="lg" width="full" busy={pending} disabled={pending} onPress={submit} palette={colors} /></View>
  </View>;
  const confirm = <ConfirmDialog visible={confirmDelete} title={copy.delete}
    message={copy.deleteConfirm} confirmLabel={copy.deleteYes} cancelLabel={copy.cancel}
    busy={pending} palette={colors} onCancel={() => setConfirmDelete(false)}
    onConfirm={() => onDelete?.(list)} />;
  // A modal cannot stack over the presentation sheet (the sheet's portal
  // paints over a React Native Modal on web, and the native sheet owns its
  // canvas), so the sheet path confirms inline, under the Delete action it
  // came from. The fallback Dialog path uses the shared ConfirmDialog.
  const inlineConfirm = confirmDelete ? <View style={[styles.confirm, { borderColor: colors.danger }]}>
    <Text accessibilityLiveRegion="polite" style={[styles.confirmText, { color: colors.text }]}>
      {copy.deleteConfirm}
    </Text>
    <View style={styles.confirmActions}>
      <View style={styles.footerButton}><Button label={copy.cancel} tone="surface" size="lg" width="full" disabled={pending}
        onPress={() => setConfirmDelete(false)} palette={colors} /></View>
      <View style={styles.footerButton}><Button label={copy.deleteYes} tone="danger-solid" size="lg" width="full" busy={pending} disabled={pending}
        onPress={() => onDelete?.(list)} palette={colors} /></View>
    </View>
  </View> : null;
  // The native host owns the close control. Keep one form body for both hosts:
  // the sheet scrolls it above the footer, the fallback Dialog scrolls it too.
  const body = <View style={styles.body}>
    <RowGroup palette={colors}>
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

    {isLinkVisible ? <RowGroup palette={colors}>
      <View style={styles.groupPad}>
        <GroupedTextRow label={copy.publicSlug} value={publicSlug} onChangeText={setPublicSlug}
          error={errors.publicSlug} palette={colors} />
        <Text style={[styles.help, { color: colors.textMuted }]}>{copy.publicSlugHelp}</Text>
        <Text style={[styles.help, { color: colors.textMuted }]}>
          {currentUrl ? `${copy.currentUrl} ${currentUrl}` : urlPrefix || copy.saveForUrl}
        </Text>
      </View>
    </RowGroup> : null}

    <RowGroup palette={colors}>
      <GroupedSwitchRow label={copy.includeNotes} value={includeNotes} disabled={!isLinkVisible}
        help={[copy.includeNotesHelp, !isLinkVisible && copy.publicOnly].filter(Boolean).join(' ')}
        onValueChange={setIncludeNotes} palette={colors} />
      <GroupedSwitchRow label={copy.allowRecommendations} value={allowRecommendations} disabled={!isPublic}
        help={[copy.allowRecommendationsHelp, !isPublic && copy.publicOnly].filter(Boolean).join(' ')}
        onValueChange={setAllowRecommendations} palette={colors} />
      <GroupedSwitchRow label={copy.smart} value={isSmart} help={copy.smartHelp}
        onValueChange={setIsSmart} palette={colors} />
    </RowGroup>

    <RowGroup palette={colors}>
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
      <GroupHeading title={copy.collaborators} palette={colors} />
      <Text style={[styles.help, { color: colors.textMuted }]}>{copy.collaboratorsHelp}</Text>
      <RowGroup palette={colors}>
        {members.filter(member => member.role !== 'viewer').map(member =>
          <MemberRow key={member.id} member={member} colors={colors} badges={badges} copy={copy}
            onRemove={removeMember} />)}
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
      <GroupHeading title={copy.viewers} palette={colors} />
      <Text style={[styles.help, { color: colors.textMuted }]}>{copy.viewersHelp}</Text>
      <RowGroup palette={colors}>
        {members.filter(member => member.role === 'viewer').map(member =>
          <MemberRow key={member.id} member={member} colors={colors} badges={badges} copy={copy}
            onRemove={removeMember} />)}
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
      <Button label={copy.delete} tone="ghost-danger" disabled={!canDelete || pending}
        accessibilityLabel={canDelete ? copy.delete : `${copy.delete} (${copy.owner} only)`}
        onPress={() => setConfirmDelete(true)} palette={colors} />
    </View> : null}
  </View>;
  // The sheet measures its content, so the footer rides at the end of the
  // scroll there (the TrackForm sheet pattern); the Dialog host has a bounded
  // height and pins the same footer through its actions slot.
  if (renderSheet) return renderSheet({ open: true, title, onClose, editor: true, children: <>
    <ScrollView keyboardShouldPersistTaps="handled" nestedScrollEnabled
      style={styles.sheetScroll}>{body}{inlineConfirm}{footer}</ScrollView>
  </> });
  return <Dialog open title={title} closeLabel={copy.close} onClose={onClose} palette={colors} actions={footer}>
    {body}
    {confirm}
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
  confirm: { borderWidth: 1, borderRadius: 8, padding: 12, gap: 10, marginHorizontal: 20 },
  confirmText: { fontSize: 13, lineHeight: 18, fontWeight: '600' },
  confirmActions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  footer: { flexDirection: 'row', gap: 8, paddingHorizontal: 20, paddingTop: 12, paddingBottom: 16, borderTopWidth: 1 },
  footerButton: { flex: 1 },
});
