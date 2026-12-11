import React, { useEffect, useRef, useState } from 'react';
import { View } from 'react-native';
import { Icon } from '../ui/Icon';
import { ReorderList } from '../ui/ReorderList';

// Browser drag adapter: SortableJS, loaded by the Django base template, lets the
// whole row be dragged. A page without it (Expo Web) keeps the handle-only list.
export function HomeReorderList({ items, keyForItem, labelForItem, renderItem, onMove, onDragStart, handleName,
  handleLabel, handleStyle, icon, palette, disabled, gap = 0 }) {
  const container = useRef(null);
  const draggedAt = useRef(0);
  const latest = useRef({});
  latest.current = { onMove, onDragStart };
  const [sortable] = useState(() => typeof window !== 'undefined' && window.Sortable);

  useEffect(() => {
    if (!sortable || disabled || !container.current) return undefined;
    const instance = sortable.create(container.current, {
      animation: 150,
      delay: 100,
      delayOnTouchOnly: true,
      // The editor marks its drag regions with testIDs, which the web build renders as data-testid.
      handle: `[data-testid="home-drag-${handleName}"]`,
      filter: 'input, textarea, select, a, [data-testid="home-nodrag"]',
      preventOnFilter: false,
      onStart: () => latest.current.onDragStart?.(),
      onEnd: ({ item, from, oldIndex, newIndex }) => {
        draggedAt.current = Date.now();
        if (oldIndex === newIndex) return;
        // React owns the order: put the node back and let the new props move it.
        item.remove();
        from.insertBefore(item, from.children[oldIndex] || null);
        latest.current.onMove(oldIndex, newIndex);
      },
    });
    return () => instance.destroy();
  }, [sortable, disabled, handleName]);

  if (!sortable) {
    return <ReorderList items={items} keyForItem={keyForItem} labelForItem={labelForItem} onMove={onMove}
      icon={icon} palette={palette} disabled={disabled} gap={gap}
      renderItem={(item, index, handle) => renderItem(item, index, handle, () => false)} />;
  }
  // A drag ends with a click on the row; callers ignore it.
  const justDragged = () => Date.now() - draggedAt.current < 400;
  // SortableJS owns pointer drags; the keyboard moves the same row by one
  // position, so reordering does not depend on a mouse or a touch gesture.
  const handle = index => <View role="button" tabIndex={0} aria-keyshortcuts="ArrowUp ArrowDown"
    aria-label={`${handleLabel}: ${labelForItem(items[index])}`}
    onKeyDown={event => {
      if (disabled) return;
      const key = event?.nativeEvent?.key || event?.key;
      if (key !== 'ArrowUp' && key !== 'ArrowDown') return;
      event.preventDefault?.();
      const target = index + (key === 'ArrowUp' ? -1 : 1);
      if (target < 0 || target >= items.length) return;
      onMove(index, target);
    }}
    style={[{ width: 24, height: 32, alignItems: 'center', justifyContent: 'center', cursor: 'grab', flexShrink: 0 }, handleStyle]}>
    <Icon spec={icon} color={palette.textMuted} size={16} />
  </View>;
  return <View ref={container} style={{ gap }}>
    {items.map((item, index) => <View key={keyForItem(item)}>{renderItem(item, index, handle(index), justDragged)}</View>)}
  </View>;
}
