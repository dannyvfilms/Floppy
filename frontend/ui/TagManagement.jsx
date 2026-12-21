import { uiMessage, uiText } from './uiText';
import React, { useMemo, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { BulkActionDialog, BulkOptionRow } from './BulkActions';
import { DropdownHeading, DropdownItem, DropdownMenu } from './DropdownMenu';
import { GroupedRow, RowGroup } from './GroupedRows';
import { groupedVariant } from './groupedVariant';
import { Icon } from './Icon';
import { RatingSheet } from './RatingSheet';
import { Spinner } from './Spinner';
import { actionIcons } from './actionIcons';
import { TextField } from './TextField';
import { Chip } from '../settings/Chip';
import { ConfirmDialog } from '../settings/ConfirmDialog';

const FALLBACK_PALETTE = {
  background: '#18181b',
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#3f3f46',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  accent: '#6366f1',
  accentStrong: '#4f46e5',
  success: '#10b981',
  warning: '#f59e0b',
  danger: '#ef4444',
  overlay: 'rgba(0, 0, 0, 0.6)',
  radius: 10,
  focusStyle: {},
};

const SORTS = [
  { value: 'name', label: uiText('Name') },
  { value: 'count', label: uiText('Most used') },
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
  return uiMessage("Delete the \"%(value_1)s\" tag from your library? This removes it from every item and person.", tag.name);
}

function TagDeleteDialog({ tag, palette, busy = false, onCancel, onConfirm }) {
  const colors = mergePalette(palette);
  return <ConfirmDialog
    visible={!!tag}
    title={uiText("Delete tag")}
    message={tag ? deleteMessage(tag) : ''}
    warning={tag ? uiText('This removes the tag from every item and person that uses it.') : ''}
    confirmLabel={uiText("Delete tag")}
    cancelLabel={uiText("Keep tag")}
    busy={busy}
    palette={colors}
    onCancel={onCancel}
    onConfirm={onConfirm} />;
}

function TagTypeChips({ tag, palette, onOpenType }) {
  const colors = mergePalette(palette);
  const types = tag.types || [];
  if (!types.length) {
    return <Text style={[styles.muted, { color: colors.textMuted }]}>{uiText("Not used yet")}</Text>;
  }
  return <View style={styles.chipRow}>
    {types.map(type => <Chip
      key={type.key}
      label={`${type.label} (${type.count})`}
      pill
      palette={{
        badgeBorder: 'transparent',
        badgeBackground: colors.surface,
        badgeText: colors.textSecondary,
        badgeHover: colors.surfaceMuted,
        interactiveStyle: { paddingVertical: 2, borderWidth: 0 },
        focusStyle: {},
      }}
      onPress={onOpenType ? () => onOpenType(tag, type) : undefined}
      accessibilityLabel={onOpenType ? uiMessage("Open %(value_1)s filtered by %(value_2)s", type.label, tag.name) : undefined} />)}
  </View>;
}

// Where the person pressed, so the menu opens beside the button instead of at the screen edge.
function pressAnchor(event) {
  const native = event?.nativeEvent;
  return native && Number.isFinite(native.pageX) ? { x: native.pageX, y: native.pageY, width: 0, height: 0 } : null;
}

function TagRow({ tag, palette, onDelete, onOpenType }) {
  const colors = mergePalette(palette);
  const [menu, setMenu] = useState(null);
  const total = tag.count === 1 ? '1 item' : uiMessage("%(value_1)s items", tag.count);
  return <View style={styles.indexRow}>
    <View style={styles.indexHead}>
      <View style={styles.tagBody}>
        <Text numberOfLines={1} style={[styles.tagName, { color: colors.text }]}>{tag.name}</Text>
        <Text style={[styles.count, { color: colors.textMuted }]}>{total}</Text>
      </View>
      <Pressable accessibilityRole="button" accessibilityLabel={uiMessage("More actions for %(value_1)s", tag.name)} hitSlop={4}
        onPress={event => setMenu(pressAnchor(event) || {})} style={({ pressed }) => [styles.choiceMore, { opacity: pressed ? 0.6 : 1 }]}>
        <Icon spec={actionIcons.ellipsis} color={colors.textMuted} size={20} />
      </Pressable>
    </View>
    <TagTypeChips tag={tag} palette={colors} onOpenType={onOpenType} />
    <DropdownMenu open={!!menu} anchor={menu?.x == null ? undefined : menu} align="end" onClose={() => setMenu(null)} palette={colors} closeLabel={uiText("Close menu")}>
      <DropdownHeading palette={colors}>{tag.name}</DropdownHeading>
      <DropdownItem label={uiText("Delete tag")} danger palette={colors}
        onPress={() => { setMenu(null); onDelete?.(tag); }} />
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
  emptyText = uiText('No tags yet. Add tags to items from their detail page to see them here.'),
  searchPlaceholder = uiText('Search tags...'),
  onQueryChange,
  onSortChange,
  onDelete,
  onOpenType,
}) {
  const variant = groupedVariant(requested);
  const colors = mergePalette(palette);
  return <View style={styles.stack}>
    {showControls ? <>
      <TextField
        label={uiText("Search tags")}
        labelHidden
        value={query}
        placeholder={searchPlaceholder}
        accessibilityLabel={uiText("Search tags")}
        onChangeText={onQueryChange}
        palette={colors} />
      <View style={styles.chipRow}>
        {SORTS.map(option => <Chip
          key={option.value}
          label={option.label}
          palette={chipPalette(colors, sort === option.value)}
          pressed={sort === option.value}
          accessibilityLabel={uiMessage("Sort tags by %(value_1)s", option.label)}
          onPress={() => onSortChange?.(option.value)} />)}
      </View>
    </> : null}
    {tags.length
      ? <RowGroup palette={colors} variant={variant}>
        {tags.map(tag => <TagRow key={tag.id} tag={tag} palette={colors}
          onDelete={onDelete} onOpenType={onOpenType} />)}
      </RowGroup>
      : <Text style={[styles.empty, { color: colors.textSecondary }]}>{emptyText}</Text>}
  </View>;
}

