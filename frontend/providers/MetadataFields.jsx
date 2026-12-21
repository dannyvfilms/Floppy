import { uiCount, uiLabels, uiText } from '../ui/uiText';
import React, { useState } from 'react';
import { Image, Pressable, StyleSheet, Text, View } from 'react-native';
import { actionIcons } from '../ui/actionIcons';
import { Button } from '../ui/Button';
import { DisclosureRow, RowGroup, GroupedRow, GroupedSelectRow, GroupedTextRow } from '../ui/GroupedRows';
import { SelectField } from '../ui/SelectField';
import { ProviderSettingsFormView } from './ProviderSettingsFormView';

import {
  METADATA_CATALOGS as CATALOGS,
  METADATA_FIELDS as FIELDS,
  METADATA_PROVIDERS as PROVIDERS,
  METADATA_RATING_PROVIDERS as RATING_PROVIDERS,
} from '../ui/floppyIdentity';

const FIELD_OPTIONS = Object.entries(FIELDS).map(([value, label]) => ({ value, label }));
const RANKS = [
  uiText('First provider'), uiText('Second provider'), uiText('Third provider'),
].slice(0, CATALOGS.length);
const ORIGIN_LABELS = uiLabels({
  manual: 'Your override', shared: 'Shared value', unknown: 'Source unknown', unavailable: 'Unavailable',
});

export function Disclosure({ label, open, onPress, colors, style, textStyle }) {
  return <Pressable role="button" aria-expanded={open} accessibilityState={{ expanded: open }} onPress={onPress}
    style={[styles.disclosure, style]}>
    <Text style={textStyle || [styles.heading, { color: colors.textSecondary }]}>{label} {open ? '▴' : '▾'}</Text>
  </Pressable>;
}

export function MetadataFieldPreferences({ colors, buttons, load, save }) {
  const [open, setOpen] = useState(false);
  const [preferences, setPreferences] = useState(null);
  const [target, setTarget] = useState('default');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  async function toggle() {
    setOpen(!open);
    if (open || preferences) return;
    setError('');
    try { setPreferences(await load()); } catch (cause) { setError(cause.message || uiText('Could not load preferences.')); }
  }
  async function apply(update) {
    setNotice('');
    setError('');
    const next = await save(update);
    setPreferences(current => {
      if ('default_order' in update) return { ...current, default_order: next.default_order };
      if (update.field_orders) {
        const fieldOrders = { ...current.field_orders };
        for (const field of Object.keys(update.field_orders)) {
          if (next.field_orders[field]) fieldOrders[field] = next.field_orders[field];
          else delete fieldOrders[field];
        }
        return { ...current, field_orders: fieldOrders };
      }
      const ratingVisibility = { ...current.rating_visibility };
      for (const provider of Object.keys(update.rating_visibility)) {
        ratingVisibility[provider] = next.rating_visibility[provider];
      }
      return { ...current, rating_visibility: ratingVisibility };
    });
    setNotice(uiText('Preferences saved.'));
  }
  const order = (target === 'default' ? preferences?.default_order : preferences?.field_orders?.[target]) || [];
  const options = [{ value: '', label: uiText('None') }, ...CATALOGS.map(value => ({ value, label: PROVIDERS[value] }))];
  const orderForm = {
    id: `field-order-${target}`, submit: uiText('Save provider order'),
    intro: target === 'default' ? uiText('Floppy tries these providers in order.') : uiText('Leave all positions empty to use your default order.'),
    fields: RANKS.map((label, index) => ({ name: String(index), type: 'select', label, options, value: order[index] || '' })),
  };
  const ratingsForm = {
    id: 'rating-visibility', title: uiText('Provider ratings'), submit: uiText('Save rating visibility'),
    fields: RATING_PROVIDERS.map(name => ({ name, label: PROVIDERS[name], type: 'toggle', value: preferences?.rating_visibility?.[name] !== false })),
  };
  return <View style={styles.section}>
    <RowGroup palette={colors}>
      <DisclosureRow label={uiText("Metadata field preferences")} open={open} onPress={toggle} palette={colors} />
    </RowGroup>
    {open ? <View style={styles.section}>
      {!preferences && !error ? <Text style={{ color: colors.textSecondary }}>{uiText("Loading preferences…")}</Text> : null}
      {preferences ? <>
        <SelectField id="metadata-order-field" label={uiText("Provider order for")} value={target}
          options={[{ value: 'default', label: uiText('Default order') }, ...FIELD_OPTIONS]} palette={colors}
          onChange={event => { setTarget(event.target.value); setError(''); setNotice(''); }} />
        <ProviderSettingsFormView key={`${target}/${order.join('/')}`} form={orderForm} palette={colors} buttonPalette={buttons}
          onSubmitError={cause => setError(cause.message)} onSubmit={async ({ values }) => {
            const ordered = RANKS.map((_, index) => values[index]).filter(Boolean);
            if (new Set(ordered).size !== ordered.length) throw new Error(uiText('Choose each provider only once.'));
            await apply(target === 'default' ? { default_order: ordered } : { field_orders: { [target]: ordered } });
          }} />
        <ProviderSettingsFormView form={ratingsForm} palette={colors} buttonPalette={buttons}
          onSubmitError={cause => setError(cause.message)} onSubmit={async ({ values }) => {
            const visibility = Object.fromEntries(RATING_PROVIDERS.filter(name =>
              Boolean(values[name]) !== (preferences.rating_visibility?.[name] !== false)
            ).map(name => [name, Boolean(values[name])]));
            await apply({ rating_visibility: visibility });
          }} />
      </> : null}
      {error ? <Text role="alert" style={{ color: colors.danger }}>{error}</Text> : null}
      {notice ? <Text accessibilityLiveRegion="polite" style={{ color: colors.text }}>{notice}</Text> : null}
    </View> : null}
  </View>;
}

