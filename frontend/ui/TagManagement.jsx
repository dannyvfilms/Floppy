import React, { useMemo, useRef, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { BulkActionDialog, BulkOptionRow } from './BulkActions';
import { DropdownHeading, DropdownItem, DropdownMenu } from './DropdownMenu';
import { GroupedRow, RowGroup } from './GroupedRows';
import { groupedVariant } from './groupedVariant';
import { Icon } from './Icon';
import { IconButton } from './IconButton';
import { Title } from './Title';
import { RatingSheet } from './RatingSheet';
import { Spinner } from './Spinner';
import { actionIcons } from './actionIcons';
import { TextField } from './TextField';
import { SelectField } from './SelectField';
import { ArtworkImage } from './ArtworkImage';
import { ALL_TYPES, mediaTypeLabel, startingType, tagLabel, tagsOfType, typeOptions, typeSummary } from './tagTypes';
import { Chip } from '../settings/Chip';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { matchesText } from './foldText.mjs';
import { themePalette } from './themePalette';

const FALLBACK_PALETTE = themePalette([
  'background', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted',
  'accent', 'accentStrong', 'success', 'warning', 'danger', 'overlay',
], {
  radius: 10,
  focusStyle: {},
});

const SORTS = [
  { value: 'name', label: 'Name' },
  { value: 'count', label: 'Most used' },
];

function mergePalette(palette) {
  return { ...FALLBACK_PALETTE, ...(palette || {}) };
}

function chipPalette(colors, active) {
  return {
    badgeBorder: active ? colors.accentStrong : colors.border,
    badgeBackground: active ? colors.accentStrong : 'transparent',
    badgeText: active ? '#ffffff' : colors.textSecondary,
    badgeHover: active ? colors.accent : colors.surfaceMuted,
    interactiveStyle: {},
    focusStyle: {},
  };
}

const PREVIEW_TONES = {
  violet: { border: 'rgba(167, 139, 250, 0.18)', background: 'rgba(139, 92, 246, 0.07)' },
  slate: { border: 'rgba(148, 163, 184, 0.18)', background: 'rgba(100, 116, 139, 0.07)' },
  sky: { border: 'rgba(56, 189, 248, 0.18)', background: 'rgba(14, 165, 233, 0.07)' },
};

function previewChipPalette(colors, tone) {
  const appearance = PREVIEW_TONES[tone] || PREVIEW_TONES.slate;
  return {
    badgeBorder: appearance.border,
    badgeBackground: appearance.background,
    badgeText: colors.text,
    badgeHover: colors.surfaceMuted,
    interactiveStyle: {},
    focusStyle: {},
  };
}

function deleteMessage(tag) {
  return `Delete the "${tagLabel(tag)}" tag from your library? This removes it from every item and person.`;
}

export function TagDeleteDialog({ tag, palette, busy = false, onCancel, onConfirm }) {
  const colors = mergePalette(palette);
  return <ConfirmDialog
    visible={!!tag}
    title="Delete tag"
    message={tag ? deleteMessage(tag) : ''}
    warning={tag ? 'This removes the tag from every item and person that uses it.' : ''}
    confirmLabel="Delete tag"
    cancelLabel="Keep tag"
    busy={busy}
    palette={colors}
    onCancel={onCancel}
    onConfirm={onConfirm} />;
}

// Where the person pressed, so the menu opens beside the button instead of at the screen edge.
function pressAnchor(event) {
  const native = event?.nativeEvent;
  return native && Number.isFinite(native.pageX) ? { x: native.pageX, y: native.pageY, width: 0, height: 0 } : null;
}

// The media types a tag can open: the one being filtered for, else all of them.
function destinations(tag, type) {
  const links = tag.types || [];
  return type === ALL_TYPES ? links : links.filter(link => link.key === type);
}

function TagRow({ tag, type, palette, showThumb, onDelete, onOpenType, onEditName, onEditArtwork }) {
  const colors = mergePalette(palette);
  const [menu, setMenu] = useState(null);
  const name = tagLabel(tag);
  const total = tag.count === 1 ? '1 item' : `${tag.count} items`;
  const used = typeSummary(tag.mediaTypes);
  const links = onOpenType ? destinations(tag, type) : [];
  const pick = action => () => { setMenu(null); action(); };
  // One place to go opens it at once; several ask which.
  const press = event => (links.length === 1 ? onOpenType(tag, links[0]) : setMenu(pressAnchor(event) || {}));
  return <View style={styles.indexRow}>
    <Pressable accessibilityRole="button" accessibilityLabel={`${name}, ${total}`} onPress={press}
      style={({ pressed }) => [styles.indexHead, { opacity: pressed ? 0.6 : 1 }]}>
      {!showThumb ? null : tag.image ? <ArtworkImage src={tag.image} style={styles.thumb} />
        : <View style={[styles.thumb, styles.thumbEmpty, { borderColor: colors.border }]}>
          <Icon spec={actionIcons.tag} color={colors.textMuted} size={18} />
        </View>}
      <View style={styles.tagBody}>
        <Text numberOfLines={1} style={[styles.tagName, { color: colors.text }]}>{name}</Text>
        <Text numberOfLines={1} style={[styles.count, { color: colors.textMuted }]}>
          {used ? `${total} · ${used}` : total}
        </Text>
      </View>
    </Pressable>
    <Pressable accessibilityRole="button" accessibilityLabel={`More actions for ${name}`} hitSlop={4}
      onPress={event => setMenu(pressAnchor(event) || {})} style={({ pressed }) => [styles.choiceMore, { opacity: pressed ? 0.6 : 1 }]}>
      <Icon spec={actionIcons.ellipsis} color={colors.textMuted} size={20} />
    </Pressable>
    <DropdownMenu open={!!menu} anchor={menu?.x == null ? undefined : menu} align="end" onClose={() => setMenu(null)} palette={colors} closeLabel="Close menu">
      <DropdownHeading palette={colors}>{name}</DropdownHeading>
      {links.map(link => <DropdownItem key={link.key} label={`Open ${mediaTypeLabel(link.key)}`} detail={String(link.count)} palette={colors}
        onPress={pick(() => onOpenType(tag, link))} />)}
      {onEditName ? <DropdownItem label="Edit display name" palette={colors} onPress={pick(() => onEditName(tag))} /> : null}
      {onEditArtwork ? <DropdownItem label="Change artwork" palette={colors} onPress={pick(() => onEditArtwork(tag))} /> : null}
      <DropdownItem label="Delete tag" danger palette={colors} onPress={pick(() => onDelete?.(tag))} />
    </DropdownMenu>
  </View>;
}

export function TagIndex({
  tags = [],
  sort = 'name',
  query = '',
  palette,
  variant: requested,
  showControls = true,
  emptyText = 'No tags yet. Add tags to items from their detail page to see them here.',
  searchPlaceholder = 'Search tags...',
  onQueryChange,
  onSortChange,
  onDelete,
  onOpenType,
  onEditName,
  onEditArtwork,
}) {
  const variant = groupedVariant(requested);
  const colors = mergePalette(palette);
  const [type, setType] = useState(ALL_TYPES);
  const options = useMemo(() => typeOptions(tags), [tags]);
  const active = options.some(option => option.value === type) ? type : ALL_TYPES;
  const visible = tagsOfType(tags, active);
  return <View style={styles.stack}>
    {showControls ? <>
      <TextField
        label="Search tags"
        labelHidden
        value={query}
        placeholder={searchPlaceholder}
        accessibilityLabel="Search tags"
        onChangeText={onQueryChange}
        palette={colors} />
      <View style={styles.chipRow}>
        {SORTS.map(option => <Chip
          key={option.value}
          label={option.label}
          palette={chipPalette(colors, sort === option.value)}
          pressed={sort === option.value}
          accessibilityLabel={`Sort tags by ${option.label}`}
          onPress={() => onSortChange?.(option.value)} />)}
      </View>
    </> : null}
    {options.length > 2 ? <SelectField label="Media type" labelHidden value={active} options={options}
      onChange={event => setType(event.target.value)} palette={colors} popover testID="tag-type-filter" /> : null}
    {visible.length
      ? <RowGroup palette={colors} variant={variant}>
        {visible.map(tag => <TagRow key={tag.id} tag={tag} type={active} palette={colors} showThumb={tags.some(row => row.image)}
          onDelete={onDelete} onOpenType={onOpenType} onEditName={onEditName} onEditArtwork={onEditArtwork} />)}
      </RowGroup>
      : <Text style={[styles.empty, { color: colors.textSecondary }]}>{emptyText}</Text>}
  </View>;
}

// The name shown in place of the raw tag, on the same sheet path as the cover editor.
export function TagNameDialog({ tag, palette, renderSheet, onSave, onClose }) {
  const colors = mergePalette(palette);
  const [value, setValue] = useState(tag.displayName || '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function save() {
    setBusy(true);
    setError('');
    try {
      await onSave(value.trim());
      onClose();
    } catch (cause) {
      setError(cause?.detail || cause?.message || 'The name could not be saved.');
      setBusy(false);
    }
  }
  return <RatingSheet renderSheet={renderSheet} open title="Display name" subtitle={tag.name} palette={colors}
    onClose={onClose} onRequestClose={() => { if (!busy) onClose(); }} primaryLabel="Save" primaryPendingLabel="Saving"
    primaryBusy={busy} primaryDisabled={value.trim() === (tag.displayName || '')} onPrimary={save}>
    <TextField label="Display name" value={value} maxLength={80} placeholder={tag.name} error={error}
      onChangeText={setValue} onSubmitEditing={save} palette={colors} />
  </RatingSheet>;
}

export function TagMediaFilter({
  options = [],
  active = 'all',
  allLabel = 'All',
  prompt = 'Browse by media type:',
  summary = true,
  palette,
  onSelect,
}) {
  const colors = mergePalette(palette);
  const all = useMemo(() => ({ key: 'all', label: allLabel }), [allLabel]);
  const choices = [all, ...options];
  const selected = choices.find(option => option.key === active) || all;
  return <View style={[styles.filterCard, { backgroundColor: colors.surfaceStrong, borderColor: colors.border }]}>
    <Text style={[styles.filterPrompt, { color: colors.textSecondary }]}>{prompt}</Text>
    <View style={styles.chipRow}>
      {choices.map(option => <Chip
        key={option.key}
        label={option.count === undefined ? option.label : `${option.label} ${option.count}`}
        palette={chipPalette(colors, option.key === active)}
        pressed={option.key === active}
        accessibilityLabel={option.label}
        onPress={() => onSelect?.(option.key)} />)}
    </View>
    {summary ? <Text style={[styles.filterSummary, { color: colors.textMuted }]}>
      {`Showing ${selected.label}.`}
    </Text> : null}
  </View>;
}

export function TagPreview({
  sections = [],
  palette,
  onOpen,
  onOpenEntry,
}) {
  const colors = mergePalette(palette);
  return <View style={styles.stack}>
    {sections.map((section, index) => <View key={`${section.title}-${index}`}
      style={index ? [styles.previewSection, { borderColor: colors.border }] : null}>
      <Text style={[styles.previewTitle, { color: colors.textMuted }]}>
        {section.title_label || section.title}
      </Text>
      {section.entries && section.entries.length ? <View style={styles.chipRow}>
        {section.entries.map((entry, entryIndex) => <Chip
          key={`${entry.label}-${entryIndex}`}
          label={entry.label}
          pill
          palette={previewChipPalette(colors, section.tone)}
          accessibilityRole={entry.url || entry.tagId ? 'link' : undefined}
          onPress={(entry.url || entry.tagId) && onOpenEntry ? () => onOpenEntry(entry) : undefined} />)}
      </View> : section.empty_label ? <Pressable
        accessibilityRole="button"
        accessibilityLabel={section.empty_label}
        onPress={() => onOpen?.(section)}
        style={({ pressed }) => [styles.previewEmpty, {
          borderColor: colors.textMuted,
          backgroundColor: pressed ? colors.surfaceMuted : colors.surface,
        }]}>
        <Text style={[styles.previewEmptyText, { color: colors.textSecondary }]}>
          {section.empty_label}
        </Text>
      </Pressable> : null}
    </View>)}
  </View>;
}

// Tags are a multiple-choice list: a checkmark is membership, tapping a row adds or removes it at once
// (every change already persists, so there is no Save). Deleting a tag from the library is a different,
// rarer act: it sits behind each row's menu and asks for confirmation. One field both searches the list
// and names a new tag, so there is a single Create action.
export function TagAssignmentDialog({
  open = false,
  embedded = false,
  plain = false,
  showClose = true,
  item,
  // What the tags are on, for screen readers: 'item' for media, 'person' on a profile.
  target = 'item',
  tags = [],
  palette,
  variant: requested,
  busy = false,
  error = '',
  onToggle,
  onCreate,
  onDelete,
  onClose,
}) {
  const variant = groupedVariant(requested);
  const colors = mergePalette(palette);
  const { height } = useWindowDimensions();
  const [query, setQuery] = useState('');
  const [menuTag, setMenuTag] = useState(null);
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [pendingId, setPendingId] = useState(null);
  const itemType = target === 'person' ? 'people' : item?.mediaType;
  // Chosen once the tags arrive, so ticking one does not move the list under the finger.
  const [type, setType] = useState(null);
  const touched = useRef(new Set());
  if (type === null && tags.length) setType(startingType(tags, itemType));
  const activeType = type || ALL_TYPES;
  const options = useMemo(() => typeOptions(tags, itemType), [tags, itemType]);
  tags.forEach(tag => { if (tag.hasTag) touched.current.add(tag.id); });
  const name = query.trim();
  const needle = name.toLowerCase();
  // Searching reads every tag, so a name that exists is found rather than offered again.
  const filtered = name
    ? tags.filter(tag => matchesText(tag.name, name) || matchesText(tag.displayName || '', name))
    : tagsOfType(tags, activeType, touched.current);
  const exists = tags.some(tag => tag.name.toLowerCase() === needle);
  const canCreate = name.length > 0 && !exists && !busy;

  function close() {
    setQuery('');
    setMenuTag(null);
    setDeleteTarget(null);
    setType(null);
    touched.current = new Set();
    onClose?.();
  }

  function toggle(tag) {
    setPendingId(tag.id);
    Promise.resolve(onToggle?.(tag)).finally(() => setPendingId(null));
  }

  // The name stays in the field when the write fails, so it can be retried or corrected.
  async function createTag() {
    if (!canCreate) return;
    setPendingId('new');
    try {
      const created = await onCreate?.(name);
      if (created !== false) setQuery('');
    } finally {
      setPendingId(null);
    }
  }

  function confirmDelete() {
    if (!deleteTarget) return;
    onDelete?.(deleteTarget);
    setDeleteTarget(null);
  }

  const groupColors = { ...colors, textMuted: colors.textMuted };
  const rows = filtered.map(tag => {
    const locked = busy || tag.owned === false;
    const pending = pendingId === tag.id && busy;
    return <View key={tag.id} style={styles.choiceRow}>
      <View style={styles.choiceMain}>
        <DropdownItem accessibilityRole="checkbox" label={tagLabel(tag)} checked={!!tag.hasTag} numberOfLines={1}
          description={typeSummary(tag.mediaTypes) || undefined}
          disabled={locked} palette={colors} onPress={() => toggle(tag)}
          icon={pending ? <Spinner size={16} color={colors.textMuted} /> : null} />
      </View>
      {onDelete ? <Pressable accessibilityRole="button" accessibilityLabel={`More actions for ${tagLabel(tag)}`} hitSlop={4}
        disabled={busy || tag.owned === false} onPress={event => setMenuTag({ tag, anchor: pressAnchor(event) })}
        style={({ pressed }) => [styles.choiceMore, { opacity: pressed || busy ? 0.6 : 1 }]}>
        <Icon spec={actionIcons.ellipsis} color={colors.textMuted} size={20} />
      </Pressable> : null}
    </View>;
  });

  const panel = <View style={[styles.assign, variant !== 'web' && (embedded || plain) && styles.assignNative]}>
    <TextField label="Search or create a tag" labelHidden value={query} maxLength={50}
      placeholder="Search or create a tag" accessibilityLabel="Search or create a tag"
      onChangeText={setQuery} onSubmitEditing={createTag} error={error} palette={colors} />
    {options.length > 2 && !name ? <SelectField label="Media type" labelHidden value={activeType} options={options}
      onChange={event => setType(event.target.value)} palette={colors} popover testID="tag-type-filter" /> : null}
    {canCreate || pendingId === 'new' ? <RowGroup palette={groupColors} variant={variant}>
      <GroupedRow icon={actionIcons.plus} tone="accent" label={`Create tag "${name}"`}
        disabled={busy} onPress={createTag} palette={groupColors}>
        {pendingId === 'new' && busy ? <Spinner size={16} color={colors.textMuted} /> : null}
      </GroupedRow>
    </RowGroup> : null}
    {rows.length ? <RowGroup palette={groupColors} variant={variant}>{rows}</RowGroup>
      : <Text style={[styles.empty, { color: colors.textSecondary }]}>
        {tags.length ? (name ? 'No tags match. Create one above.' : 'No tags of this type yet.') : 'No tags yet. Type a name to create your first.'}
      </Text>}
  </View>;

  const menu = <DropdownMenu open={!!menuTag} anchor={menuTag?.anchor || undefined} align="end" onClose={() => setMenuTag(null)} palette={colors} closeLabel="Close menu">
    <DropdownHeading palette={colors}>{tagLabel(menuTag?.tag)}</DropdownHeading>
    <DropdownItem label="Delete tag from library" danger palette={colors}
      onPress={() => { setDeleteTarget(menuTag.tag); setMenuTag(null); }} />
  </DropdownMenu>;

  const tail = <>
    {menu}
    <TagDeleteDialog tag={deleteTarget} palette={colors} busy={busy}
      onCancel={() => setDeleteTarget(null)} onConfirm={confirmDelete} />
  </>;

  // `embedded` without `plain` sits on a host's dimmed overlay that has no surface of its
  // own (the web title page), so the dialog card is drawn here.
  if (embedded && !plain && showClose) return <>
    <View style={[styles.card, { backgroundColor: colors.surface, borderColor: colors.border }]}>
      <View style={styles.cardBar}>
        <Title size="bar" color={colors.text}>Tags</Title>
        <IconButton icon={actionIcons.x} label="Close" palette={colors} onPress={close} />
      </View>
      <ScrollView style={{ maxHeight: Math.round(height * 0.6) }} contentContainerStyle={styles.cardBody}
        keyboardShouldPersistTaps="handled">{panel}</ScrollView>
    </View>
    {tail}
  </>;
  if (embedded || plain) return <>{panel}{tail}</>;
  return <>
    <RatingSheet open={open} title="Tags" subtitle={item?.title ? `${item.title}${item.subtitle ? ` · ${item.subtitle}` : ''}` : undefined}
      palette={colors} closeLabel="Done" onClose={close}>{panel}</RatingSheet>
    {tail}
  </>;
}

// One tag among many, filtered to the media type of what is selected.
export function TagChoiceList({ tags = [], itemType, isSelected, onSelect, palette }) {
  const colors = mergePalette(palette);
  const [type, setType] = useState(null);
  if (type === null && tags.length) setType(startingType(tags, itemType));
  const options = typeOptions(tags, itemType);
  return <>
    {options.length > 2 ? <SelectField label="Media type" labelHidden value={type || ALL_TYPES} options={options}
      onChange={event => setType(event.target.value)} palette={colors} popover testID="tag-type-filter" /> : null}
    {tagsOfType(tags, type || ALL_TYPES).map(entry => <BulkOptionRow key={entry.id} label={tagLabel(entry)}
      detail={Number.isFinite(entry.count)
        ? `${entry.count} ${entry.count === 1 ? 'item' : 'items'}`
        : undefined}
      selected={isSelected(entry)} palette={colors} onPress={() => onSelect(entry)} />)}
  </>;
}

export function TagBulkDialog({
  open = false,
  selectedItems = [],
  itemCount = 0,
  tags = [],
  selectedTag = '',
  action = 'add',
  busy = false,
  error = '',
  palette,
  onSelectTag,
  onActionChange,
  onApply,
  onClose,
  itemType,
}) {
  const colors = mergePalette(palette);
  const tag = tags.find(entry => entry.name === selectedTag);
  const count = selectedItems.length || itemCount;
  return <BulkActionDialog
    open={open}
    title="Apply Tag"
    description={`Choose one tag for ${count} selected ${count === 1 ? 'item' : 'items'}.`}
    confirmLabel={action === 'add' ? 'Add tag' : 'Remove tag'}
    cancelLabel="Cancel"
    busy={busy}
    confirmDisabled={!selectedTag || count === 0}
    palette={colors}
    onConfirm={onApply}
    onClose={onClose}>
    {selectedItems.length ? <View style={styles.bulkBlock}>
      <Text style={[styles.bulkHeading, { color: colors.textMuted }]}>Selected items</Text>
      {selectedItems.map(item => <Text key={item.id} numberOfLines={1}
        style={[styles.bulkItem, { color: colors.textSecondary }]}>
        {item.title}{item.detail ? ` · ${item.detail}` : ''}
      </Text>)}
    </View> : null}
    <View style={styles.bulkBlock}>
      <Text style={[styles.bulkHeading, { color: colors.textMuted }]}>Action</Text>
      {[{ value: 'add', label: 'Add tag' }, { value: 'remove', label: 'Remove tag' }].map(option =>
        <BulkOptionRow key={option.value} label={option.label} selected={action === option.value}
          palette={colors} onPress={() => onActionChange?.(option.value)} />)}
    </View>
    <View style={styles.bulkBlock}>
      <Text style={[styles.bulkHeading, { color: colors.textMuted }]}>Tag</Text>
      {tags.length ? <TagChoiceList tags={tags} itemType={itemType} palette={colors}
        isSelected={entry => selectedTag === entry.name} onSelect={entry => onSelectTag?.(entry.name)} />
        : <Text style={[styles.muted, { color: colors.textMuted }]}>
          No tags yet. Create a tag from an item first.
        </Text>}
      {tag ? <Text style={[styles.bulkNote, { color: colors.textMuted }]}>
        {`${action === 'add' ? 'Add' : 'Remove'} "${tagLabel(tag)}" ${action === 'add' ? 'to' : 'from'} ${count} selected ${count === 1 ? 'item' : 'items'}.`}
      </Text> : null}
      {error ? <Text accessibilityRole="alert" style={[styles.error, { color: colors.danger }]}>{error}</Text> : null}
    </View>
  </BulkActionDialog>;
}

const styles = StyleSheet.create({
  stack: { gap: 12 },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  indexRow: { flexDirection: 'row', alignItems: 'center', paddingHorizontal: 16, paddingVertical: 10, gap: 8 },
  indexHead: { flex: 1, minWidth: 0, flexDirection: 'row', alignItems: 'center', gap: 12 },
  thumb: { width: 40, height: 40, borderRadius: 6 },
  thumbEmpty: { borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
  tagBody: { flex: 1, minWidth: 0, gap: 2 },
  tagName: { flexShrink: 1, fontSize: 16, fontWeight: '500', lineHeight: 24 },
  count: { fontSize: 12 },
  muted: { fontSize: 12 },
  empty: { fontSize: 13, lineHeight: 19 },
  filterCard: { borderWidth: 1, borderRadius: 10, padding: 12, gap: 10 },
  filterPrompt: { fontSize: 13 },
  filterSummary: { fontSize: 12 },
  previewSection: { borderTopWidth: 1, paddingTop: 12 },
  previewTitle: { fontSize: 11, fontWeight: '600', letterSpacing: 1.1, textTransform: 'uppercase' },
  previewEmpty: { alignItems: 'center', borderWidth: 1, borderStyle: 'dashed', borderRadius: 12, paddingHorizontal: 12, paddingVertical: 8 },
  previewEmptyText: { fontSize: 14, fontWeight: '500' },
  assign: { gap: 12 },
  card: { borderWidth: StyleSheet.hairlineWidth, borderRadius: 14, overflow: 'hidden' },
  cardBar: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12,
    paddingHorizontal: 16, paddingVertical: 10 },
  cardBody: { paddingHorizontal: 16, paddingBottom: 16 },
  // Native sheets hand over an unpadded body; the web hosts pad their own.
  assignNative: { paddingHorizontal: 16 },
  choiceRow: { flexDirection: 'row', alignItems: 'center', minHeight: 50 },
  choiceMain: { flex: 1, minWidth: 0, minHeight: 50, justifyContent: 'center' },
  choiceMore: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
  bulkBlock: { gap: 6 },
  bulkHeading: { fontSize: 12, fontWeight: '700', letterSpacing: 0.6 },
  bulkItem: { fontSize: 13 },
  bulkNote: { fontSize: 12, lineHeight: 17 },
  error: { fontSize: 12, lineHeight: 17 },
});
