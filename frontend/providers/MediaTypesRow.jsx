import React from 'react';
import { View } from 'react-native';
import { ExpandableRow, GroupedSwitchRow } from '../ui/GroupedRows';

/**
 * Which media types this import brings in: one row that sums up the choice and
 * opens a switch for each type. Every type starts on, and the last one stays on,
 * since an import of nothing is not a choice. `allowEmpty` lifts that where
 * something else can still be chosen, as with an export of lists only.
 *
 * Also picks the platforms to send plays from: without `allLabel` the row names
 * each choice, `help` is its second line and a `disabled` option is greyed out.
 * The row and every choice then carry a `logo`.
 */
export function MediaTypesRow({ field, id, value, onChange, palette, allowEmpty = false }) {
  const chosen = value || [];
  const picked = field.options.filter(option => chosen.includes(option.value));
  const summary = picked.length === field.options.length && field.allLabel ? field.allLabel
    : picked.map(option => option.label).join(', ') || 'None';
  return <View>
    <ExpandableRow image={field.logo} label={field.label} detail={field.help} summary={summary} palette={palette}>
    {field.options.map(option => <View key={option.value} style={option.disabled ? { opacity: 0.5 } : null}><GroupedSwitchRow id={`${id}-${option.value}`}
      image={option.logo} label={option.label} value={chosen.includes(option.value)} disabled={Boolean(option.disabled)} palette={palette}
      onValueChange={on => {
        const next = field.options.map(item => item.value)
          .filter(item => (item === option.value ? on : chosen.includes(item)));
        if (allowEmpty || next.length) onChange(next);
      }} /></View>)}
    </ExpandableRow>
  </View>;
}
