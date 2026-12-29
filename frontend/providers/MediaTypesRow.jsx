import React from 'react';
import { View } from 'react-native';
import { ExpandableRow, GroupedSwitchRow } from '../ui/GroupedRows';

/**
 * Which media types this import brings in: one row that sums up the choice and
 * opens a switch for each type. Every type starts on, and the last one stays on,
 * since an import of nothing is not a choice.
 */
export function MediaTypesRow({ field, id, value, onChange, palette }) {
  const chosen = value || [];
  const picked = field.options.filter(option => chosen.includes(option.value));
  const summary = picked.length === field.options.length ? field.allLabel : picked.map(option => option.label).join(', ');
  return <View>
    <ExpandableRow label={field.label} summary={summary} palette={palette}>
    {field.options.map(option => <GroupedSwitchRow key={option.value} id={`${id}-${option.value}`}
      label={option.label} value={chosen.includes(option.value)} palette={palette}
      onValueChange={on => {
        const next = field.options.map(item => item.value)
          .filter(item => (item === option.value ? on : chosen.includes(item)));
        if (next.length) onChange(next);
      }} />)}
    </ExpandableRow>
  </View>;
}
