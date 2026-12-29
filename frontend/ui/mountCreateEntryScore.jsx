import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { mountRoot } from '../settings/root';
import { NumberPickerRow } from './NumberPickerRow';
import { themePalette } from './themePalette';

const palette = themePalette([
  'text', 'textMuted', 'surfaceStrong', 'surfaceMuted', 'accent', 'textSecondary:text',
], {
  inputBorder: 'var(--color-gray-600, #4b5563)',
});

function ScoreField({ host, transport, initialValue, max }) {
  const [value, setValue] = useState(initialValue);
  const inputRef = useRef(null);
  const bindInput = useCallback(input => { inputRef.current = input; }, []);
  useLayoutEffect(() => {
    const input = inputRef.current;
    if (!input) return;
    // React Native Web owns the visible text input. A separate named field below
    // carries its value into the server form across React updates.
    transport.value = value;
    input.id = 'id_score';
    const number = Number(value);
    const valid = value === '' || (/^(?:\d+(?:\.\d?)?|\.\d)$/.test(value) && number >= 0 && number <= max);
    input.setCustomValidity(valid ? '' : host.dataset.invalid);
  });
  useEffect(() => {
    const form = host.closest('form');
    const reset = () => setValue(initialValue);
    form?.addEventListener('reset', reset);
    return () => form?.removeEventListener('reset', reset);
  }, [host, initialValue]);
  const label = host.dataset.label;
  return <NumberPickerRow variant="field" field={{ label, min: 0, max, step: 0.1, placeholder: `0-${max}` }}
    value={value} onChange={setValue} palette={palette} inputRef={bindInput}
    labels={{ increase: host.dataset.increase, decrease: host.dataset.decrease }}
    inputStyle={{ minHeight: 42, paddingVertical: 8, paddingLeft: 8, paddingRight: 48, fontSize: 16 }} />;
}

export function mountCreateEntryScore(host) {
  const input = host.querySelector('[name="score"]');
  const transport = host.parentElement.querySelector('[data-create-entry-score-value]');
  if (!input || !transport) return () => {};
  const unmount = mountRoot(host, <ScoreField host={host} transport={transport} initialValue={input.value} max={Number(input.max)} />);
  transport.disabled = false;
  return () => { transport.disabled = true; unmount(); };
}
