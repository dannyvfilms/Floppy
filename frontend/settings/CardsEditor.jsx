import React, { useEffect, useMemo, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { actionIcons } from '../ui/actionIcons';
import { FormSaveBar } from '../ui/FormSaveBar';
import {
  GroupColumns, GroupedRow, GroupedSelectRow, GroupedSwitchRow, GroupNote, RowDivider, RowGroup,
} from '../ui/GroupedRows';
import { Icon } from '../ui/Icon';
import { IconButton } from '../ui/IconButton';
import { ReorderList } from '../ui/ReorderList';
import { themePalette } from '../ui/themePalette';

const defaultPalette = themePalette([
  'background', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted',
  'accent', 'accentStrong', 'accentText', 'warning', 'danger',
]);

const defaultLabels = {
  mediaType: 'Media type',
  copyFrom: 'Copy from',
  choose: 'Choose',
  preview: 'Preview',
  lines: 'Lines',
  previewFailed: 'Preview unavailable',
  lineHelp: 'Tap the line to edit it.',
  linesHelp: 'Tap a line to edit it. Drag to reorder.',
  allLinesShow: 'Show lines',
  mixed: 'Custom',
  noLines: 'No lines',
  show: 'Show',
  always: 'Always',
  onHover: 'On hover',
  addLine: 'Add line',
  addProperty: 'Add property',
  remove: 'Remove',
  unmatched: 'Not on this type',
  titleGroup: 'Title',
  overflow: 'Overflow',
  ellipsis: 'Shorten',
  wrap: 'Wrap',
  clip: 'Clip',
  length: 'Length',
  oneLine: '1 line',
  twoLines: '2 lines',
  threeLines: '3 lines',
  allLines: 'All lines',
  hover: 'On hover',
  expandTitle: 'Expand',
  keepTitle: 'Stay the same',
  hoverLength: 'Hover length',
  rating: 'Rating',
  showRating: 'Show rating',
  showZeros: 'Show zero ratings',
  reset: 'Reset',
  useDefaults: 'Use defaults',
  removeLines: 'Remove all lines',
  everyType: 'All media types',
  touchActions: 'Actions on touch',
  touchActionsHelp: 'Desktop keeps them on hover.',
  availability: 'On your servers',
  availabilityHelp: 'Badge cards with the titles these servers hold. Turning on Plex or Jellyfin also adds what they hold to your Collection.',
  preferences: 'Title language and progress',
  save: 'Save',
  saving: 'Saving…',
  savedTitle: 'All changes saved',
  savedCopy: 'Your card layouts are up to date.',
  dirtyTitle: 'Unsaved changes',
  dirtyCopy: 'Save your card layouts to keep your changes.',
  savingTitle: 'Saving card layouts',
  savingCopy: 'Applying your card layouts…',
  errorTitle: 'Could not save card layouts',
  saveError: 'Check your settings and try again.',
  validationError: 'Some card settings need attention.',
  lineError: 'Each line needs one to three properties.',
  progressError: 'Progress must be on its own line.',
};

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

function clampTitleLines(value) {
  if (value === 'all') return 'all';
  const count = Number(value);
  if (!Number.isInteger(count)) return 1;
  return Math.min(3, Math.max(1, count));
}

function raiseHoverLines(hoverLines, lines) {
  if (lines === 'all') return 'all';
  if (hoverLines === 'all') return 'all';
  return hoverLines < lines ? lines : hoverLines;
}

function ensureTitle(profile) {
  if (!profile.options || typeof profile.options !== 'object') profile.options = {};
  if (!profile.options.rating) profile.options.rating = { hide_zero: false, show: true };
  if (profile.options.rating.show === undefined) profile.options.rating.show = true;
  const title = profile.options.title;
  if (!title || typeof title !== 'object') {
    profile.options.title = { overflow: 'ellipsis', lines: 1, hover: 'bleed', hover_lines: 3 };
    return;
  }
  if (!['ellipsis', 'wrap', 'clip'].includes(title.overflow)) title.overflow = 'ellipsis';
  if (!['bleed', 'stay'].includes(title.hover)) title.hover = 'bleed';
  title.lines = clampTitleLines(title.lines);
  title.hover_lines = raiseHoverLines(clampTitleLines(title.hover_lines), title.lines);
}

// Progress never shares a line. A line that is only progress stays where the viewer put it.
function isolateProgress(lines) {
  const next = [];
  let split = null;
  (lines || []).forEach(line => {
    const display = line.display || 'hover';
    const fields = (line.fields || []).filter(fieldId => fieldId !== 'progress');
    const progress = fields.length < (line.fields || []).length;
    if (fields.length) next.push({ fields, display });
    if (progress && fields.length) split = { fields: ['progress'], display };
    else if (progress) next.push({ fields: ['progress'], display });
  });
  return split ? [...next, split] : next;
}

function flatten(profile) {
  profile.fields = profile.lines.flatMap(line => line.fields);
  return profile;
}

function normalizeProfile(profile) {
  const next = clone(profile || {});
  if (!Array.isArray(next.lines)) {
    next.lines = (next.fields || []).map(fieldId => ({ fields: [fieldId], display: 'hover' }));
  }
  next.lines = isolateProgress(next.lines);
  ensureTitle(next);
  return flatten(next);
}

function sameValues(left, right) {
  return JSON.stringify(left) === JSON.stringify(right);
}

// One line of the card as one row: its properties, when it shows, and its own controls beneath it.
function LineRow({ line, handle, open, onToggle, fieldLabel, addOptions, copy, colors, disabled, renderPicker,
  onMode, onAdd, onRemove, onMoveField }) {
  const name = line.fields.map(fieldLabel).join(' · ');
  const mode = line.display === 'dormant' ? copy.always : copy.onHover;
  return <View>
    <View style={styles.lineRow}>
      {handle}
      <View style={styles.lineBody}>
        <GroupedRow label={name} expanded={open} onPress={onToggle} palette={colors} accessibilityLabel={`${name}, ${mode}`}>
          <View style={styles.lineEnd}>
            <Text style={[styles.lineMode, { color: colors.textSecondary }]}>{mode}</Text>
            <View style={open ? styles.turned : undefined}>
              <Icon spec={actionIcons.chevronDown} size={16} color={colors.textMuted} />
            </View>
          </View>
        </GroupedRow>
      </View>
    </View>
    {open ? <View style={styles.lineControls}>
      <GroupedSelectRow label={copy.show} palette={colors} disabled={disabled} renderPicker={renderPicker} popover
        options={[{ value: 'dormant', label: copy.always }, { value: 'hover', label: copy.onHover }]}
        value={line.display || 'hover'} onChange={event => onMode(event.target.value)} />
      <ReorderList items={line.fields} keyForItem={fieldId => fieldId} labelForItem={fieldLabel} gap={0}
        icon={line.fields.length > 1 ? actionIcons.grip : null} palette={colors} disabled={disabled} onMove={onMoveField}
        renderItem={(fieldId, _index, fieldHandle) => <View style={styles.lineRow}>
          {fieldHandle}
          <View style={styles.lineBody}>
            <GroupedRow label={fieldLabel(fieldId)} palette={colors}
              accessory={<IconButton icon={actionIcons.x} label={`${copy.remove} ${fieldLabel(fieldId)}`} size={32}
                disabled={disabled} onPress={() => onRemove(fieldId)}
                palette={{ ...colors, surface: 'transparent', surfaceHover: colors.surfaceStrong, text: colors.textMuted }} />} />
          </View>
        </View>} />
      {addOptions.length ? <GroupedSelectRow label={copy.addProperty} placeholder={copy.choose} options={addOptions} value="" popover
        disabled={disabled} palette={colors} renderPicker={renderPicker} onChange={event => onAdd(event.target.value)} /> : null}
    </View> : null}
  </View>;
}

/**
 * Shared per-media-type card layout editor: the card on one side, its settings as grouped rows on the
 * other. The caller owns the saved profiles, the touch behaviour, the preview card and persistence.
 */
export function CardsEditor({
  catalog = [],
  saved = {},
  initialSaved,
  initialTouchActions = false,
  active,
  touchActions = false,
  availabilityProviders = [], // connected servers, [{ key, label }]
  availability = [], // the keys shown as badges
  initialAvailability,
  onChange,
  onSave,
  validate,
  labels,
  palette = {},
  disabled = false,
  renderPreview,
  renderPicker, // iOS supplies the system menu
  onTypeChange, // web keeps one address per media type
  preferencesLink, // { onPress } or { linkProps: { href } }
  SaveBar = FormSaveBar,
}) {
  const copy = { ...defaultLabels, ...labels };
  const colors = { ...defaultPalette, ...palette };
  const typeIds = catalog.map(entry => entry.id);
  const [currentType, setCurrentType] = useState(typeIds.includes(active) ? active : (typeIds[0] || 'movie'));
  const [openLine, setOpenLine] = useState(null);
  const [narrow, setNarrow] = useState(false);
  const [unmatched, setUnmatched] = useState({});
  const [saving, setSaving] = useState(false);
  const [localErrors, setLocalErrors] = useState({});
  const [localError, setLocalError] = useState('');
  const values = { saved, touchActions: Boolean(touchActions), availability };
  const serialized = useMemo(() => JSON.stringify(values), [saved, touchActions, availability]);
  const baseline = { saved: initialSaved || saved, touchActions: Boolean(initialTouchActions), availability: initialAvailability || availability };
  const dirty = useMemo(() => !sameValues(values, baseline), [saved, touchActions, availability, initialSaved, initialTouchActions, initialAvailability]);
  const current = catalog.find(entry => entry.id === currentType) || catalog[0];
  const profile = useMemo(() => normalizeProfile(saved[currentType] || initialSaved?.[currentType] || { lines: [] }), [saved, initialSaved, currentType]);

  useEffect(() => {
    setLocalError('');
    setLocalErrors({});
  }, [serialized]);

  // The Back button changes the address, and the address names the type.
  useEffect(() => {
    if (typeIds.includes(active)) showType(active);
  }, [active]);

  function showType(type) {
    setCurrentType(type);
    setOpenLine(null);
  }

  function update(nextSaved, nextTouch = touchActions, nextAvailability = availability) {
    onChange?.({ saved: nextSaved, touchActions: Boolean(nextTouch), availability: nextAvailability });
  }

  function setProfile(nextProfile) {
    const nextSaved = { ...saved, [currentType]: flatten(nextProfile) };
    update(nextSaved);
  }

  function currentProfileBase() {
    return normalizeProfile(saved[currentType] || initialSaved?.[currentType] || { lines: [] });
  }

  function fieldLabel(fieldId) {
    return current?.fields?.find(field => field.id === fieldId)?.label || fieldId;
  }

  function allowedField(fieldId) {
    return (current?.fields || []).some(field => field.id === fieldId);
  }

  function usedFields(nextProfile) {
    const used = new Set();
    (nextProfile.lines || []).forEach(line => line.fields.forEach(fieldId => used.add(fieldId)));
    return used;
  }

  function poolFields() {
    const used = usedFields(profile);
    return (current?.fields || []).filter(field => !used.has(field.id));
  }

  function copySources() {
    const families = [['tv', 'season', 'episode'], ['book', 'comic', 'manga']];
    const family = families.find(group => group.includes(currentType)) || [];
    return catalog
      .filter(entry => entry.id !== currentType)
      .sort((left, right) => {
        const leftRank = family.indexOf(left.id);
        const rightRank = family.indexOf(right.id);
        const leftOrder = leftRank === -1 ? family.length : leftRank;
        const rightOrder = rightRank === -1 ? family.length : rightRank;
        if (leftOrder !== rightOrder) return leftOrder - rightOrder;
        return String(left.label).localeCompare(String(right.label));
      });
  }

  function writeLines(lines) {
    const next = currentProfileBase();
    next.lines = isolateProgress(lines);
    setProfile(next);
  }

  function addField(fieldId, lineIndex = null) {
    if (!fieldId || !allowedField(fieldId)) return;
    if (fieldId === 'progress') {
      placeProgress(null);
      return;
    }
    const next = currentProfileBase();
    if (lineIndex !== null) {
      const line = next.lines[lineIndex];
      if (!line || line.fields.length >= 3 || line.fields.includes('progress') || line.fields.includes(fieldId)) return;
      line.fields = [...line.fields, fieldId];
    } else {
      next.lines.push({ fields: [fieldId], display: 'hover' });
    }
    setProfile(next);
  }

  function placeProgress(fromLineIndex) {
    const next = currentProfileBase();
    let display = 'hover';
    if (fromLineIndex !== null) {
      const fromLine = next.lines[fromLineIndex];
      if (!fromLine) return;
      display = fromLine.display || 'hover';
      fromLine.fields = fromLine.fields.filter(fieldId => fieldId !== 'progress');
    }
    next.lines = next.lines.filter(line => line.fields.length > 0);
    if (!next.lines.some(line => line.fields.length === 1 && line.fields[0] === 'progress')) {
      next.lines.push({ fields: ['progress'], display });
    }
    setProfile(next);
  }

  function removeField(lineIndex, fieldId) {
    const next = currentProfileBase();
    const line = next.lines[lineIndex];
    if (!line) return;
    line.fields = line.fields.filter(id => id !== fieldId);
    if (!line.fields.length) setOpenLine(null);
    next.lines = next.lines.filter(entry => entry.fields.length > 0);
    setProfile(next);
  }

  function moveField(lineIndex, from, to) {
    const next = currentProfileBase();
    const fields = next.lines[lineIndex].fields;
    fields.splice(to, 0, ...fields.splice(from, 1));
    setProfile(next);
  }

  function reorderLine(from, to) {
    const next = currentProfileBase();
    next.lines.splice(to, 0, ...next.lines.splice(from, 1));
    setOpenLine(null);
    setProfile(next);
  }

  function setLineMode(index, mode) {
    const next = currentProfileBase();
    if (next.lines[index]) next.lines[index].display = mode;
    setProfile(next);
  }

  function setAllLinesMode(mode) {
    const next = currentProfileBase();
    next.lines = next.lines.map(line => ({ ...line, display: mode }));
    setProfile(next);
  }

  function setOption(group, key, value) {
    const next = currentProfileBase();
    ensureTitle(next);
    next.options[group][key] = value;
    setProfile(next);
  }

  function setTitleLines(key, value) {
    const next = currentProfileBase();
    ensureTitle(next);
    next.options.title[key] = clampTitleLines(value);
    next.options.title.hover_lines = raiseHoverLines(next.options.title.hover_lines, next.options.title.lines);
    setProfile(next);
  }

  function setTitleHover(value) {
    const next = currentProfileBase();
    ensureTitle(next);
    next.options.title.hover = value;
    next.options.title.hover_lines = raiseHoverLines(next.options.title.hover_lines, next.options.title.lines);
    setProfile(next);
  }

  function titleLineVisible(count) {
    const lines = profile.options?.title?.lines || 1;
    if (count === 'all') return true;
    return lines !== 'all' && Number(count) >= lines;
  }

  function removeLines() {
    setOpenLine(null);
    setUnmatched(current => ({ ...current, [currentType]: [] }));
    writeLines([]);
  }

  function useDefaults() {
    const base = current?.default;
    if (!base) return;
    setOpenLine(null);
    setUnmatched(current => ({ ...current, [currentType]: [] }));
    const nextSaved = { ...saved, [currentType]: normalizeProfile(base) };
    update(nextSaved);
  }

  function copyFrom(sourceId) {
    if (!sourceId || sourceId === currentType) return;
    const source = normalizeProfile(saved[sourceId] || {});
    const allowed = new Set((current?.fields || []).map(field => field.id));
    const labelsById = new Map((catalog.find(entry => entry.id === sourceId)?.fields || []).map(field => [field.id, field.label]));
    const lines = [];
    const extras = [];
    const seen = new Set();
    source.lines.forEach(line => {
      const fields = [];
      line.fields.forEach(fieldId => {
        if (seen.has(fieldId)) return;
        seen.add(fieldId);
        if (allowed.has(fieldId)) fields.push(fieldId);
        else extras.push({ id: fieldId, label: labelsById.get(fieldId) || fieldId });
      });
      if (fields.length) lines.push({ fields, display: line.display || 'hover' });
    });
    const next = currentProfileBase();
    next.lines = isolateProgress(lines);
    if (source.options?.title) next.options.title = clone(source.options.title);
    if (source.options?.rating) next.options.rating = clone(source.options.rating);
    ensureTitle(next);
    setOpenLine(null);
    setUnmatched(current => ({ ...current, [currentType]: extras }));
    setProfile(next);
  }

  function validateValues(nextSaved = saved) {
    if (validate) return validate({ saved: nextSaved, touchActions }) || {};
    const problems = {};
    Object.entries(nextSaved).forEach(([typeId, entry]) => {
      if (!typeIds.includes(typeId)) return;
      (entry.lines || []).forEach(line => {
        if (!line.fields || line.fields.length < 1 || line.fields.length > 3) problems.lines = copy.lineError;
        if (line.fields?.includes('progress') && line.fields.length > 1) problems.lines = copy.progressError;
      });
    });
    return problems;
  }

  async function save() {
    if (saving || disabled) return;
    const normalized = {};
    catalog.forEach(entry => {
      normalized[entry.id] = normalizeProfile(saved[entry.id] || initialSaved?.[entry.id] || { lines: [] });
    });
    const problems = validateValues(normalized);
    if (Object.keys(problems).length) {
      setLocalErrors(problems);
      setLocalError(copy.validationError);
      return;
    }
    setLocalErrors({});
    setLocalError('');
    setSaving(true);
    try {
      await onSave?.({ values: { saved: normalized, touchActions: Boolean(touchActions), availability }, payload: { version: 1, types: normalized } });
    } catch (reason) {
      setLocalError(reason?.message || copy.saveError);
    } finally {
      setSaving(false);
    }
  }

  const choice = (value, label) => ({ value, label });
  const lengths = [choice('1', copy.oneLine), choice('2', copy.twoLines), choice('3', copy.threeLines), choice('all', copy.allLines)];
  const { title, rating } = profile.options;
  const available = poolFields().map(field => choice(field.id, field.label));
  const lineFields = available.filter(option => option.value !== 'progress');
  const extras = unmatched[currentType] || [];
  const modes = new Set(profile.lines.map(line => line.display || 'hover'));
  const rated = (current?.fields || []).some(field => field.id === 'rating');
  const select = { palette: colors, disabled, renderPicker, popover: true };
  const group = { palette: colors, headingLevel: 3 };

  return <View style={styles.form}>
    <View style={[styles.columns, narrow && styles.stacked]} onLayout={event => setNarrow(event.nativeEvent.layout.width < 540)}>
      {renderPreview ? <View accessibilityLabel={copy.preview} style={styles.preview}>
        {renderPreview({ type: currentType, saved, palette: colors, labels: copy })}
      </View> : null}
      <View style={[styles.settings, narrow && styles.settingsStacked]}>
        <RowGroup {...group}>
          <GroupedSelectRow key="type" {...select} label={copy.mediaType} value={currentType}
            options={catalog.map(entry => choice(entry.id, entry.label))}
            onChange={event => { showType(event.target.value); onTypeChange?.(event.target.value); }} />
          <GroupedSelectRow key="copy" {...select} label={copy.copyFrom} placeholder={copy.choose} value=""
            options={copySources().map(entry => choice(entry.id, entry.label))}
            onChange={event => copyFrom(event.target.value)} />
        </RowGroup>
        <RowGroup {...group} title={copy.lines} note={profile.lines.length > 1 ? copy.linesHelp : profile.lines.length ? copy.lineHelp : undefined}>
          {profile.lines.length > 1 ? <GroupedSelectRow key="all" {...select} label={copy.allLinesShow}
            value={modes.size > 1 ? 'mixed' : [...modes][0]}
            options={[...(modes.size > 1 ? [choice('mixed', copy.mixed)] : []), choice('dormant', copy.always), choice('hover', copy.onHover)]}
            onChange={event => { if (event.target.value !== 'mixed') setAllLinesMode(event.target.value); }} /> : null}
          {profile.lines.length ? <View key="lines">
            <ReorderList items={profile.lines} keyForItem={line => line.fields.join()} labelForItem={line => line.fields.map(fieldLabel).join(' · ')}
              icon={profile.lines.length > 1 ? actionIcons.grip : null} palette={colors} gap={0} disabled={disabled} onMove={reorderLine}
              renderItem={(line, index, handle) => <View>
                {index ? <RowDivider palette={colors} /> : null}
                <LineRow line={line} handle={handle} open={openLine === index} copy={copy} colors={colors} disabled={disabled}
                  renderPicker={renderPicker} fieldLabel={fieldLabel}
                  addOptions={line.fields.length < 3 && !line.fields.includes('progress') ? lineFields : []}
                  onToggle={() => setOpenLine(openLine === index ? null : index)}
                  onMode={mode => setLineMode(index, mode)} onAdd={fieldId => addField(fieldId, index)}
                  onRemove={fieldId => removeField(index, fieldId)} onMoveField={(from, to) => moveField(index, from, to)} />
              </View>} />
          </View> : <GroupedRow key="none" label={copy.noLines} palette={colors} />}
          {available.length ? <GroupedSelectRow key="add" {...select} label={copy.addLine} placeholder={copy.choose} value=""
            options={available} onChange={event => addField(event.target.value)} /> : null}
        </RowGroup>
        {extras.length ? <GroupNote palette={colors}>{`${copy.unmatched}: ${extras.map(field => field.label).join(', ')}`}</GroupNote> : null}
        {localErrors.lines ? <GroupNote tone="danger" palette={colors}>{localErrors.lines}</GroupNote> : null}
      </View>
    </View>

    <GroupColumns>
      <RowGroup {...group} title={copy.titleGroup}>
        <GroupedSelectRow key="overflow" {...select} label={copy.overflow} value={title.overflow}
          options={[choice('ellipsis', copy.ellipsis), choice('wrap', copy.wrap), choice('clip', copy.clip)]}
          onChange={event => setOption('title', 'overflow', event.target.value)} />
        <GroupedSelectRow key="length" {...select} label={copy.length} value={String(title.lines)} options={lengths}
          onChange={event => setTitleLines('lines', event.target.value)} />
        <GroupedSelectRow key="hover" {...select} label={copy.hover} value={title.hover}
          options={[choice('bleed', copy.expandTitle), choice('stay', copy.keepTitle)]}
          onChange={event => setTitleHover(event.target.value)} />
        {title.hover === 'bleed' ? <GroupedSelectRow key="hoverLength" {...select} label={copy.hoverLength} value={String(title.hover_lines)}
          options={lengths.filter(option => titleLineVisible(option.value))}
          onChange={event => setTitleLines('hover_lines', event.target.value)} /> : null}
      </RowGroup>
      <View style={styles.stack}>
        {rated ? <RowGroup {...group} title={copy.rating}>
          <GroupedSwitchRow key="show" label={copy.showRating} value={rating.show !== false} disabled={disabled} palette={colors}
            onValueChange={value => setOption('rating', 'show', value)} />
          <GroupedSwitchRow key="zero" label={copy.showZeros} value={rating.show !== false && !rating.hide_zero}
            disabled={disabled || rating.show === false} palette={colors}
            onValueChange={value => setOption('rating', 'hide_zero', !value)} />
        </RowGroup> : null}
        <RowGroup key="reset" {...group} title={copy.reset}>
          <GroupedRow key="defaults" label={copy.useDefaults} tone="accent" disabled={disabled} palette={colors} onPress={useDefaults} />
          <GroupedRow key="remove" label={copy.removeLines} tone="danger" disabled={disabled || !profile.lines.length} palette={colors}
            onPress={removeLines} />
        </RowGroup>
      </View>
    </GroupColumns>
    <RowGroup key="every" {...group} title={copy.everyType}>
      <GroupedSwitchRow key="touch" label={copy.touchActions} help={copy.touchActionsHelp} value={!touchActions} disabled={disabled}
        palette={colors} onValueChange={value => update(saved, !value)} />
      {preferencesLink ? <GroupedRow key="preferences" label={copy.preferences} chevron palette={colors} {...preferencesLink} /> : null}
    </RowGroup>

    {availabilityProviders.length ? <RowGroup key="availability" {...group} title={copy.availability} note={copy.availabilityHelp}>
      {availabilityProviders.map(provider => <GroupedSwitchRow key={provider.key} label={provider.label}
        value={availability.includes(provider.key)} disabled={disabled} palette={colors}
        onValueChange={on => update(saved, touchActions, availabilityProviders.map(item => item.key)
          .filter(key => (key === provider.key ? on : availability.includes(key))))} />)}
    </RowGroup> : null}

    <SaveBar dirty={dirty} saving={saving} disabled={disabled} error={localError} onSave={save}
      saveLabel={copy.save} labels={copy} palette={colors} />
  </View>;
}

const styles = StyleSheet.create({
  form: { gap: 24, minWidth: 0, width: '100%', maxWidth: 960 },
  // The preview sits beside the rows while both fit, and above them on a phone.
  columns: { flexDirection: 'row', flexWrap: 'wrap', justifyContent: 'center', gap: 24 },
  // Native does not wrap a growing column, so the measured width stacks them on every platform.
  stacked: { flexDirection: 'column', flexWrap: 'nowrap', alignItems: 'center' },
  settingsStacked: { flexGrow: 0, flexBasis: 'auto', width: '100%' },
  preview: { width: 176 },
  settings: { flexGrow: 1, flexShrink: 1, flexBasis: 340, minWidth: 0, maxWidth: 720, gap: 24 },
  stack: { gap: 24 },
  lineRow: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  lineBody: { flex: 1, minWidth: 0 },
  lineEnd: { flexDirection: 'row', alignItems: 'center', gap: 8, flexShrink: 0 },
  lineMode: { fontSize: 15 },
  turned: { transform: [{ rotate: '180deg' }] },
  lineControls: { paddingLeft: 26 },
});
