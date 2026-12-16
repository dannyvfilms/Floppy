import React, { useEffect, useLayoutEffect, useState } from 'react';
import { View } from 'react-native';
import { mountRoot } from '../settings/root';
import { SelectField } from './SelectField';
import { TextField } from './TextField';

const palette = {
  surface: 'var(--color-panel)',
  surfaceStrong: 'var(--color-surface-strong)',
  surfaceMuted: 'var(--color-surface-muted)',
  text: 'var(--color-text)',
  textSecondary: 'var(--color-text-secondary)',
  textMuted: 'var(--color-text-muted)',
  border: 'var(--color-surface-border)',
  accent: 'var(--color-accent)',
  overlay: 'rgba(0,0,0,0.5)',
};

// Share one form value with Django. Keep the original controls for native form
// submission and restore the whole server fallback when htmx releases the host.
function SettingsField({ host, label, compact, controls, initial, options, fieldId }) {
  const [value, setValue] = useState(initial);
  const field = controls[0];
  useEffect(() => {
    const form = host.closest('form');
    const reset = () => setValue(initial);
    form?.addEventListener('reset', reset);
    return () => form?.removeEventListener('reset', reset);
  }, [host, initial]);
  useLayoutEffect(() => {
    if (options) {
      for (const control of controls) control.checked = control.value === value;
    } else {
      // A controlled input loses an imperative name when React restores its
      // value. Submit the original Django control, validate the visible one.
      field.value = value;
      host.querySelector('input:not([type="hidden"])').required = field.required;
    }
  }, [host, field, controls, value, options]);

  return <>
    {options
      ? <SelectField label={label} labelHidden name={field.name} value={value}
          options={options} palette={palette} onChange={event => setValue(event.target.value)} />
      : <TextField id={fieldId} label={label} labelHidden placeholder={field.placeholder}
          value={value} onChangeText={setValue} palette={palette} required={field.required}
          maxLength={field.maxLength} inputStyle={compact ? { paddingVertical: 6 } : undefined} />}
    <View style={{ display: 'none' }} ref={slot => {
      if (!slot) return;
      if (!options) {
        field.type = 'hidden';
        field.removeAttribute('id');
      }
      for (const control of controls) if (control.parentElement !== slot) slot.appendChild(control);
    }} />
  </>;
}

export function mountSettingsField(host, props) {
  const controls = Array.from(host.querySelectorAll('input'));
  if (!controls.length) return undefined;
  const options = controls[0].type === 'radio'
    ? controls.map(control => ({ value: control.value, label: control.labels[0].textContent.trim() }))
    : null;
  const initial = (controls.find(control => control.checked) || controls[0]).value;
  return mountRoot(host, <SettingsField {...props} host={host} fieldId={controls[0].id} controls={controls} options={options} initial={initial} />);
}
