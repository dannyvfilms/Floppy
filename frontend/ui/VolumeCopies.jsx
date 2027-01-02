import React from 'react';
import { Image, StyleSheet, Text } from 'react-native';
import { CardRow } from './CardRow';
import { RowGroup, RowMenu } from './GroupedRows';
import { textRoles } from './textRoles';

// One volume's jacket, and the volumes a collector still wants (#2205).
// Shared by the web collection modal and the native copy dialog.

export function CopyThumb({ uri, label, palette }) {
  if (!uri) return null;
  return <Image source={{ uri }} accessibilityLabel={label} resizeMode="cover"
    style={[styles.thumb, { backgroundColor: palette.surfaceStrong }]} />;
}

export function WantedCopyList({ wanted = [], palette, busyId = null, onAcquire, onCover, onRemove }) {
  if (!wanted.length) return null;
  return <RowGroup title="Wanted" palette={palette}>
      {wanted.map(copy => {
        const name = copy.label || 'Wanted copy';
        const busy = busyId === copy.id;
        const actions = busy ? [] : [
          onAcquire && { label: 'Add to collection', onPress: () => onAcquire(copy) },
          onCover && { label: 'Change cover', onPress: () => onCover(copy) },
          onRemove && { label: 'Remove', destructive: true, onPress: () => onRemove(copy) },
        ].filter(Boolean);
        // RowGroup draws the dividers and the side padding.
        return <CardRow key={copy.id} flush
            leading={<CopyThumb uri={copy.image} label={`Cover of ${name}`} palette={palette} />}
            accessory={actions.length ? <RowMenu actions={actions} label={`Actions for ${name}`}
              closeLabel="Close" palette={palette} /> : null}>
            <Text style={[styles.title, { color: palette.text }]}>{name}</Text>
            {copy.details ? <Text style={[styles.meta, { color: palette.textMuted }]}>{copy.details}</Text> : null}
          </CardRow>;
      })}
  </RowGroup>;
}

const styles = StyleSheet.create({
  thumb: { width: 36, height: 54, borderRadius: 4 },
  title: { fontSize: textRoles.cardTitle.fontSize, fontWeight: textRoles.cardTitle.fontWeight },
  meta: { fontSize: textRoles.caption.fontSize, lineHeight: textRoles.caption.lineHeight },
});
