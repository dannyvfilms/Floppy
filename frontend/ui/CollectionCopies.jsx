import { Modal } from './Modal';
import { CopyThumb, WantedCopyList } from './VolumeCopies';
import React, { useEffect, useRef, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { Badge } from './Badge';
import { actionIcons } from './actionIcons';
import { Button } from './Button';
import { Icon } from './Icon';
import { sectionSpacing } from './sectionSpacing';
import { denseItemSize, textRoles } from './textRoles';
import { CardRow } from './CardRow';
import { DateTimePicker } from './DateTimePicker';
import { FormError, FormHeader, FormSelect } from './MediaCardFormControls';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { BreakdownRow, GroupSurface, RowGroup, GroupedRow, GroupedSwitchRow, GroupedSelectRow, GroupedTextRow, BreakdownCard, GroupSection, RowMenu, groupPalette, SWATCHES } from './GroupedRows';
import { groupedVariant } from './groupedVariant';

const DEFAULT_LABELS = {
  title: 'Collection Entry',
  existing: 'Existing Entries',
  addCopy: 'Add Copy',
  yes: 'Yes',
  addAnother: 'Add Another Copy',
  editCopy: 'Edit Copy',
  save: 'Save',
  cancel: 'Cancel',
  remove: 'Remove',
  edit: 'Edit',
  collected: 'Collected',
  noCopies: 'No owned copies recorded.',
  format: 'Format',
  empty: 'No copies yet.',
  completeness: 'Completeness',
  partial: 'Partial',
  full: 'Full',
  copyLabel: 'Copy',
  seasonScope: 'Apply collection to',
  thisItem: 'This item only',
  season: 'A season',
  episodes: 'Every episode',
  seasonNumber: 'Season',
  cascade: 'Saving creates one copy for every episode in the selected scope.',
  cascadeItem: 'Saving adds a copy for this item only.',
  cascadeSeason: 'Saving adds one copy for every episode in this season.',
  cascadeEpisodes: 'Saving adds one copy for every episode in the show.',
  required: 'This field is required.',
  invalidNumber: 'Enter a number.',
  minimum: 'Must be at least zero.',
  ownerOnly: 'Only the collection owner can edit copies.',
  openDetails: 'Open media details',
  close: 'Close',
  saved: 'Copy saved.',
  saving: 'Saving…',
  discardTitle: 'Discard changes?',
  discardMessage: 'Your changes have not been saved.',
  discardConfirm: 'Discard Changes',
  keepEditing: 'Keep Editing',
};

function mergeLabels(labels) {
  return { ...DEFAULT_LABELS, ...(labels || {}) };
}

function qualityLine(copy) {
  return [copy.mediaType, copy.resolution ? collectionResolution(copy.resolution) : '', copy.hdr, copy.audioCodec, copy.audioChannels]
    .filter(Boolean).join(' · ');
}

export function CollectionShowMore({ expanded, onPress, remaining, palette: suppliedPalette, variant: requested }) {
  const variant = groupedVariant(requested);
  const palette = groupPalette(suppliedPalette);
  return <Pressable accessibilityRole="button" accessibilityState={{ expanded }}
    onPress={onPress} style={[styles.copyMore,
      // Web's server-rendered final row has no bottom margin; the other rows do.
      variant === 'web' && expanded && { paddingTop: 24 }]}>
    <Text style={[styles.contextMore, { color: palette.accent }]}>{expanded ? 'Show less' : `Show ${remaining} more`}</Text>
  </Pressable>;
}

export function collectionSeasonEpisodes(episodes = []) {
  return episodes.map(episode => ({
    id: String(episode.id),
    label: `S${String(episode.season_number).padStart(2, '0')}E${String(episode.episode_number ?? 0).padStart(2, '0')} · ${episode.title}`,
    resolution: episode.resolutions.length ? episode.resolutions.map(collectionResolution).join(', ') : 'Missing',
  }));
}

export function CollectionEpisodeList({ episodes = [], palette: suppliedPalette, variant: requested }) {
  const variant = groupedVariant(requested);
  const palette = groupPalette(suppliedPalette);
  return <View style={[styles.copyEpisodes, variant === 'web' && styles.copyEpisodesWeb, { borderColor: palette.border }]}>
    {episodes.map(episode => <View key={episode.id} style={styles.contextItemRow}>
      <Text numberOfLines={1} style={[styles.contextItemLabel, { color: palette.text }]}>{episode.label}</Text>
      <Text numberOfLines={1} style={[styles.contextItemResolutions, { color: palette.textMuted }]}>{episode.resolution}</Text>
    </View>)}
  </View>;
}

export function CollectionEpisodeToggle({ expanded = false, onPress, palette: suppliedPalette, label = 'episodes' }) {
  const palette = groupPalette(suppliedPalette);
  return <Pressable accessibilityRole="button" accessibilityState={{ expanded }}
    accessibilityLabel={`${expanded ? 'Hide' : 'Show'} ${label}`} onPress={onPress} style={styles.iconButton}>
    <View style={expanded ? { transform: [{ rotate: '180deg' }] } : undefined}><Icon spec={actionIcons.chevronDown} color={palette.textMuted} size={18} /></View>
  </Pressable>;
}

// One owned copy: the row edits it, everything else is in its menu. Also the
// web collection dialog's row, so both platforms present a copy the same way.
export function CollectionCopyRow({ copy, labels: suppliedLabels, palette: suppliedPalette, canMutate = false, onEdit, onRemove, onCover, separator = false, flush = false, expanded = false, onToggle, focused = false }) {
  const labels = mergeLabels(suppliedLabels);
  const palette = groupPalette(suppliedPalette);
  const detail = qualityLine(copy);
  const name = copy.label || labels.copyLabel;
  const actions = canMutate ? [
    onEdit && { label: labels.edit, onPress: () => onEdit(copy) },
    onCover && copy.coverPath && { label: 'Change cover', onPress: () => onCover(copy) },
    onRemove && { label: labels.remove, destructive: true, onPress: () => onRemove(copy) },
  ].filter(Boolean) : [];
  return <View style={[separator ? { borderTopWidth: StyleSheet.hairlineWidth, borderColor: palette.border } : undefined,
    focused ? { backgroundColor: palette.surfaceStrong } : undefined]}>
    <CardRow first={!separator && !flush} flush={flush} leading={copy.cover ? <CopyThumb uri={copy.cover} label={`Cover of ${name}`} palette={palette} /> : null}
      onPress={canMutate && onEdit ? () => onEdit(copy) : undefined} accessibilityRole="button"
      accessibilityLabel={`${labels.edit} ${name}`}
      accessory={actions.length || copy.episodes?.length ? <View style={styles.copyActions}>
        {copy.episodes?.length ? <CollectionEpisodeToggle expanded={expanded} onPress={onToggle} palette={palette} label={`episodes for ${copy.label}`} /> : null}
        {actions.length ? <RowMenu actions={actions} label={`Actions for ${name}`} closeLabel={labels.cancel} palette={palette} /> : null}
      </View> : null}>
      <View style={styles.copyTitleRow}>
        <Text style={[styles.copyTitle, { color: palette.text }]}>{copy.label || labels.copyLabel}</Text>
        {copy.completeness?.isPartial ? <Badge
          label={`${copy.completeness.collected}/${copy.completeness.total} · ${labels.partial}`}
          size="xs" nowrap palette={{
            outline: { color: palette.warning, borderColor: palette.border, borderWidth: 1 },
          }} /> : null}
      </View>
      {copy.sourceLabels?.length ? <Text style={[styles.copyMeta, { color: palette.textMuted }]}>{`Source: ${copy.sourceLabels.join(' · ')}`}</Text> : null}
      {copy.qualityLabel || detail ? <Text style={[styles.copyDetail, { color: palette.textSecondary }]}>{copy.qualityLabel || detail}</Text> : null}
      {copy.customSummary ? <Text style={[styles.copyMeta, { color: palette.textMuted }]}>{copy.customSummary}</Text> : null}
      {copy.purchasePrice || copy.purchaseLocation ? <Text style={[styles.copyMeta, { color: palette.textMuted }]}>
        {[copy.purchasePrice, copy.purchaseLocation].filter(Boolean).join(' · ')}
      </Text> : null}
      {copy.collectedAt ? <Text style={[styles.copyMeta, { color: palette.textMuted }]}>
        {labels.collected}: {copy.collectedAtLabel || copy.collectedAt}
      </Text> : null}
    </CardRow>
    {expanded ? <CollectionEpisodeList episodes={copy.episodes} palette={palette} /> : null}
  </View>;
}

export function CollectionCopySummary({ copies = [], labels: suppliedLabels, palette: suppliedPalette, canMutate = false, onEdit, onRemove, onCover, initialLimit, focusedCopyId = null }) {
  const [showAll, setShowAll] = useState(false);
  const [expandedIds, setExpandedIds] = useState([]);
  const labels = mergeLabels(suppliedLabels);
  const palette = groupPalette(suppliedPalette);
  if (!copies.length) return <Text style={[styles.emptyCopy, { color: palette.textMuted }]}>{labels.noCopies}</Text>;
  return <GroupSurface palette={palette}>
    {(showAll || !initialLimit ? copies : copies.slice(0, initialLimit)).map((copy, index) => <CollectionCopyRow key={copy.id} copy={copy} labels={labels} palette={palette}
      separator={index > 0} canMutate={canMutate} onEdit={onEdit} onRemove={onRemove} onCover={onCover}
      focused={focusedCopyId != null && String(copy.id) === String(focusedCopyId)}
      expanded={expandedIds.includes(copy.id)} onToggle={() => setExpandedIds(current => current.includes(copy.id) ? current.filter(id => id !== copy.id) : [...current, copy.id])} />)}
    {initialLimit && copies.length > initialLimit ? <CollectionShowMore expanded={showAll}
      onPress={() => setShowAll(value => !value)} remaining={copies.length - initialLimit} palette={palette} /> : null}
  </GroupSurface>;
}

// Each Add Copy field's leading icon and example text. Web names are snake_case
// and Expo's camelCase, so lookups ignore case and underscores; Platform and
// Edition are games' use of the resolution and hdr fields.
const COPY_FIELD_ICONS = {
  format: actionIcons.disc,
  resolution: actionIcons.monitor,
  platform: actionIcons.monitor,
  hdr: actionIcons.sun,
  edition: actionIcons.star,
  is3d: actionIcons.cube,
  audiocodec: actionIcons.audioLines,
  audiochannels: actionIcons.speaker,
  bitrate: actionIcons.gauge,
  purchaseprice: actionIcons.dollar,
  location: actionIcons.mapPin,
  purchaselocation: actionIcons.mapPin,
  collectedat: actionIcons.calendar,
};
const COPY_FIELD_EXAMPLES = {
  purchaseprice: '9.99',
  location: 'Amazon',
  purchaselocation: 'Amazon',
  collectedat: 'YYYY-MM-DD',
};
const fieldKey = value => String(value || '').replace(/_/g, '').toLowerCase();

function MediumFields({ fields = [], values, errors, palette, canMutate, onChange, popover, variant, title, renderSelectPicker }) {
  const iconFor = field => COPY_FIELD_ICONS[fieldKey(field.label)] || COPY_FIELD_ICONS[fieldKey(field.name)] || actionIcons.page;
  const dates = fields.filter(field => field.type === 'datetime');
  return <View style={styles.fieldStack}>
  <RowGroup title={title} palette={palette} variant={variant}>
    {fields.filter(field => field.type !== 'datetime').map(field => {
      if (field.type === 'select') {
        return <GroupedSelectRow key={field.name} icon={iconFor(field)} label={field.label} required={field.required}
          error={errors[field.name]} palette={palette} filter popover={popover} multiple={field.multiple}
          renderPicker={field.multiple ? undefined : renderSelectPicker}
          customOptions={field.customOptions} customLabel={field.customLabel}
          searchPlaceholder={field.searchPlaceholder}
          value={values[field.name] ?? ''} options={field.options || []} disabled={!canMutate}
          onChange={event => onChange?.(field.name, event.target.value)} />;
      }
      if (field.type === 'checkbox') {
        return <GroupedSwitchRow key={field.name} icon={iconFor(field)} label={field.label} value={!!values[field.name]}
          palette={palette} variant={variant} disabled={!canMutate}
          onValueChange={value => onChange?.(field.name, value)} />;
      }
      return <GroupedTextRow key={field.name} icon={iconFor(field)} label={field.label} value={values[field.name] ?? ''}
        required={field.required} error={errors[field.name]} placeholder={COPY_FIELD_EXAMPLES[fieldKey(field.name)] || field.placeholder || field.help}
        keyboardType={field.type === 'number' ? 'decimal-pad' : 'default'}
        editable={canMutate} palette={palette}
        onChangeText={value => onChange?.(field.name, value)} />;
    })}
  </RowGroup>
  {/* C-ROW: a date field is too wide for a row's value, so it sits under the group. */}
  {dates.map(field => <View key={field.name} style={styles.wideField}>
    <Text style={[styles.wideLabel, { color: palette.textSecondary }]}>{field.label}</Text>
    <DateTimePicker value={values[field.name] ?? ''} trackTime
      onChange={value => onChange?.(field.name, value)} palette={palette} />
    {errors[field.name] ? <Text accessibilityLiveRegion="polite" style={[styles.rowError, { color: palette.danger }]}>{errors[field.name]}</Text> : null}
  </View>)}
  </View>;
}

export function CollectionCopyEditor({
  fields = [],
  values = {},
  errors = {},
  labels: suppliedLabels,
  palette: suppliedPalette,
  canMutate = false,
  onChange,
  popover = false,
  variant: requested,
  title,
  renderSelectPicker,
  children,
}) {
  const variant = groupedVariant(requested);
  const labels = mergeLabels(suppliedLabels);
  const palette = groupPalette(suppliedPalette);
  if (!canMutate) return <Text style={[styles.readOnly, { color: palette.textMuted, borderColor: palette.border }]}>
    {labels.ownerOnly}
  </Text>;
  return <View style={styles.editor}>
    <MediumFields fields={fields} values={values} errors={errors}
      palette={palette} canMutate={canMutate} onChange={onChange} popover={popover} variant={variant} title={title} renderSelectPicker={renderSelectPicker} />
    {children}
  </View>;
}

export function CollectionSeasonCascade({
  scope = 'item',
  seasons = [],
  selectedSeason,
  labels: suppliedLabels,
  palette: suppliedPalette,
  canMutate = false,
  onScopeChange,
  onSeasonChange,
}) {
  const labels = mergeLabels(suppliedLabels);
  const palette = groupPalette(suppliedPalette);
  if (!seasons.length) return null;
  const scopeOptions = [
    { value: 'item', label: labels.thisItem },
    { value: 'season', label: labels.season },
    { value: 'episodes', label: labels.episodes },
  ];
  const seasonOptions = seasons.map(season => ({
    value: String(season.number),
    label: season.label || `Season ${season.number}`,
  }));
  const note = scope === 'season' ? labels.cascadeSeason
    : scope === 'episodes' ? labels.cascadeEpisodes
      : labels.cascadeItem;
  return <View style={[styles.cascade, { borderColor: palette.border, backgroundColor: palette.surfaceStrong }]}>
    <FormSelect label={labels.seasonScope} value={scope} options={scopeOptions}
      palette={palette} onChange={value => onScopeChange?.(value)} />
    {scope === 'season' ? <FormSelect label={labels.seasonNumber}
      value={String(selectedSeason ?? seasonOptions[0]?.value ?? '')}
      options={seasonOptions} palette={palette}
      onChange={value => onSeasonChange?.(value)} /> : null}
    <Text style={[styles.cascadeNote, { color: palette.textMuted }]}>{note}</Text>
  </View>;
}

function collectionResolution(value) {
  if (!value) return 'Unknown';
  const resolution = String(value).match(/(?:^|_)(2160p|1080p|720p|576p|480p|4k|8k)(?:$|_)/i);
  if (resolution) return resolution[1].toLowerCase();
  return String(value).replace(/_/g, ' ').replace(/\b(hd|sd|uhd)\b/gi, part => part.toUpperCase());
}

export function CollectionContextCard({ context, palette: suppliedPalette, variant: requested }) {
  const variant = groupedVariant(requested);
  const [itemsExpanded, setItemsExpanded] = useState(false);
  const [showAllItems, setShowAllItems] = useState(false);
  const palette = groupPalette(suppliedPalette);
  const copies = context?.copies || [];
  const groups = new Map();
  const items = new Map();
  if (Array.isArray(context?.resolutionCounts)) {
    context.resolutionCounts.forEach(({ resolution, count }) => {
      const label = collectionResolution(resolution);
      groups.set(label, (groups.get(label) || 0) + count);
    });
  }
  copies.forEach(copy => {
    if (!Array.isArray(context?.resolutionCounts)) {
      const resolution = collectionResolution(copy.resolution);
      groups.set(resolution, (groups.get(resolution) || 0) + 1);
    }
    const item = items.get(copy.item_id) || { title: copy.item__title, copies: [] };
    item.copies.push(copy);
    items.set(copy.item_id, item);
  });
  const itemRows = new Map();
  copies.forEach(copy => {
    const season = copy.item__season_number;
    const episode = copy.item__episode_number;
    const key = season == null ? `item:${copy.item_id}` : `${season}:${episode ?? ''}`;
    const row = itemRows.get(key) || {
      key, season, episode,
      label: season == null ? copy.item__title : `${`S${String(season).padStart(2, '0')}${episode == null ? '' : `E${String(episode).padStart(2, '0')}`}`} · ${copy.item__title}`,
      resolutions: [],
    };
    const resolution = collectionResolution(copy.resolution);
    row.resolutions.push(resolution);
    itemRows.set(key, row);
  });
  const sortedItems = [...itemRows.values()].sort((a, b) =>
    (a.season ?? -1) - (b.season ?? -1) || (a.episode ?? -1) - (b.episode ?? -1));
  const colors = SWATCHES;
  const stats = context?.stats;
  const totalEpisodes = stats?.total_episodes || 0;
  const percent = totalEpisodes ? Math.min(100, Math.floor((stats.collected_episodes || 0) / totalEpisodes * 100)) : null;
  const title = stats?.total_seasons != null
    ? `${stats.collected_seasons || 0} of ${stats.total_seasons} seasons`
    : `${copies.length} ${copies.length === 1 ? 'copy' : 'copies'}`;
  const showItems = [...items.values()].some(item => item.copies.length > 1)
    || [...itemRows.values()].some(row => row.resolutions.length > 1);
  return <GroupSection title="Summary" palette={palette} variant={variant}>
    <BreakdownCard palette={palette} variant={variant} label="collection breakdown"
      title={context?.error ? 'Collection unavailable' : context ? title : 'Loading collection…'}
      meta={percent != null ? `${percent}%` : null}
      fill={percent ?? (copies.length ? 100 : 0)}
      segments={[...groups].map(([name, count], index) => ({ key: name, value: count, color: colors[index % colors.length] }))}
      caption={totalEpisodes ? `${stats.collected_episodes || 0} of ${totalEpisodes} episodes collected` : `${copies.length} ${copies.length === 1 ? 'copy' : 'copies'} collected`}>
        {!copies.length ? <Text style={[styles.contextMeta, { color: palette.textMuted }]}>No owned copies recorded.</Text> : null}
        {[...groups].map(([name, count], index) => <BreakdownRow key={name} label={name} count={count}
          swatch={colors[index % colors.length]} palette={palette} />)}
        {totalEpisodes > 0 ? <View style={styles.contextRow}>
          <View style={[styles.contextSwatch, { backgroundColor: palette.surfaceStrong }]} />
          <Text style={[styles.contextRowLabel, { color: palette.text }]}>Missing</Text>
          <Text style={[styles.contextMeta, { color: palette.textMuted }]}>{Math.max(0, totalEpisodes - (stats.collected_episodes || 0))}</Text>
        </View> : null}
        {showItems && totalEpisodes > 0 ? <Text style={[styles.contextMeta, { color: palette.textMuted }]}>Resolution reflects the latest copy of each episode.</Text> : null}
        {showItems ? <View style={styles.contextItems}>
          <View style={[styles.contextDivider, { backgroundColor: palette.textMuted }]} />
          <Pressable accessibilityRole="button" accessibilityState={{ expanded: itemsExpanded }}
            accessibilityLabel={`${itemsExpanded ? 'Hide' : 'Show'} ${copies.length} collected items`}
            onPress={() => setItemsExpanded(value => !value)} style={styles.contextHeader}>
            <Text style={[styles.contextRowLabel, { color: palette.text }]}>Collected items</Text>
            <View style={styles.contextDisclosure}>
              <Text style={[styles.contextMeta, { color: palette.textMuted }]}>{copies.length}</Text>
              <View style={itemsExpanded ? { transform: [{ rotate: '180deg' }] } : undefined}>
                <Icon spec={actionIcons.chevronDown} size={18} color={palette.textMuted} />
              </View>
            </View>
          </Pressable>
          {itemsExpanded ? <>
            {(showAllItems ? sortedItems : sortedItems.slice(0, 5)).map(row => <View key={row.key} style={styles.contextItemRow}>
              <Text numberOfLines={1} style={[styles.contextItemLabel, { color: palette.text }]}>{row.label}</Text>
              <Text numberOfLines={1} style={[styles.contextItemResolutions, { color: palette.textMuted }]}>{row.resolutions.join(', ')}</Text>
            </View>)}
            {sortedItems.length > 5 ? <Pressable accessibilityRole="button"
              onPress={() => setShowAllItems(value => !value)}>
              <Text style={[styles.contextMore, { color: palette.accent }]}>{showAllItems ? 'Show less' : `Show ${sortedItems.length - 5} more`}</Text>
            </Pressable> : null}
          </> : null}
        </View> : null}
    </BreakdownCard>
  </GroupSection>;
}

export function CollectionCopyDialog({
  visible = false,
  embedded = false,
  renderSheet,
  item,
  context,
  showExisting = true,
  copies = [],
  copyLimit,
  fields = [],
  values = {},
  errors = {},
  labels: suppliedLabels,
  palette: suppliedPalette,
  canMutate = false,
  scope = 'item',
  seasons = [],
  selectedSeason,
  editingId = null,
  busy = false,
  saveNote = '',
  onClose: suppliedOnClose,
  onChange,
  onScopeChange,
  onSeasonChange,
  onSave,
  onEdit,
  onRemove,
  onCover,
  wanted,
  onAcquireWanted,
  onCoverWanted,
  onRemoveWanted,
  onOpenDetails,
  focusedCopyId = null,
  renderSelectPicker,
  children,
}) {
  const labels = mergeLabels(suppliedLabels);
  const palette = groupPalette(suppliedPalette);
  const viewport = useWindowDimensions();
  const [discardOpen, setDiscardOpen] = useState(false);
  const scrollRef = useRef(null);
  // Dirty baseline for the editable copy form: the last saved (or newly
  // opened) values plus cascade scope. It resets when a different item or
  // copy is opened, so reverting to those values is clean again.
  // A prefilled value arriving after opening is part of the baseline, not an edit.
  const baselineKey = `${item?.id ?? item?.title ?? ''}|${editingId ?? ''}|${item?.prefill ?? ''}`;
  const baselineRef = useRef(null);
  const baselineFor = useRef(null);
  const snapshotOf = source => [
    Object.keys(source.values || {}).sort().map(key => `${key}=${String(source.values[key] ?? '')}`).join('&'),
    source.scope || 'item', String(source.selectedSeason ?? ''),
  ].join('|');
  if (baselineFor.current !== baselineKey) {
    baselineFor.current = baselineKey;
    baselineRef.current = snapshotOf({ values, scope, selectedSeason });
  }
  const dirty = canMutate && baselineRef.current !== null
    && snapshotOf({ values, scope, selectedSeason }) !== baselineRef.current;
  function requestClose() {
    if (busy) return;
    if (dirty) {
      setDiscardOpen(true);
      return;
    }
    suppliedOnClose?.();
  }
  const onClose = requestClose;
  useEffect(() => {
    if (errors.form) scrollRef.current?.scrollTo?.({ y: 0, animated: true });
  }, [errors.form]);
  if (!item) return null;
  const completeness = item.completeness;
  const content = <>
        <ScrollView ref={scrollRef} style={styles.dialogScroll} contentContainerStyle={[styles.dialogContent, (embedded || renderSheet) && { gap: sectionSpacing(viewport.width) }]}
          keyboardShouldPersistTaps="handled">
          {context !== undefined ? <CollectionContextCard context={context} palette={palette} /> : null}
          {!embedded ? <View style={styles.itemHeader}>
            <Text style={[styles.itemTitle, { color: palette.text }]}>{item.title}</Text>
            <Text style={[styles.itemMeta, { color: palette.textSecondary }]}>
              {[item.mediaTypeLabel || item.mediaType, item.format, item.resolution].filter(Boolean).join(' · ')}
            </Text>
            {completeness?.total ? <View style={styles.badgeRow}>
              <Badge label={completeness.isPartial
                ? `${completeness.collected}/${completeness.total} · ${labels.partial}`
                : `${completeness.total}/${completeness.total} · ${labels.full}`}
                size="sm" nowrap palette={{
                  outline: { color: completeness.isPartial ? palette.warning : palette.success, borderColor: palette.border, borderWidth: 1 },
                }} />
            </View> : null}
          </View> : null}

          {onOpenDetails ? <Button label={labels.openDetails} tone="surface" onPress={onOpenDetails} /> : null}

          {showExisting ? <GroupSection title={labels.existing} palette={palette}>
            <CollectionCopySummary copies={copies} labels={labels} palette={palette}
              canMutate={canMutate} onEdit={onEdit} onRemove={onRemove} onCover={onCover} initialLimit={copyLimit}
              focusedCopyId={focusedCopyId} />
          </GroupSection> : null}

          {!editingId ? <WantedCopyList wanted={wanted} palette={palette}
            onAcquire={canMutate ? onAcquireWanted : undefined} onCover={canMutate ? onCoverWanted : undefined}
            onRemove={canMutate ? onRemoveWanted : undefined} /> : null}

          <CollectionCopyEditor fields={fields} values={values} errors={errors}
            labels={labels} palette={palette} canMutate={canMutate} onChange={onChange} popover={embedded} renderSelectPicker={renderSelectPicker}
            title={editingId ? labels.editCopy : copies.length ? labels.addAnother : labels.addCopy} />
          {canMutate ? <CollectionSeasonCascade scope={scope} seasons={seasons} selectedSeason={selectedSeason}
            labels={labels} palette={palette} canMutate={canMutate}
            onScopeChange={onScopeChange} onSeasonChange={onSeasonChange} /> : null}
          {children}

          <FormError message={errors.form} palette={palette} />
          {saveNote ? <Text accessibilityLiveRegion="polite" style={[styles.saveNote, { color: palette.success }]}>
            {saveNote}
          </Text> : null}
        </ScrollView>
        {!renderSheet ? <View style={styles.dialogFooter}>
          <View style={styles.footerButton}><Button label={labels.cancel} tone="ghost" size="lg" width="full" disabled={busy} onPress={requestClose} /></View>
          {canMutate ? <View style={styles.footerButton}><Button label={editingId ? labels.save : labels.addCopy} pendingLabel={labels.saving} size="lg" width="full" busy={busy} disabled={busy} onPress={onSave} /></View> : null}
        </View> : null}
        <ConfirmDialog systemAlert visible={discardOpen} title={labels.discardTitle}
          message={labels.discardMessage} confirmLabel={labels.discardConfirm} cancelLabel={labels.keepEditing}
          palette={palette} onCancel={() => setDiscardOpen(false)}
          onConfirm={() => { setDiscardOpen(false); suppliedOnClose?.(); }} />
  </>;
  if (renderSheet) return renderSheet({
    open: visible, title: labels.title, editor: true,
    onClose: requestClose, onRequestClose: requestClose,
    cancelLabel: labels.cancel,
    primaryAction: canMutate ? {
      label: editingId ? labels.save : labels.addCopy, pendingLabel: labels.saving,
      busy, disabled: busy, onPress: onSave,
    } : undefined,
    dismissGuarded: dirty || busy,
    children: <View style={styles.embedded}>{content}</View>,
  });
  if (embedded) return <View style={styles.embedded}>{content}</View>;
  return <Modal visible={visible} transparent animationType="fade" onRequestClose={onClose}>
    <View style={[styles.overlay, { backgroundColor: palette.overlay }]}>
      <Pressable accessibilityRole="button" accessibilityLabel={labels.close}
        style={StyleSheet.absoluteFill} onPress={onClose} />
      <View style={[styles.dialog, { backgroundColor: palette.surface, borderColor: palette.border }]}>
        <FormHeader title={labels.title} closeLabel={labels.close} onClose={onClose} palette={palette} />
        {content}
      </View>
    </View>
  </Modal>;
}

const styles = StyleSheet.create({
  fieldStack: { gap: 12 },
  wideField: { gap: 6 },
  wideLabel: { fontSize: textRoles.meta.fontSize },
  rowError: { fontSize: 12, lineHeight: 17, paddingBottom: 8 },
  contextDisclosure: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  contextHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  contextMeta: { fontSize: textRoles.meta.fontSize },
  contextRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  contextSwatch: { width: 8, height: 8, borderRadius: 2 },
  contextRowLabel: { flex: 1, fontSize: denseItemSize },
  contextItemRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  contextItemLabel: { flex: 1, fontSize: denseItemSize },
  contextItemResolutions: { flexShrink: 1, textAlign: 'right', fontSize: textRoles.meta.fontSize },
  contextMore: { fontSize: 14 },
  contextItems: { gap: 10 },
  contextDivider: { height: 1, opacity: 0.4, marginBottom: 2 },
  copyMore: { paddingHorizontal: 16, paddingBottom: 16 },
  copyEpisodes: { marginHorizontal: 16, paddingTop: 12, paddingBottom: 16, borderTopWidth: StyleSheet.hairlineWidth, gap: 10 },
  copyEpisodesWeb: { marginHorizontal: 0, marginTop: 12 },
  copyTitleRow: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 6 },
  copyTitle: { fontSize: textRoles.cardTitle.fontSize, fontWeight: textRoles.cardTitle.fontWeight },
  copyDetail: { fontSize: textRoles.meta.fontSize, lineHeight: textRoles.meta.lineHeight },
  copyMeta: { fontSize: textRoles.caption.fontSize, lineHeight: textRoles.caption.lineHeight },
  copyActions: { flexDirection: 'row', gap: 2 },
  iconButton: { width: 32, height: 32, alignItems: 'center', justifyContent: 'center' },
  iconText: { fontSize: 17 },
  emptyCopy: { fontSize: 12, paddingVertical: 4 },
  editor: { gap: 14 },
  readOnly: { borderWidth: 1, borderRadius: 8, padding: 10, fontSize: 12, lineHeight: 17 },
  cascade: { borderWidth: 1, borderRadius: 10, padding: 12, gap: 12 },
  cascadeNote: { fontSize: 12, lineHeight: 17 },
  overlay: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 16 },
  dialog: { width: '100%', maxWidth: 620, maxHeight: '88%', borderWidth: 1, borderRadius: 14, padding: 16 },
  embedded: { flex: 1, paddingHorizontal: 16 },
  dialogScroll: { flexGrow: 0 },
  dialogContent: { gap: 16, paddingBottom: 8 },
  itemHeader: { gap: 4 },
  itemTitle: { fontSize: 18, fontWeight: '700' },
  itemMeta: { fontSize: 12 },
  badgeRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginTop: 2 },
  saveNote: { fontSize: 12, fontWeight: '600' },
  dialogFooter: { flexDirection: 'row', gap: 8, paddingTop: 12 },
  footerButton: { flex: 1 },
});
