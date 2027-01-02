import React from 'react';
import { Image, Pressable, StyleSheet, Text, View } from 'react-native';
import { actionIcons } from './actionIcons';
import { CardRow } from './CardRow';
import { RowGroup } from './GroupedRows';
import { Icon } from './Icon';
import { textRoles } from './textRoles';

// One volume's jacket, and the volumes a collector still wants (#2205).
// Shared by the web collection modal and the native copy dialog.

export function CopyThumb({ uri, label, palette }) {
  if (!uri) return null;
  return <Image source={{ uri }} accessibilityLabel={label} resizeMode="cover"
    style={[styles.thumb, { backgroundColor: palette.surfaceStrong }]} />;
}

export function CopyAction({ icon, label, color, disabled, onPress }) {
  return <Pressable accessibilityRole="button" accessibilityLabel={label} disabled={disabled}
    onPress={onPress} style={[styles.action, disabled && styles.disabled]}>
    <Icon spec={icon} color={color} size={16} />
  </Pressable>;
}

export function WantedCopyList({ wanted = [], palette, busyId = null, onAcquire, onCover, onRemove }) {
  if (!wanted.length) return null;
  return <RowGroup title="Wanted" palette={palette}>
      {wanted.map(copy => {
        const name = copy.label || 'Wanted copy';
        const busy = busyId === copy.id;
        // RowGroup draws the dividers and the side padding.
        return <CardRow key={copy.id} flush
            leading={<CopyThumb uri={copy.image} label={`Cover of ${name}`} palette={palette} />}
            trailing={<View style={styles.actions}>
              {onAcquire ? <CopyAction icon={actionIcons.plus} color={palette.accent} disabled={busy}
                label={`Add ${name} to collection`} onPress={() => onAcquire(copy)} /> : null}
              {onCover ? <CopyAction icon={actionIcons.image} color={palette.accent} disabled={busy}
                label={`Change cover of ${name}`} onPress={() => onCover(copy)} /> : null}
              {onRemove ? <CopyAction icon={actionIcons.trash} color={palette.danger} disabled={busy}
                label={`Remove ${name} from wanted`} onPress={() => onRemove(copy)} /> : null}
            </View>}>
            <Text style={[styles.title, { color: palette.text }]}>{name}</Text>
            {copy.details ? <Text style={[styles.meta, { color: palette.textMuted }]}>{copy.details}</Text> : null}
          </CardRow>;
      })}
  </RowGroup>;
}

const styles = StyleSheet.create({
  thumb: { width: 36, height: 54, borderRadius: 4 },
  actions: { flexDirection: 'row', gap: 2 },
  action: { width: 32, height: 32, alignItems: 'center', justifyContent: 'center' },
  disabled: { opacity: 0.5 },
  title: { fontSize: textRoles.cardTitle.fontSize, fontWeight: textRoles.cardTitle.fontWeight },
  meta: { fontSize: textRoles.caption.fontSize, lineHeight: textRoles.caption.lineHeight },
});
