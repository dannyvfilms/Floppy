import { uiLabels, uiMessage, uiText } from './uiText';
import React, { useEffect, useRef, useState } from 'react';
import { Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { RowGroup, GroupedRow, GroupedTextRow, separatorStyle } from './GroupedRows';
import { Button } from './Button';
import { Icon } from './Icon';
import { actionIcons } from './actionIcons';
import { NumberInput, NumberStepper } from './NumberPickerRow';
import { useInlineNumbers } from './inlineNumbers';
import { RatingSheet } from './RatingSheet';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { ReorderList } from './ReorderList';
import { systemFillColor } from './separatorColor';
import {
  MAX_CRITERIA, MAX_TIERS, addCriterion, addTier, formatScore, groupByTier, moveInTier, moveToTier,
  removeCriterion, updateCriterion, validateDraft,
} from './ratingScaleModel';

const DEFAULT_LABELS = uiLabels({
  newTitle: 'Create Rating Scale',
  editTitle: 'Edit Rating Scale',
  subtitle: 'Each criterion has its own range. Higher weights count more.',
  name: 'Name',
  namePlaceholder: 'Anime, Movies, Games',
  criterionName: 'Criterion name',
  range: 'Range',
  to: 'to',
  weight: 'Weight',
  addCriterion: 'Add Criterion',
  addTier: 'Add Weight Tier',
  moveUp: 'Move to lower weight',
  moveDown: 'Move to higher weight',
  remove: 'Remove criterion',
  save: 'Save',
  saving: 'Saving…',
  deleting: 'Deleting…',
  cancel: 'Cancel',
  close: 'Close',
  delete: 'Delete Rating Scale',
  deleteHint: 'Ratings already saved with this scale keep their scores.',
  deleteMessage: 'Delete this rating scale? Ratings already saved with this scale keep their scores.',
  discardTitle: 'Discard changes?',
  discardMessage: 'Your changes have not been saved.',
  discardConfirm: 'Discard Changes',
  keepEditing: 'Keep Editing',
});

// Creates or edits a named rating scale. Criteria sit in weight tiers (Weight 1, Weight 2, ...): the tier a
// criterion is in is its weight, so there is no weight field. Drag a handle to reorder inside a tier, or use the
// arrows to move a criterion to the next tier. Minimum and maximum use the date picker's number controls.
// Props only: the adapter owns the draft, saving and deleting.
export function RatingScaleEditor({
  open, draft, onChange, onSave, onClose, onDelete, busy = false, pendingAction: suppliedPendingAction = null, error = '', palette,
  labels: suppliedLabels, renderWheel, renderSheet,
}) {
  const labels = { ...DEFAULT_LABELS, ...suppliedLabels };
  const [picker, setPicker] = useState(null);
  const [checked, setChecked] = useState(false);
  const [discardOpen, setDiscardOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const inline = useInlineNumbers();
  // Which mutation is running, if any. `pendingAction` is the canonical prop
  // so save and delete never appear to be each other; the legacy boolean
  // `busy` keeps reading as a save in flight.
  const pendingAction = suppliedPendingAction ?? (busy ? 'save' : null);
  const saving = pendingAction === 'save';
  const deleting = pendingAction === 'delete';
  // Dirty baseline: the draft as it stood when the editor opened, in the
  // fields the payload carries. The adapter owns the draft and this sheet
  // stays mounted between openings, so capture on the open transition;
  // reverting every field (or removing an added criterion) is clean again.
  const baselineRef = useRef(null);
  const snapshotOf = current => current ? JSON.stringify({
    name: current.name, tiers: current.tiers,
    criteria: (current.criteria || []).map(criterion => [criterion.id, criterion.name, criterion.min, criterion.max, criterion.weight]),
  }) : '';
  if (!open || !draft) baselineRef.current = null;
  // A delete that settles without closing the editor failed (success closes
  // the editor in the consumer); drop the confirmation so the error shows,
  // exactly as the list editor does.
  const wasDeletingRef = useRef(false);
  useEffect(() => {
    if (deleting) wasDeletingRef.current = true;
    if (wasDeletingRef.current && !deleting) {
      wasDeletingRef.current = false;
      setConfirmDelete(false);
    }
  }, [deleting]);
  if (!draft) return null;
  // Capture on the first open render (the list editor's baseline pattern).
  if (baselineRef.current === null) baselineRef.current = snapshotOf(draft);
  const dirty = baselineRef.current !== null && snapshotOf(draft) !== baselineRef.current;
  // Every dismissal route (toolbar Cancel, close, rail close, swipe, Back,
  // Escape, backdrop) comes through here: pending mutations are never
  // interrupted, a dirty draft asks first, a clean draft closes at once.
  function requestClose() {
    if (pendingAction) return;
    if (dirty) {
      setDiscardOpen(true);
      return;
    }
    onClose?.();
  }
  const errors = checked ? validateDraft(draft) : {};
  const tiers = groupByTier(draft.criteria, draft.tiers);
  const fill = systemFillColor() || palette.surfaceStrong;
  const edit = (id, changes) => onChange(updateCriterion(draft, id, changes));

  function save() {
    if (pendingAction) return;
    setChecked(true);
    if (Object.keys(validateDraft(draft)).length) return;
    onSave(draft);
  }

  const boundLabel = (criterion, which) =>
    `${criterion.name || labels.criterionName} ${which === 'min' ? uiText('minimum') : uiText('maximum')}`;
  const pill = (criterion, which) => {
    const active = picker && picker.id === criterion.id && picker.which === which;
    const score = formatScore(criterion[which]);
    return <View style={styles.pill}>
      <Button tone="surface" width="full" expanded={Boolean(active)}
        accessibilityLabel={`${boundLabel(criterion, which)}: ${score}`}
        palette={{ ...palette, radius: 17, surfaceStrong: fill, border: active ? palette.accent : 'transparent' }}
        onPress={() => setPicker(active ? null : { id: criterion.id, which })}>
        <Text style={[styles.pillText, { color: palette.text }]}>{score}</Text>
      </Button>
    </View>;
  };

  const arrow = (criterion, direction, label) => {
    const target = criterion.weight + direction;
    // An unavailable arrow keeps its space so the range inputs line up from row to row.
    if (target < 1 || target > draft.tiers) return <View key={direction} style={styles.iconButton} />;
    return <Pressable key={direction} accessibilityRole="button" accessibilityLabel={`${label}: ${criterion.name || labels.criterionName}`}
      hitSlop={6} onPress={() => onChange(moveToTier(draft, criterion.id, target))} style={styles.iconButton}>
      <View style={direction < 0 ? { transform: [{ rotate: '180deg' }] } : undefined}>
        <Icon spec={actionIcons.chevronDown} color={palette.textMuted} size={18} />
      </View>
    </Pressable>;
  };
  const trash = criterion => draft.criteria.length > 1 ? <Pressable accessibilityRole="button" hitSlop={6}
    accessibilityLabel={`${labels.remove}: ${criterion.name || labels.criterionName}`}
    onPress={() => onChange(removeCriterion(draft, criterion.id))} style={styles.iconButton}>
    <Icon spec={actionIcons.trash} color={palette.textMuted} size={18} />
  </Pressable> : <View style={styles.iconButton} />;
  const actions = criterion => <>{draft.tiers > 1 ? <>{arrow(criterion, -1, labels.moveUp)}{arrow(criterion, 1, labels.moveDown)}</> : null}{trash(criterion)}</>;

  // One line per criterion, like the Tracking date rows: handle, name, then the range. Desktop types the range into
  // whole-number inputs; phones and native show pills and open a wheel (or stepper) below the row. The move and
  // remove buttons stay on the same line either way.
  const criterionBlock = (criterion, handle) => {
    const active = picker && picker.id === criterion.id ? picker.which : null;
    const message = errors[criterion.id];
    const nameInput = <TextInput accessibilityLabel={labels.criterionName} value={criterion.name}
      placeholder={labels.criterionName} placeholderTextColor={palette.textMuted} selectionColor={palette.accent}
      onChangeText={name => edit(criterion.id, { name })}
      style={[styles.nameInput, { color: palette.text }]} />;
    return <View key={criterion.id}>
      <View style={styles.nameRow}>
        {handle}
        {nameInput}
        {inline ? <>
          <NumberInput value={criterion.min} min={-1000} max={1000} label={uiMessage("%(value_1)s minimum", criterion.name || labels.criterionName)}
            palette={palette} width={64} onChange={next => edit(criterion.id, { min: next === '' ? '' : Number(next) })} />
          <Text style={[styles.rangeLabel, { color: palette.textMuted }]}>{labels.to}</Text>
          <NumberInput value={criterion.max} min={-1000} max={1000} label={uiMessage("%(value_1)s maximum", criterion.name || labels.criterionName)}
            palette={palette} width={64} onChange={next => edit(criterion.id, { max: next === '' ? '' : Number(next) })} />
          {actions(criterion)}
        </> : <>
          {pill(criterion, 'min')}
          <Text style={[styles.rangeLabel, { color: palette.textMuted }]}>{labels.to}</Text>
          {pill(criterion, 'max')}
          {actions(criterion)}
        </>}
      </View>
      {!inline && active ? <View style={styles.panel}>
        {renderWheel ? renderWheel({
          value: Number(criterion[active]), min: -1000, max: 1000, step: 1, label: boundLabel(criterion, active), palette,
          onChange: next => edit(criterion.id, { [active]: Number(next) }),
        }) : <NumberStepper value={criterion[active]} min={-1000} max={1000} step={1}
          label={boundLabel(criterion, active)} palette={palette}
          onChange={next => edit(criterion.id, { [active]: next === '' ? '' : Number(next) })} />}
      </View> : null}
      {message ? <Text accessibilityLiveRegion="polite" style={[styles.error, { color: palette.danger }]}>{message}</Text> : null}
    </View>;
  };

  return <RatingSheet renderSheet={renderSheet} open={open} palette={palette} onClose={onClose}
    onRequestClose={requestClose} dismissGuarded={dirty || Boolean(pendingAction)} closeLabel={labels.close}
    title={draft.id ? labels.editTitle : labels.newTitle} subtitle={labels.subtitle}
    primaryLabel={labels.save} primaryPendingLabel={labels.saving} onPrimary={save} primaryBusy={saving}
    primaryDisabled={Boolean(pendingAction)} cancelLabel={labels.cancel}
    danger={draft.id && onDelete ? <View style={styles.deleteBlock}>
      <RowGroup variant="inset" palette={palette}>
        <GroupedRow key="delete" label={labels.delete} tone="danger" palette={palette}
          onPress={pendingAction ? undefined : () => setConfirmDelete(true)} />
      </RowGroup>
      <Text style={[styles.hint, { color: palette.textMuted }]}>{labels.deleteHint}</Text>
      <ConfirmDialog visible={confirmDelete} title={labels.delete}
        message={labels.deleteMessage} confirmLabel={labels.delete} cancelLabel={labels.cancel}
        busy={deleting} palette={palette} onCancel={() => setConfirmDelete(false)}
        onConfirm={() => { if (!pendingAction) onDelete?.(); }} />
    </View> : null}>
    <ConfirmDialog systemAlert visible={discardOpen} title={labels.discardTitle}
      message={labels.discardMessage} confirmLabel={labels.discardConfirm} cancelLabel={labels.keepEditing}
      palette={palette} onCancel={() => setDiscardOpen(false)}
      onConfirm={() => { setDiscardOpen(false); onClose?.(); }} />
    <RowGroup variant="inset" palette={palette}>
      <GroupedTextRow key="name" label={labels.name} value={draft.name} placeholder={labels.namePlaceholder}
        error={errors.name} palette={palette} onChangeText={name => onChange({ ...draft, name })} />
    </RowGroup>
    {error ? <Text accessibilityRole="alert" style={[styles.error, { color: palette.danger, paddingHorizontal: 0 }]}>{error}</Text> : null}
    {errors.criteria ? <Text accessibilityLiveRegion="polite" style={[styles.error, { color: palette.danger, paddingHorizontal: 0 }]}>{errors.criteria}</Text> : null}
    {tiers.map(tier => <RowGroup variant="inset" key={tier.weight} palette={palette} title={`${labels.weight} ${tier.weight}`}>
      {tier.items.length ? <View key="items">
        <ReorderList items={tier.items} keyForItem={item => item.id} labelForItem={item => item.name || labels.criterionName}
          icon={actionIcons.grip} palette={palette} gap={0}
          onMove={(from, to) => onChange(moveInTier(draft, tier.weight, from, to))}
          renderItem={(item, index, handle) => <View>
            {index ? <View style={separatorStyle(palette)} /> : null}
            {criterionBlock(item, handle)}
          </View>} />
      </View> : null}
      {draft.criteria.length < MAX_CRITERIA ? <GroupedRow key="add" icon={actionIcons.plus} tone="accent"
        label={labels.addCriterion} palette={palette}
        onPress={() => onChange(addCriterion(draft, tier.weight))} /> : null}
    </RowGroup>)}
    {draft.tiers < MAX_TIERS ? <RowGroup variant="inset" palette={palette}>
      <GroupedRow key="tier" icon={actionIcons.plus} tone="accent" label={labels.addTier} palette={palette}
        onPress={() => onChange(addTier(draft))} />
    </RowGroup> : null}
  </RatingSheet>;
}

const styles = StyleSheet.create({
  nameRow: { flexDirection: 'row', alignItems: 'center', gap: 6, minHeight: 50 },
  nameInput: { flex: 1, width: 0, minWidth: 40, fontSize: 17, paddingVertical: 8 },
  iconButton: { width: 24, height: 28, alignItems: 'center', justifyContent: 'center' },
  rangeLabel: { fontSize: 14 },
  pill: { minWidth: 48 },
  pillText: { fontSize: 16 },
  panel: { alignItems: 'center', paddingBottom: 14 },
  error: { fontSize: 13, lineHeight: 18, paddingHorizontal: 16, paddingBottom: 10 },
  deleteBlock: { gap: 8 },
  hint: { fontSize: 13, lineHeight: 18, paddingHorizontal: 4 },
});