function originLabel(selection, key, kind) {
  const origin = ORIGIN_LABELS[selection.origin] || PROVIDERS[selection.provider] || selection.provider || ORIGIN_LABELS.unknown;
  const source = selection.source_kind === 'show' && kind !== 'show' && ['backdrop', 'logo', 'episode_thumbnail', 'poster'].includes(key) ? uiText('Show artwork') : '';
  return [origin, selection.language, source].filter(Boolean).join(' · ');
}

function FieldOverride({ field, selection, archived, colors, buttons, onSave }) {
  const [value, setValue] = useState(selection?.value == null ? '' : String(selection.value));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  async function submit(clear) {
    setBusy(true); setError(''); setNotice('');
    try { await onSave(field, clear ? null : value); setNotice(clear ? uiText('Override cleared.') : uiText('Override saved.')); }
    catch (cause) { setError(cause.message || uiText('Could not save this field.')); }
    finally { setBusy(false); }
  }
  return <View style={styles.section}>
    {!archived ? <><GroupedTextRow label={uiText("Your value")} value={value} onChangeText={setValue} palette={colors}
      multiline={field === 'description'} maxLength={field === 'description' ? 50000 : 2000}
      placeholder={field === 'release_date' ? uiText('YYYY-MM-DD') : undefined} />
    <Text style={{ color: colors.textSecondary }}>{uiText("Save an empty value to leave this field blank.")}</Text>
    </> : null}
    <View style={styles.actions}>
      {!archived ? <Button label={uiText("Save override")} disabled={busy} onPress={() => submit(false)} palette={buttons} /> : null}
      {selection?.origin === 'manual' ? <Button label={archived ? uiText('Clear override') : uiText('Use provider value')} tone="surface"
        disabled={busy} onPress={() => submit(true)} palette={buttons} /> : null}
    </View>
    {error ? <Text role="alert" style={{ color: colors.danger }}>{error}</Text> : null}
    {notice ? <Text accessibilityLiveRegion="polite" style={{ color: colors.text }}>{notice}</Text> : null}
  </View>;
}

