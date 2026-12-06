import React, { useState } from 'react';
import { Image, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { Button } from '../ui/Button';
import { SelectField } from '../ui/SelectField';
import { TextField } from '../ui/TextField';
import { ProviderSettingsFormView } from './ProviderSettingsFormView';

import {
  METADATA_CATALOGS as CATALOGS,
  METADATA_FIELDS as FIELDS,
  METADATA_PROVIDERS as PROVIDERS,
  METADATA_RATING_PROVIDERS as RATING_PROVIDERS,
} from '../ui/floppyIdentity';

const FIELD_OPTIONS = Object.entries(FIELDS).map(([value, label]) => ({ value, label }));
const RANKS = ['First', 'Second', 'Third'].slice(0, CATALOGS.length);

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
    try { setPreferences(await load()); } catch (cause) { setError(cause.message || 'Could not load preferences.'); }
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
    setNotice('Preferences saved.');
  }
  const order = (target === 'default' ? preferences?.default_order : preferences?.field_orders?.[target]) || [];
  const options = [{ value: '', label: 'None' }, ...CATALOGS.map(value => ({ value, label: PROVIDERS[value] }))];
  const orderForm = {
    id: `field-order-${target}`, submit: 'Save provider order',
    intro: target === 'default' ? 'Floppy tries these providers in order.' : 'Leave all positions empty to use your default order.',
    fields: RANKS.map((label, index) => ({ name: String(index), type: 'select', label: `${label} provider`, options, value: order[index] || '' })),
  };
  const ratingsForm = {
    id: 'rating-visibility', title: 'Provider ratings', submit: 'Save rating visibility',
    fields: RATING_PROVIDERS.map(name => ({ name, label: PROVIDERS[name], type: 'toggle', value: preferences?.rating_visibility?.[name] !== false })),
  };
  return <View style={styles.section}>
    <Disclosure label="Metadata field preferences" open={open} onPress={toggle} colors={colors} />
    {open ? <View style={styles.section}>
      {!preferences && !error ? <Text style={{ color: colors.textSecondary }}>Loading preferences…</Text> : null}
      {preferences ? <>
        <SelectField id="metadata-order-field" label="Provider order for" value={target}
          options={[{ value: 'default', label: 'Default order' }, ...FIELD_OPTIONS]} palette={colors}
          onChange={event => { setTarget(event.target.value); setError(''); setNotice(''); }} />
        <ProviderSettingsFormView key={`${target}/${order.join('/')}`} form={orderForm} palette={colors} buttonPalette={buttons}
          onSubmitError={cause => setError(cause.message)} onSubmit={async ({ values }) => {
            const ordered = RANKS.map((_, index) => values[index]).filter(Boolean);
            if (new Set(ordered).size !== ordered.length) throw new Error('Choose each provider only once.');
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
  const names = { manual: 'Your override', shared: 'Shared value', unknown: 'Source unknown', unavailable: 'Unavailable' };
  const origin = names[selection.origin] || PROVIDERS[selection.provider] || selection.provider || 'Source unknown';
  const source = selection.source_kind === 'show' && kind !== 'show' && ['backdrop', 'logo', 'episode_thumbnail', 'poster'].includes(key) ? 'Show artwork' : '';
  return [origin, selection.language, source].filter(Boolean).join(' · ');
}

function FieldOverride({ field, selection, archived, colors, buttons, onSave }) {
  const [value, setValue] = useState(selection?.value == null ? '' : String(selection.value));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  async function submit(clear) {
    setBusy(true); setError(''); setNotice('');
    try { await onSave(field, clear ? null : value); setNotice(clear ? 'Override cleared.' : 'Override saved.'); }
    catch (cause) { setError(cause.message || 'Could not save this field.'); }
    finally { setBusy(false); }
  }
  return <View style={styles.section}>
    {!archived ? <>{field === 'description'
      ? <View style={styles.field}><Text style={{ color: colors.textSecondary }}>Your value</Text>
        <TextInput accessibilityLabel="Your value" multiline value={value} onChangeText={setValue} maxLength={50000}
          style={[styles.multiline, { color: colors.text, borderColor: colors.border, backgroundColor: colors.surface }]} />
      </View>
      : <TextField id="metadata-manual-value" label="Your value" value={value} onChangeText={setValue} palette={colors}
        maxLength={2000} help={field === 'release_date' ? 'YYYY-MM-DD' : undefined} />}
    <Text style={{ color: colors.textSecondary }}>Save an empty value to leave this field blank.</Text>
    </> : null}
    <View style={styles.actions}>
      {!archived ? <Button label="Save override" disabled={busy} onPress={() => submit(false)} palette={buttons} /> : null}
      {selection?.origin === 'manual' ? <Button label={archived ? 'Clear override' : 'Use provider value'} tone="surface"
        disabled={busy} onPress={() => submit(true)} palette={buttons} /> : null}
    </View>
    {error ? <Text role="alert" style={{ color: colors.danger }}>{error}</Text> : null}
    {notice ? <Text accessibilityLiveRegion="polite" style={{ color: colors.text }}>{notice}</Text> : null}
  </View>;
}

export function MetadataFieldDetails({ model, colors, buttons, onSave }) {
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
  return <View style={styles.section}>
    <Disclosure label="Metadata fields" open={open} onPress={() => setOpen(!open)} colors={colors} />
    {open ? <View style={[styles.panel, { borderColor: colors.border }]}>
      {applicableFields.filter(row => fields[row.value]).map(({ value: key, label }) => {
        const selected = fields[key];
        const blank = selected.origin === 'manual' && selected.value === '';
        const value = !blank && ['title', 'description', 'release_date'].includes(key) ? selected.value : null;
        const inheritedBackdrop = key === 'backdrop' && model.floppy_kind !== 'show' && selected.source_kind === 'show';
        const selectedPoster = key === 'poster' && model.metadata_active_fields?.includes(key)
          && ['provider', 'shared', 'manual'].includes(selected.origin);
        const image = selected.image_url || selected.value;
        return <View key={key} style={styles.field}>
          <Text style={[styles.label, { color: colors.text }]}>{label}</Text>
          {value ? <Text numberOfLines={3} style={{ color: colors.text }}>{String(value)}</Text> : null}
          <Text style={{ color: colors.textSecondary }}>{originLabel(selected, key, model.floppy_kind)}{blank ? ' · Intentionally blank' : ''}</Text>
          {(inheritedBackdrop || selectedPoster) && selected.value && /^(?:https?:\/\/|\/(?!\/))/i.test(image)
            ? <Image source={{ uri: image }} accessibilityLabel={inheritedBackdrop ? 'Show backdrop' : 'Selected poster'}
              resizeMode="cover" style={inheritedBackdrop ? styles.backdrop : styles.poster} /> : null}
        </View>;
      })}
      {ratings.length ? <View style={styles.field}>
        <Text role="heading" aria-level={3} style={[styles.label, { color: colors.text }]}>Provider ratings</Text>
        {ratings.map(([provider, rating]) => <Text key={provider} style={{ color: colors.textSecondary }}>
          {PROVIDERS[provider] || provider} · {rating.score}/{rating.scale} · {rating.vote_count == null
            ? 'Vote count unavailable' : `${rating.vote_count} ${rating.vote_count === 1 ? 'vote' : 'votes'}`}
        </Text>)}
      </View> : null}
      {canEdit ? <>
        <SelectField id="metadata-override-field" label="Field to edit" value={field} options={editableFields}
          palette={colors} onChange={event => setField(event.target.value)} />
        <FieldOverride key={`${field}:${fields[field]?.origin}:${fields[field]?.value}`}
          field={field} selection={fields[field]} archived={archived} colors={colors} buttons={buttons} onSave={onSave} />
      </> : null}
    </View> : null}
  </View>;
}

const styles = StyleSheet.create({
  section: { gap: 12, minWidth: 0 },
  field: { gap: 4, minWidth: 0 },
  disclosure: { alignSelf: 'flex-start', justifyContent: 'center', minHeight: 36 },
  heading: { fontSize: 14, fontWeight: '600' },
  label: { fontSize: 15, fontWeight: '600' },
  panel: { borderWidth: 1, borderRadius: 8, padding: 16, gap: 16 },
  backdrop: { width: '100%', maxWidth: 400, aspectRatio: 16 / 9, borderRadius: 6 },
  poster: { width: 112, aspectRatio: 2 / 3, borderRadius: 6 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  multiline: { borderWidth: 1, borderRadius: 6, minHeight: 96, padding: 10, textAlignVertical: 'top' },
});
