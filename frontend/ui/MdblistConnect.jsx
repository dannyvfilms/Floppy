import { uiText } from './uiText';
import React from 'react';
import { Text, View } from 'react-native';
import { GroupedSelectRow, GroupedTextRow, RowGroup } from './GroupedRows';

// The owning editor submits the draft from its platform toolbar.
export function MdblistConnect({ choices, apiKey, onApiKeyChange, frequency, onFrequencyChange,
  busy, palette, onOpenPreferences, renderPicker }) {
  return <View style={{ gap: 16 }}>
    <Text style={{ color: palette.textSecondary, fontSize: 14, lineHeight: 20 }}>
      {uiText('Import and sync your lists with the API key from')}{' '}
      <Text accessibilityRole="link" onPress={onOpenPreferences} style={{ color: palette.accent }}>{uiText("MDBList preferences")}</Text>.
    </Text>
    <RowGroup variant="inset" palette={palette}>
      <GroupedTextRow label={uiText("API key")} secure autoCapitalize="none" autoComplete="off"
        editable={!busy} value={apiKey} onChangeText={onApiKeyChange} palette={palette} />
      <GroupedSelectRow label={uiText("Sync frequency")} options={choices} value={frequency} palette={palette}
        renderPicker={busy ? undefined : renderPicker}
        onChange={event => onFrequencyChange(event.target.value)} disabled={busy} />
    </RowGroup>
  </View>;
}
