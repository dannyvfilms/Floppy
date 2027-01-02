import React from 'react';
import { Image, StyleSheet, Text } from 'react-native';
import { groupedVariant } from './groupedVariant';
import { actionIcons } from './actionIcons';
import { Icon } from './Icon';
import { CardRow } from './CardRow';
import { RowGroup } from './GroupedRows';
import { textRoles } from './textRoles';

// One volume's jacket, and the volumes a collector still wants (#2205).
// Shared by the web collection modal and the native copy dialog.

export function CopyThumb({ uri, label, palette, large = false }) {
  if (!uri) return null;
  return <Image source={{ uri }} accessibilityLabel={label} resizeMode="cover"
    style={[large ? styles.large : styles.thumb, { backgroundColor: palette.surfaceStrong }]} />;
}

// iOS and web mark a row that opens a page with a chevron; Material shows none.
export function RowChevron({ palette }) {
  return groupedVariant() === 'android' ? null : <Icon spec={actionIcons.chevronRight} color={palette.textMuted} size={16} />;
}

export function WantedCopyList({ wanted = [], palette, onOpen }) {
  if (!wanted.length) return null;
  return <RowGroup title="Wanted" palette={palette}>
      {wanted.map(copy => {
        const name = copy.label || 'Wanted copy';
        // RowGroup draws the dividers and the side padding.
        return <CardRow key={copy.id} flush onPress={onOpen ? () => onOpen(copy) : undefined}
            accessibilityRole="button" accessibilityLabel={`Open ${name}`}
            leading={<CopyThumb uri={copy.image} label={`Cover of ${name}`} palette={palette} />}
            trailing={onOpen ? <RowChevron palette={palette} /> : null}>
            <Text style={[styles.title, { color: palette.text }]}>{name}</Text>
            {copy.details ? <Text style={[styles.meta, { color: palette.textMuted }]}>{copy.details}</Text> : null}
          </CardRow>;
      })}
  </RowGroup>;
}

const styles = StyleSheet.create({
  thumb: { width: 36, height: 54, borderRadius: 4 },
  large: { width: 96, height: 144, borderRadius: 8 },
  title: { fontSize: textRoles.cardTitle.fontSize, fontWeight: textRoles.cardTitle.fontWeight },
  meta: { fontSize: textRoles.caption.fontSize, lineHeight: textRoles.caption.lineHeight },
});
