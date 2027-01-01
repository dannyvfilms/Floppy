import React, { useEffect, useMemo } from 'react';
import { StyleSheet, View } from 'react-native';
import { Button } from '../ui/Button';
import { Form, useForm } from '../ui/controls/Form';
import { GroupNote, GroupedSelectRow, GroupedSwitchRow, GroupedTextRow, RowGroup } from '../ui/GroupedRows';
import { themePalette } from '../ui/themePalette';
import { MediaTypesRow } from './MediaTypesRow';

const defaultPalette = themePalette([
  'background', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted',
  'accent', 'accentStrong', 'danger', 'success', 'warning',
], {
  radius: 6,
});

const defaultLabels = {
  submit: 'Save Changes',
  blocked: 'This import mode is not supported by this provider.',
};

const BLOCKED_MODES = ['update_collection', 'watchlist'];
// Hidden values that follow the Import preferences card on the same page.
const FOLLOWED = ['mode', 'frequency', 'time'];

function initialValue(field) {
  if (field.type === 'toggle') return Boolean(field.value);
  if (field.type === 'choices') return [...(field.value || [])];
  if (field.type === 'media_types' || field.type === 'multi_select') return field.value || [];
  return field.value ?? '';
}

function initialValues(form, live) {
  const values = {};
  Object.entries(form.hidden || {}).forEach(([name, value]) => {
    values[name] = value ?? '';
  });
  FOLLOWED.forEach(name => {
    if (Object.prototype.hasOwnProperty.call(values, name)) values[name] = live[name] ?? values[name] ?? '';
  });
  (form.fields || []).forEach(field => {
    values[field.name] = initialValue(field);
  });
  return values;
}

// An unchecked browser checkbox is not posted at all. The universal form keeps
// booleans, so remove false toggle values to preserve the legacy POST shape.
function submittedValues(values, fields) {
  const next = { ...values };
  (fields || []).forEach(field => {
    if (field.showWhen && values[field.showWhen.name] === field.showWhen.not) {
      delete next[field.name];
    } else if (field.type === 'toggle' && !next[field.name]) {
      delete next[field.name];
    } else if (field.type === 'toggle' && field.onValue) {
      next[field.name] = field.onValue;
    }
  });
  return next;
}

// Several of many: one group of switches, titled by the field, so each choice is a row of its own.
function choiceGroup({ field, formId, values, setValue, colors, title, intro }) {
  if (field.showWhen && values[field.showWhen.name] === field.showWhen.not) return null;
  const chosen = values[field.name] || [];
  return <RowGroup key={field.name} title={title || field.label} intro={intro || null} note={field.help || null} palette={colors}>
    {(field.options || []).map(option => <GroupedSwitchRow key={option.value} id={`${formId}-${field.name}-${option.value}`}
      label={option.label} value={chosen.includes(option.value)} palette={colors}
      onValueChange={on => setValue(field.name, on ? [...chosen, option.value] : chosen.filter(value => value !== option.value))} />)}
  </RowGroup>;
}

// Called, not rendered, so a hidden field leaves no empty row behind.
function fieldRow({ field, formId, values, setValue, colors }) {
  const id = `${formId}-${field.name}`;
  if (field.showWhen && values[field.showWhen.name] === field.showWhen.not) return null;
  if (field.type === 'toggle') {
    return <GroupedSwitchRow key={field.name} id={id} label={field.label} help={field.help} tone={field.tone === 'danger' ? 'danger' : undefined}
      value={Boolean(values[field.name])} disabled={Boolean(field.disabled)} palette={colors}
      onValueChange={next => setValue(field.name, next)} />;
  }
  if (field.type === 'media_types' || field.type === 'multi_select') {
    return <MediaTypesRow key={field.name} id={id} field={field} value={values[field.name]} palette={colors}
      allowEmpty={field.type === 'multi_select'}
      onChange={next => setValue(field.name, next)} />;
  }
  if (field.type === 'select') {
    return <GroupedSelectRow key={field.name} id={id} name={field.name} label={field.label}
      value={values[field.name] ?? ''} options={field.options || []}
      help={field.help} disabled={field.disabled} palette={colors}
      onChange={event => setValue(field.name, event.target.value)} />;
  }
  return <GroupedTextRow key={field.name} id={id} label={field.label} secure={field.type === 'password'}
    keyboardType={field.type === 'url' ? 'url' : field.type === 'number' ? 'number-pad' : undefined}
    placeholder={field.placeholder} editable={!field.disabled}
    autoComplete={field.autoComplete || 'off'} autoCapitalize="none" maxLength={field.attrs?.maxLength}
    value={values[field.name] ?? ''} help={field.help} palette={colors}
    onChangeText={next => setValue(field.name, next)} />;
}