export function TagMediaFilter({
  options = [],
  active = 'all',
  allLabel = 'All',
  prompt = uiText('Browse by media type:'),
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
      {uiMessage("Showing %(value_1)s.", selected.label)}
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
  const [query, setQuery] = useState('');
  const [menuTag, setMenuTag] = useState(null);
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [pendingId, setPendingId] = useState(null);
  const name = query.trim();
  const needle = name.toLowerCase();
  const filtered = useMemo(() => (needle ? tags.filter(tag => tag.name.toLowerCase().includes(needle)) : tags),
    [needle, tags]);
  const exists = tags.some(tag => tag.name.toLowerCase() === needle);
  const canCreate = name.length > 0 && !exists && !busy;

  function close() {
    setQuery('');
    setMenuTag(null);
    setDeleteTarget(null);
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
        <DropdownItem accessibilityRole="checkbox" label={tag.name} checked={!!tag.hasTag} numberOfLines={1}
          disabled={locked} palette={colors} onPress={() => toggle(tag)}
          icon={pending ? <Spinner size={16} color={colors.textMuted} /> : null} />
      </View>
      <Pressable accessibilityRole="button" accessibilityLabel={uiMessage("More actions for %(value_1)s", tag.name)} hitSlop={4}
        disabled={busy || tag.owned === false} onPress={event => setMenuTag({ tag, anchor: pressAnchor(event) })}
        style={({ pressed }) => [styles.choiceMore, { opacity: pressed || busy ? 0.6 : 1 }]}>
        <Icon spec={actionIcons.ellipsis} color={colors.textMuted} size={20} />
      </Pressable>
    </View>;
  });

  const panel = <View style={[styles.assign, variant !== 'web' && (embedded || plain) && styles.assignNative]}>
    <TextField label={uiText("Search or create a tag")} labelHidden value={query} maxLength={50}
      placeholder={uiText("Search or create a tag")} accessibilityLabel={uiText("Search or create a tag")}
      onChangeText={setQuery} onSubmitEditing={createTag} error={error} palette={colors} />
    {canCreate || pendingId === 'new' ? <RowGroup palette={groupColors} variant={variant}>
      <GroupedRow icon={actionIcons.plus} tone="accent" label={uiMessage("Create tag \"%(value_1)s\"", name)}
        disabled={busy} onPress={createTag} palette={groupColors}>
        {pendingId === 'new' && busy ? <Spinner size={16} color={colors.textMuted} /> : null}
      </GroupedRow>
    </RowGroup> : null}
    {rows.length ? <RowGroup palette={groupColors} variant={variant}>{rows}</RowGroup>
      : <Text style={[styles.empty, { color: colors.textSecondary }]}>
        {tags.length ? uiText('No tags match. Create one above.') : uiText('No tags yet. Type a name to create your first.')}
      </Text>}
  </View>;

  const menu = <DropdownMenu open={!!menuTag} anchor={menuTag?.anchor || undefined} align="end" onClose={() => setMenuTag(null)} palette={colors} closeLabel={uiText("Close menu")}>
    <DropdownHeading palette={colors}>{menuTag?.tag.name}</DropdownHeading>
    <DropdownItem label={uiText("Delete tag from library")} danger palette={colors}
      onPress={() => { setDeleteTarget(menuTag.tag); setMenuTag(null); }} />
  </DropdownMenu>;

  const tail = <>
    {menu}
    <TagDeleteDialog tag={deleteTarget} palette={colors} busy={busy}
      onCancel={() => setDeleteTarget(null)} onConfirm={confirmDelete} />
  </>;

  if (embedded || plain) return <>{panel}{tail}</>;
  return <>
    <RatingSheet open={open} title={uiText("Tags")} subtitle={item?.title ? `${item.title}${item.subtitle ? ` · ${item.subtitle}` : ''}` : undefined}
      palette={colors} closeLabel={uiText("Done")} onClose={close}>{panel}</RatingSheet>
    {tail}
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
}) {
  const colors = mergePalette(palette);
  const tag = tags.find(entry => entry.name === selectedTag);
  const count = selectedItems.length || itemCount;
  return <BulkActionDialog
    open={open}
    title={uiText("Apply Tag")}
    description={uiMessage("Choose one tag for the selected items (%(value_1)s).", count)}
    confirmLabel={action === 'add' ? uiText('Add tag') : uiText('Remove tag')}
    cancelLabel={uiText("Cancel")}
    busy={busy}
    confirmDisabled={!selectedTag || count === 0}
    palette={colors}
    onConfirm={onApply}
    onClose={onClose}>
    {selectedItems.length ? <View style={styles.bulkBlock}>
      <Text style={[styles.bulkHeading, { color: colors.textMuted }]}>{uiText("Selected items")}</Text>
      {selectedItems.map(item => <Text key={item.id} numberOfLines={1}
        style={[styles.bulkItem, { color: colors.textSecondary }]}>
        {item.title}{item.detail ? ` · ${item.detail}` : ''}
      </Text>)}
    </View> : null}
    <View style={styles.bulkBlock}>
      <Text style={[styles.bulkHeading, { color: colors.textMuted }]}>{uiText("Action")}</Text>
      {[{ value: 'add', label: uiText('Add tag') }, { value: 'remove', label: uiText('Remove tag') }].map(option =>
        <BulkOptionRow key={option.value} label={option.label} selected={action === option.value}
          palette={colors} onPress={() => onActionChange?.(option.value)} />)}
    </View>
    <View style={styles.bulkBlock}>
      <Text style={[styles.bulkHeading, { color: colors.textMuted }]}>{uiText("Tag")}</Text>
      {tags.length ? tags.map(entry => <BulkOptionRow key={entry.id} label={entry.name}
        detail={Number.isFinite(entry.count)
          ? `${entry.count} ${entry.count === 1 ? 'item' : 'items'}`
          : undefined}
        selected={selectedTag === entry.name} palette={colors}
        onPress={() => onSelectTag?.(entry.name)} />) : <Text style={[styles.muted, { color: colors.textMuted }]}>
        {uiText('No tags yet. Create a tag from an item first.')}
      </Text>}
      {tag ? <Text style={[styles.bulkNote, { color: colors.textMuted }]}>
        {uiMessage("%(value_1)s tag \"%(value_2)s\" for selected items (%(value_3)s).", action === 'add' ? uiText('Add') : uiText('Remove'), tag.name, count)}
      </Text> : null}
      {error ? <Text accessibilityRole="alert" style={[styles.error, { color: colors.danger }]}>{error}</Text> : null}
    </View>
  </BulkActionDialog>;
}

const styles = StyleSheet.create({
  stack: { gap: 12 },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  indexRow: { paddingHorizontal: 16, paddingVertical: 10, gap: 8 },
  indexHead: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  tagBody: { flex: 1, minWidth: 0, gap: 8 },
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
