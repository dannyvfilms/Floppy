import React from 'react';
import { View } from 'react-native';

// Browser colour picker: the native colour input the web page has always used.
export function HomeColorInput({ value, label, disabled, onChange }) {
  return <View style={{ width: 42, height: 42, alignItems: 'center', justifyContent: 'center' }}>
    <input type="color" value={value} title={label} aria-label={label} disabled={disabled}
      onChange={event => onChange(event.target.value)}
      style={{ width: 32, height: 32, border: 0, padding: 0, background: 'transparent', cursor: 'pointer' }} />
  </View>;
}
