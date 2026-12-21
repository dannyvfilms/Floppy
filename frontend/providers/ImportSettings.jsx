import { uiLabels, uiMessage, uiText } from '../ui/uiText';
import React, { useRef, useState } from 'react';
import { StyleSheet, Text, View, useColorScheme } from 'react-native';
import { Button } from '../ui/Button';
import { ComboField } from '../ui/controls/ComboField';
import { Tooltip } from '../ui/controls/Tooltip';
import { Chip } from '../settings/Chip';
import { GroupBody, GroupNote, GroupedSelectRow, GroupedTextRow, RowGroup } from '../ui/GroupedRows';
import { isLightTheme, toneText } from '../settings/statusTones';

const defaultPalette = {
  background: '#18181b',
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#52525b',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  accent: '#6366f1',
  accentStrong: '#4f46e5',
  success: '#10b981',
  warning: '#f59e0b',
  danger: '#ef4444',
  badgeBorder: '#52525b',
  badgeBackground: '#3f3f46',
  badgeText: '#d4d4d8',
  badgeHover: '#52525b',
  radius: 6,
};

const defaultButtonPalette = {
  primary: { background: '#4f46e5', pressed: '#4338ca', hovered: '#4338ca', text: '#ffffff', border: 'transparent' },
  surface: { background: '#3f3f46', pressed: '#52525b', hovered: '#52525b', text: '#fafafa', border: '#3f3f46' },
  'danger-solid': { background: '#dc2626', pressed: '#b91c1c', hovered: '#b91c1c', text: '#ffffff', border: 'transparent' },
  radius: 6,
};

const defaultLabels = uiLabels({
  preferences: 'Import preferences',
  editable: 'Editable',
  readOnly: 'Read-only',
  mode: 'Import Mode',
  override: 'Override mode',
  modeHelp: 'New items leaves existing entries unchanged. Overwrite replaces matching imported entries.',
  modeTitle: 'Import mode help',
  modeText: 'Choose whether the import adds history, a watchlist, or updates your collection.',
  overrideTitle: 'Override mode help',
  frequencyTitle: 'Import frequency help',
  clzModeHelp: 'CLZ imports owned copies and wishlist entries. It does not import reading or viewing history.',
  collectionWishlist: 'Collection and wishlist',
  wishlistItems: 'Wishlist items',
  wishlistTag: 'Tag for wishlist items',
  wishlistTagPlaceholder: 'Optional tag name',
  createTag: name => uiMessage("Create tag \"%(value_1)s\"", name),
  frequency: 'Import Frequency',
  time: 'Import Time',
  watchlistStatus: 'Watchlist status',
  watchlistTag: 'Watchlist tag',
  saving: 'Saving…',
  saved: 'Preferences saved',
  saveError: 'Could not save preferences. Try again.',
  retry: 'Retry',
  oneTime: 'One Time Import',
});

const modeOptions = [
  { value: 'history', label: uiText('History') },
  { value: 'watchlist', label: uiText('Watchlist') },
  { value: 'update_collection', label: uiText('Collection') },
];

const frequencyOptions = [
  { value: 'once', label: uiText('One Time Import') },
  { value: 'daily', label: uiText('Every Day') },
  { value: '2days', label: uiText('Every 2 Days') },
];

const overrideOptions = [
  { value: 'new', label: uiText('New Items Only') },
  { value: 'overwrite', label: uiText('Overwrite Existing') },
];

function statusPalette(colors, tone) {
  if (tone === 'success') return { ...colors, badgeBorder: colors.success, badgeBackground: 'rgba(16, 185, 129, 0.15)', badgeText: toneText(colors, 'success') };
  if (tone === 'warning') return { ...colors, badgeBorder: colors.warning, badgeBackground: 'rgba(245, 158, 11, 0.15)', badgeText: toneText(colors, 'warning') };
  if (tone === 'info') return { ...colors, badgeBorder: colors.accent, badgeBackground: 'rgba(99, 102, 241, 0.15)', badgeText: toneText(colors, 'info') };
  return { ...colors, badgeBackground: colors.surface };
}

function Select({ id, label, value, options, disabled, colors, onChange, after }) {
  return <GroupedSelectRow id={id} name={id} label={label} after={after} value={value} options={options}
    disabled={disabled} palette={colors} onChange={event => onChange(event.target.value)} />;
}

/** A select with an info trigger beside its label. */
function GuidedSelect({ helpLabel, helpText, ...select }) {
  return <Select {...select}
    after={helpText ? <Tooltip label={helpLabel || select.label} text={helpText} palette={select.colors} /> : null} />;
}

/**
 * Shared import-preference card with the browser auto-save contract expressed as
 * an async intent. The caller owns persistence and the server's authoritative
 * validation; this component only renders selected/disabled/saving/error states.
 */
