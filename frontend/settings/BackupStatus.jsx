import { uiText } from '../ui/uiText';
import React from 'react';
import { View } from 'react-native';
import { GroupedRow, RowGroup } from '../ui/GroupedRows';

// Presentation only: the server supplies translated titles, rows and tones.
export function BackupStatus({ sections = [], palette = {} }) {
  if (!sections.length) return null;
  return <View style={{ gap: 16 }}>
    {sections.map(section => <RowGroup key={section.id} title={section.title} note={section.note} palette={palette}>
      {section.path ? <GroupedRow label={uiText("Path")} value={section.path} multiline palette={palette} /> : null}
      {(section.rows || []).map(row => <GroupedRow key={row.label} label={row.label} value={row.value}
        detail={row.detail || undefined} multiline palette={row.tone === 'warning'
          ? { ...palette, textSecondary: palette.warning } : palette} />)}
    </RowGroup>)}
  </View>;
}