function SettingsFormBody({ form, title, live, blocked, instant, copy, colors, onSubmitError, onOpenUrl }) {
  const runtime = useForm();
  const choices = (form.fields || []).filter(field => field.type === 'choices');
  const fields = (form.fields || []).filter(field => field.type !== 'choices');

  useEffect(() => {
    FOLLOWED.forEach(name => {
      if (live[name] !== undefined && Object.prototype.hasOwnProperty.call(form.hidden || {}, name)
        && runtime.getValue(name) !== live[name]) runtime.setValue(name, live[name]);
    });
  }, [form.hidden, live, runtime.getValue, runtime.setValue]);

  // A form that is only one set of choices is one group, so it carries one heading (C-ROW).
  const alone = !fields.length && choices.length === 1;

  function submit() {
    Promise.resolve(runtime.submit()).catch(error => onSubmitError?.(error));
  }

  return <View style={styles.body}>
    {alone ? null : <RowGroup title={title} intro={form.intro || null} note={form.note || null} palette={colors}>
      {fields.map(field => fieldRow({ field: instant ? { ...field, disabled: field.disabled || runtime.isSubmitting } : field,
        formId: form.id, values: runtime.values,
        setValue: instant ? (name, value) => { runtime.setValue(name, value); submit(); } : runtime.setValue, colors }))}
    </RowGroup>}
    {choices.map(field => choiceGroup({ field, formId: form.id, values: runtime.values,
      setValue: runtime.setValue, colors, ...(alone ? { title, intro: form.intro } : {}) }))}
    {form.link && onOpenUrl ? <Button label={form.link.label} tone="surface" width="full" size="base"
      onPress={() => onOpenUrl(form.link.url)} /> : null}
    {instant ? null : <View style={styles.actions}>
      <Button label={form.submit || copy.submit} width="full" disabled={blocked || runtime.isSubmitting}
        busy={runtime.isSubmitting} onPress={submit} size="base" tone={form.tone} />
    </View>}
    {blocked ? <GroupNote tone="danger" palette={colors}>{form.blockedLabel || copy.blocked}</GroupNote> : null}
  </View>;
}

/**
 * Universal provider settings form. It preserves the legacy dynamic-field
 * contract: `showWhen` hides a field when another value matches `not`, toggle
 * fields render as switches, and forms that follow the page import preferences
 * post the live mode and block when that mode cannot be imported. `confirm` asks
 * first through the adapter's `onConfirm`; `tone` draws a secondary action.
 *
 * The adapter owns transport through `onSubmit({ action, csrf, returnTo, values,
 * event })`; `onOpenUrl` opens a form's `link`; `preferences` supplies the live import preferences object. Text,
 * select and toggle values are collected by the shared Form contract.
 */
export function ProviderSettingsFormView({
  form = {},
  preferences,
  onSubmit,
  onConfirm,
  onSubmitError,
  onOpenUrl,
  palette = {},
  labels = {},
  title,
  instantSwitches = false,
  testID,
}) {
  const colors = { ...defaultPalette, ...palette };
  const copy = { ...defaultLabels, ...(form.labels || {}), ...labels };
  const { mode, frequency, time } = (form.followPreferences && preferences) || {};
  const live = useMemo(() => ({ mode, frequency, time }), [mode, frequency, time]);
  const blocked = Boolean(form.followPreferences && !form.anyMode && BLOCKED_MODES.includes(mode ?? form.hidden?.mode));
  // Switches on their own apply as they are flipped (A-SETTINGS); anything typed or confirmed keeps its button.
  const instant = instantSwitches && !form.confirm && !form.followPreferences
    && Boolean(form.fields?.length) && form.fields.every(field => field.type === 'toggle');
  const handleSubmit = onSubmit
    ? payload => onSubmit({ ...payload, values: submittedValues(payload.values, form.fields) })
    : undefined;
  return <Form
    key={form.id}
    id={form.id}
    action={form.action}
    csrf={form.csrf}
    returnTo={form.next}
    defaultValues={initialValues(form, live)}
    onSubmit={handleSubmit}
    confirm={form.confirm}
    onConfirm={onConfirm}
    testID={testID}
    accessibilityLabel={form.intro}>
    <SettingsFormBody form={form} title={title || form.title} live={live} blocked={blocked} instant={instant}
      copy={copy} colors={colors} onSubmitError={onSubmitError} onOpenUrl={onOpenUrl} />
  </Form>;
}

const styles = StyleSheet.create({
  body: { gap: 10, minWidth: 0 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
});