export function ImportPreferencesCard({
  model,
  onValuesChange,
  onSave,
  palette = {},
  buttonPalette = {},
}) {
  const light = isLightTheme(palette, useColorScheme());
  const colors = { ...defaultPalette, ...palette, isLight: light };
  const buttons = { ...defaultButtonPalette, ...buttonPalette };
  const labels = { ...defaultLabels, ...(model.labels || {}) };
  const [values, setValues] = useState(() => ({ ...model.values }));
  const [saveState, setSaveState] = useState('');
  const version = useRef(0);

  function update(next) {
    setValues(next);
    onValuesChange?.(next);
  }

  function save(next) {
    update(next);
    if (!onSave) return;
    const revision = ++version.current;
    setSaveState('saving');
    Promise.resolve(onSave(next))
      .then(() => { if (revision === version.current) setSaveState('saved'); })
      .catch(() => { if (revision === version.current) setSaveState('error'); });
  }

  const editable = model.editable !== false;
  const clz = model.profile === 'clz';
  const history = clz || ['new', 'overwrite'].includes(values.mode);
  const fixed = model.fixed;
  const tone = fixed || !editable ? 'warning' : 'info';
  const badge = fixed || !editable ? labels.readOnly : labels.editable;

  const saveText = saveState === 'saving' ? labels.saving : saveState === 'saved' ? labels.saved
    : saveState === 'error' ? labels.saveError : '';
  const fixedRows = fixed ? [
    <Select key="mode" id="import-mode" label={labels.mode} value="fixed" options={[{ value: 'fixed', label: fixed.mode }]}
      disabled colors={colors} onChange={() => {}} />,
    <Select key="frequency" id="import-frequency" label={labels.frequency} value="fixed" options={[{ value: 'fixed', label: fixed.frequency }]}
      disabled colors={colors} onChange={() => {}} />,
    <GroupBody key="why">
      <Text style={[styles.copy, { color: colors.textMuted }]}>{fixed.explanation}</Text>
      {fixed.status ? <Text style={[styles.copy, { color: colors.textMuted }]}>{fixed.status}</Text> : null}
    </GroupBody>,
  ] : null;

  return <View style={styles.stack}>
    <RowGroup title={model.title || labels.preferences} palette={colors}
      accessory={<Chip label={badge} palette={statusPalette(colors, tone)} />}
      note={model.note || null}>
      {fixedRows}
      {fixed ? null : clz ? <GuidedSelect key="mode" id="import-mode" label={labels.mode} helpLabel={labels.modeTitle} helpText={labels.clzModeHelp}
        value="collection_wishlist" options={[{ value: 'collection_wishlist', label: labels.collectionWishlist }]}
        disabled colors={colors} onChange={() => {}} />
        : <Select key="mode" id="import-mode" label={labels.mode} value={history ? 'history' : values.mode}
          options={model.modeOptions || modeOptions} disabled={!editable} colors={colors}
          onChange={mode => save({ ...values, mode: mode === 'history' ? 'new' : mode })} />}
      {!fixed && history ? <GuidedSelect key="override" id="import-override" label={labels.override} helpLabel={labels.overrideTitle} helpText={labels.modeHelp}
        value={values.mode} options={model.overrideOptions || overrideOptions} disabled={!editable} colors={colors}
        onChange={mode => save({ ...values, mode })} /> : null}
      {!fixed && clz ? <Select key="wishlist" id="clz-wishlist-status" label={labels.wishlistItems} value={values.clzWishlistStatus}
        options={model.statuses || []} disabled={!editable} colors={colors}
        onChange={clzWishlistStatus => save({ ...values, clzWishlistStatus })} /> : null}
      {!fixed && clz ? <GroupBody key="wishlist-tag">
        <ComboField id="clz-wishlist-tag" label={labels.wishlistTag} value={values.clzWishlistTag || ''}
          options={model.tagNames || []} placeholder={labels.wishlistTagPlaceholder} maxLength={50}
          disabled={!editable} palette={colors} createLabel={labels.createTag}
          onChange={clzWishlistTag => update({ ...values, clzWishlistTag })}
          onCommit={clzWishlistTag => save({ ...values, clzWishlistTag })} />
      </GroupBody> : null}
      {!fixed && values.mode === 'watchlist' ? <Select key="watchlist-status" id="watchlist-status" label={labels.watchlistStatus} value={values.watchlistStatus}
        options={model.statuses || []} disabled={!editable} colors={colors}
        onChange={watchlistStatus => save({ ...values, watchlistStatus })} /> : null}
      {!fixed && values.mode === 'watchlist' ? <Select key="watchlist-tag" id="watchlist-tag" label={labels.watchlistTag} value={values.watchlistTag}
        options={model.tags || []} disabled={!editable} colors={colors}
        onChange={watchlistTag => save({ ...values, watchlistTag })} /> : null}
      {fixed ? null : model.fixedFrequency ? <GuidedSelect key="frequency" id="import-frequency" label={labels.frequency}
        helpLabel={labels.frequencyTitle} helpText={model.fixedFrequencyHelp}
        value="once" options={[{ value: 'once', label: labels.oneTime }]}
        disabled colors={colors} onChange={() => {}} />
        : <Select key="frequency" id="import-frequency" label={labels.frequency} value={values.frequency}
          options={model.frequencyOptions || frequencyOptions} disabled={!editable} colors={colors}
          onChange={frequency => save({ ...values, frequency })} />}
      {!fixed && !model.fixedFrequency && values.frequency !== 'once' && !model.hideTime ? <GroupedTextRow key="time" id="import-time"
        label={labels.time} value={values.time} editable={editable} palette={colors}
        onChangeText={time => save({ ...values, time })} /> : null}
    </RowGroup>
    {saveText ? <GroupNote tone={saveState === 'error' ? 'danger' : saveState === 'saved' ? 'success' : undefined} palette={colors}>{saveText}</GroupNote> : null}
    {saveState === 'error' ? <Button label={labels.retry} tone="surface" onPress={() => save(values)} palette={buttons} /> : null}
  </View>;
}

const styles = StyleSheet.create({
  stack: { gap: 12, minWidth: 0 },
  copy: { fontSize: 13, lineHeight: 19 },
});
