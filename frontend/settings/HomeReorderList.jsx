import React from 'react';
import { View } from 'react-native';
import { ReorderList } from '../ui/ReorderList';

// Native drags by the handle only: a whole-row drag would take over scrolling.
// The browser version (.web) drags the whole row, as the web page always has.
export function HomeReorderList({ items, keyForItem, labelForItem, renderItem, onMove, icon, palette, disabled, gap = 0 }) {
  return <View><ReorderList items={items} keyForItem={keyForItem} labelForItem={labelForItem} onMove={onMove}
    icon={icon} palette={palette} disabled={disabled} gap={gap}
    renderItem={(item, index, handle) => renderItem(item, index, handle, () => false)} /></View>;
}