export function MetadataFieldDetails({ model, colors, buttons, onSave, variant = 'native' }) {
  const [open, setOpen] = useState(false);
  const [requestedField, setField] = useState('title');
  const fields = model.field_selection || {};
  const archived = model.metadata_archived === true;
  const applicableFields = FIELD_OPTIONS.filter(({ value }) =>
    value !== 'episode_thumbnail' || model.floppy_kind === 'episode');
  const editableFields = applicableFields.filter(({ value }) =>
    !archived || fields[value]?.origin === 'manual');
  const field = editableFields.some(row => row.value === requestedField) ? requestedField : editableFields[0]?.value;
  const ratings = Object.entries(model.provider_ratings || {});
  const canEdit = Boolean(field && model.metadata_field_url_template && onSave);
  if (!Object.keys(fields).length && !ratings.length && !canEdit) return null;
  return <RowGroup palette={colors} variant={variant}>
    <DisclosureRow icon={actionIcons.list} label={uiText("Metadata fields")} open={open}
      onPress={() => setOpen(!open)} palette={colors}>
      {applicableFields.filter(row => fields[row.value]).map(({ value: key, label }) => {
        const selected = fields[key];
        const blank = selected.origin === 'manual' && selected.value === '';
        const value = !blank && ['title', 'description', 'release_date'].includes(key) ? selected.value : null;
        const inheritedBackdrop = key === 'backdrop' && model.floppy_kind !== 'show' && selected.source_kind === 'show';
        const selectedPoster = key === 'poster' && model.metadata_active_fields?.includes(key)
          && ['provider', 'shared', 'manual'].includes(selected.origin);
        const image = selected.image_url || selected.value;
        return <View key={key} style={styles.field}>
          <GroupedRow label={label} multiline palette={colors}
            value={`${originLabel(selected, key, model.floppy_kind)}${blank ? uiText(' · Intentionally blank') : ''}`} />
          {value ? <Text numberOfLines={3} style={{ color: colors.textMuted }}>{String(value)}</Text> : null}
          {(inheritedBackdrop || selectedPoster) && selected.value && /^(?:https?:\/\/|\/(?!\/))/i.test(image)
            ? <Image source={{ uri: image }} accessibilityLabel={inheritedBackdrop ? uiText('Show backdrop') : uiText('Selected poster')}
              resizeMode="cover" style={inheritedBackdrop ? styles.backdrop : styles.poster} /> : null}
        </View>;
      })}
      {ratings.length ? <View style={styles.field}>
        <Text role="heading" aria-level={3} style={[styles.label, { color: colors.text }]}>{uiText("Provider ratings")}</Text>
        {ratings.map(([provider, rating]) => <Text key={provider} style={{ color: colors.textSecondary }}>
          {PROVIDERS[provider] || provider} · {rating.score}/{rating.scale} · {rating.vote_count == null
            ? uiText('Vote count unavailable') : uiCount('%(count)s vote', '%(count)s votes', rating.vote_count)}
        </Text>)}
      </View> : null}
      {canEdit ? <>
        <GroupedSelectRow label={uiText("Field to edit")} value={field} options={editableFields} filter popover
          palette={colors} onChange={event => setField(event.target.value)} />
        <FieldOverride key={`${field}:${fields[field]?.origin}:${fields[field]?.value}`}
          field={field} selection={fields[field]} archived={archived} colors={colors} buttons={buttons} onSave={onSave} />
      </> : null}
    </DisclosureRow>
  </RowGroup>;
}

const styles = StyleSheet.create({
  section: { gap: 12, minWidth: 0 },
  field: { gap: 4, minWidth: 0 },
  disclosure: { alignSelf: 'flex-start', justifyContent: 'center', minHeight: 36 },
  heading: { fontSize: 14, fontWeight: '600' },
  label: { fontSize: 15, fontWeight: '600' },
  backdrop: { width: '100%', maxWidth: 400, aspectRatio: 16 / 9, borderRadius: 6 },
  poster: { width: 112, aspectRatio: 2 / 3, borderRadius: 6 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
});
