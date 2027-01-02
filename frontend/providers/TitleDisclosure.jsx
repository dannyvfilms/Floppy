import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { GroupedRow, RowGroup } from '../ui/GroupedRows';

export const PAGE = 50;

/** A closed group of titles, with the reason under each; nothing when empty. */
export function TitleDisclosure({ title, label, items, showEmpty = false, palette }) {
  const [open, setOpen] = useState(false);
  const [shown, setShown] = useState(PAGE);
  if (!items?.length && !showEmpty) return null;
  return <RowGroup title={title} palette={palette}>
    <GroupedRow key="head" label={label} value={String(items.length)} expanded={open} palette={palette}
      onPress={items.length ? () => setOpen(!open) : undefined} />
    {open ? items.slice(0, shown).map((item, index) => <View key={index} style={styles.item}>
      <Text style={[styles.title, { color: palette.text }]}>{item.title}</Text>
      {item.reason ? <Text style={[styles.note, { color: palette.textMuted }]}>{item.reason}</Text> : null}
    </View>) : null}
    {open && items.length > shown ? <GroupedRow key="more" label="+" tone="accent" accessibilityLabel={label}
      value={String(items.length - shown)} palette={palette} onPress={() => setShown(shown + PAGE)} /> : null}
  </RowGroup>;
}

const styles = StyleSheet.create({
  item: { minHeight: 44, justifyContent: 'center', paddingVertical: 8, flexDirection: 'column' },
  title: { fontSize: 14, lineHeight: 20 },
  note: { fontSize: 13, lineHeight: 18 },
});
