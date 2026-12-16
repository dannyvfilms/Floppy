import { uiMessage } from './uiText';
import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Chip } from '../settings/Chip';
import { Icon } from './Icon';
import { CheckboxField } from './SelectField';
import { GroupedSwitchRow } from './GroupedRows';

const defaultPalette = {
  text: '#fafafa',
  textMuted: '#a1a1aa',
  border: '#52525b',
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  badgeBorder: '#52525b',
  badgeBackground: '#3f3f46',
  badgeText: '#d4d4d8',
  badgeHover: '#52525b',
  accentStrong: '#4f46e5',
  surfaceMuted: '#52525b',
};

/** Controlled two-state preference control with a stable accessible name. A palette
 * that supplies `thumb` (native settings) draws the switch the web uses; without
 * it the chip form is kept for the browser islands. */
export function ToggleChip({
  checkbox = false,
  icon,
  labelHidden = false,
  value,
  onChange,
  offLabel,
  onLabel,
  label,
  help,
  disabled = false,
  palette = {},
}) {
  const colors = { ...defaultPalette, ...palette };
  const text = value ? onLabel : offLabel;
  if (checkbox) return <CheckboxField label={label} help={help} value={value}
    disabled={disabled} onChange={onChange} palette={colors} />;
  const controlLabel = label || `${offLabel} / ${onLabel}`;
  const hint = disabled ? undefined : uiMessage('Toggle %(value_1)s', label || text);
  const copy = !labelHidden ? <View style={styles.copy}>
    {label ? <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
      {icon ? <Icon spec={icon} color={colors.link || colors.accent} size={16} /> : null}
      <Text style={[styles.label, { color: colors.text }, colors.pageCards && { fontSize: 14, lineHeight: 20, fontWeight: '500', flexShrink: 1 }]}>{label}</Text>
    </View> : null}
    {help ? <Text style={[styles.help, { color: colors.textMuted }, icon && { marginLeft: 24 }, colors.pageCards && { lineHeight: 16 }]}>{help}</Text> : null}
  </View> : null;
  if (colors.thumb) return <GroupedSwitchRow compact label={controlLabel} value={value}
    palette={colors} accessibilityHint={hint} disabled={disabled} onValueChange={onChange}
    testID={`toggle-${label || 'preference'}`}>{copy}</GroupedSwitchRow>;
  return <View style={[styles.field, disabled && styles.disabled]}>
    {copy}
    <Chip label={text} palette={colors} pressed={value}
      accessibilityLabel={controlLabel} accessibilityHint={hint}
      accessibilityState={{ disabled, selected: value }}
      onPress={disabled ? undefined : () => onChange(!value)}
      testID={`toggle-${label || 'preference'}`} />
  </View>;
}

const styles = StyleSheet.create({
  field: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12 },
  disabled: { opacity: 0.5 },
  copy: { flexShrink: 1, gap: 2 },
  label: { fontSize: 13, fontWeight: '600' },
  help: { fontSize: 12, lineHeight: 17 },
});
