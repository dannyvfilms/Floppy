import { uiLabels } from '../ui/uiText';
import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { Button } from '../ui/Button';
import { Form, useForm } from '../ui/controls/Form';
import { GroupNote, GroupedSelectRow, GroupedSwitchRow, GroupedTextRow, RowGroup } from '../ui/GroupedRows';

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
  danger: '#ef4444',
  success: '#10b981',
  warning: '#f59e0b',
  radius: 6,
};

const defaultButtonPalette = {
  primary: { background: '#4f46e5', pressed: '#4338ca', hovered: '#4338ca', text: '#ffffff', border: 'transparent' },
  surface: { background: '#3f3f46', pressed: '#52525b', hovered: '#52525b', text: '#fafafa', border: '#3f3f46' },
  'danger-solid': { background: '#dc2626', pressed: '#b91c1c', hovered: '#b91c1c', text: '#ffffff', border: 'transparent' },
  radius: 6,
};

const defaultLabels = uiLabels({
  submit: 'Save Changes',
  blocked: 'This import mode is not supported by this provider.',
});

const BLOCKED_MODES = ['update_collection', 'watchlist'];

function initialValue(field) {
  if (field.type === 'toggle') return Boolean(field.value);
  return field.value ?? '';
}

function initialValues(form, mode) {
  const values = {};
  Object.entries(form.hidden || {}).forEach(([name, value]) => {
    values[name] = value ?? '';
  });
  if (Object.prototype.hasOwnProperty.call(values, 'mode')) values.mode = mode ?? '';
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
    }
  });
  return next;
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

function SettingsFormBody({ form, title, mode, blocked, copy, colors, buttons, onSubmitError }) {
  const runtime = useForm();
  const fields = form.fields || [];
  const hasHiddenMode = Object.prototype.hasOwnProperty.call(form.hidden || {}, 'mode');

  useEffect(() => {
    if (hasHiddenMode && runtime.getValue('mode') !== mode) {
      runtime.setValue('mode', mode);
    }
  }, [hasHiddenMode, mode, runtime.getValue, runtime.setValue]);

  function submit() {
    Promise.resolve(runtime.submit()).catch(error => onSubmitError?.(error));
  }

  return <View style={styles.body}>
    <RowGroup title={title} intro={form.intro || null} palette={colors}>
      {fields.map(field => fieldRow({ field, formId: form.id, values: runtime.values,
        setValue: runtime.setValue, colors }))}
    </RowGroup>
    <View style={styles.actions}>
      <Button label={form.submit || copy.submit} width="full" disabled={blocked || runtime.isSubmitting}
        busy={runtime.isSubmitting} onPress={submit} palette={buttons} />
    </View>
    {blocked ? <GroupNote tone="danger" palette={colors}>{form.blockedLabel || copy.blocked}</GroupNote> : null}
  </View>;
}

/**
 * Universal provider settings form. It preserves the legacy dynamic-field
 * contract: `showWhen` hides a field when another value matches `not`, toggle
 * fields render as switches, and forms that follow the page import preferences
 * post the live mode and block when that mode cannot be imported.
 *
 * The adapter owns transport through `onSubmit({ action, csrf, returnTo, values,
 * event })`; `preferences` supplies the live import preferences object. Text,
 * select and toggle values are collected by the shared Form contract.
 */
export function ProviderSettingsFormView({
  form = {},
  preferences,
  onSubmit,
  onConfirm,
  onSubmitError,
  palette = {},
  buttonPalette = {},
  labels = {},
  title,
  testID,
}) {
  const colors = { ...defaultPalette, ...palette };
  const buttons = { ...defaultButtonPalette, ...buttonPalette };
  const copy = { ...defaultLabels, ...(form.labels || {}), ...labels };
  const [mode, setMode] = useState(() => (
    form.followPreferences ? (preferences?.mode ?? form.hidden?.mode) : form.hidden?.mode
  ));

  useEffect(() => {
    if (!form.followPreferences || preferences?.mode === undefined) return;
    setMode(preferences.mode);
  }, [form.followPreferences, preferences?.mode]);

  const blocked = Boolean(form.followPreferences && BLOCKED_MODES.includes(mode));
  const handleSubmit = onSubmit
    ? payload => onSubmit({ ...payload, values: submittedValues(payload.values, form.fields) })
    : undefined;
  return <Form
    key={form.id}
    id={form.id}
    action={form.action}
    csrf={form.csrf}
    returnTo={form.next}
    defaultValues={initialValues(form, mode)}
    onSubmit={handleSubmit}
    onConfirm={onConfirm}
    testID={testID}
    accessibilityLabel={form.intro}>
    <SettingsFormBody form={form} title={title || form.title} mode={mode} blocked={blocked}
      copy={copy} colors={colors} buttons={buttons} onSubmitError={onSubmitError} />
  </Form>;
}

const styles = StyleSheet.create({
  body: { gap: 10, minWidth: 0 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
});
