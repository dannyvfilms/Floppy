import React, { useCallback, useRef, useState } from 'react';
import { View } from 'react-native';
import { blockCollapsed, blockSignature, itemsPerRow, recycledBlocks } from './historyRecycling';

// Keeps only the entries near the screen mounted. Each History entry carries its
// own system menu and artwork, so a long day that keeps every one it has shown
// makes scrolling uneven. `watchDay` is the screen's proximity watcher.
export function RecycledRows({ entries, watchKey, watchDay, itemWidth, gap = 0, style, children }) {
  const [width, setWidth] = useState(0);
  const perRow = itemsPerRow(width, itemWidth, gap);
  return <View style={gap ? { gap } : null} onLayout={event => setWidth(event.nativeEvent.layout.width)}>
    {recycledBlocks(entries, perRow).map((block, index) => <RecycledBlock key={`${perRow}:${index}`}
      watchKey={`${watchKey}:${index}`} watchDay={watchDay} signature={blockSignature(block)} style={style}>
      {() => children(block)}
    </RecycledBlock>)}
  </View>;
}

function RecycledBlock({ watchKey, watchDay, signature, style, children }) {
  const [level, setLevel] = useState(null);
  // State, not a ref: the screen can report "far" before the height is known.
  const [measured, setMeasured] = useState(null);
  const stop = useRef(null);
  // React calls this with null on unmount, which also stops the watch.
  const ref = useCallback(node => {
    stop.current?.();
    stop.current = node ? watchDay(watchKey, node, setLevel) || null : null;
  }, [watchDay, watchKey]);
  const collapsed = blockCollapsed(level, measured, signature);
  return <View ref={ref} collapsable={false}
    style={collapsed ? { height: measured.height } : style}
    onLayout={event => {
      const { width, height } = event.nativeEvent.layout;
      // A new width (folding a Duo) makes the blank space the wrong size, so draw it again.
      if (collapsed) {
        if (width !== measured.width) setMeasured(null);
      } else setMeasured({ signature, width, height });
    }}>
    {collapsed ? null : children()}
  </View>;
}
