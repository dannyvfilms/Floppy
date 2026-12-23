import React from 'react';
import { Button, Host, Image, Menu } from '@expo/ui/swift-ui';
import { accessibilityLabel, buttonStyle, contentShape, frame, shapes } from '@expo/ui/swift-ui/modifiers';

// The list page's commands in the system menu, which iOS draws in Liquid Glass (C-SELECT.3).
// Android and web use the shared dropdown because they have no system-drawn equivalent.
export function renderListMenu({ label, entries, colors }) {
  return <Host matchContents>
    <Menu modifiers={[buttonStyle('plain'), accessibilityLabel(label)]}
      label={<Image systemName="chevron.down" size={14} color={colors.accentText}
        modifiers={[frame({ width: 44, height: 44 }), contentShape(shapes.rectangle())]} />}>
      {entries.map(entry => <Button key={entry.key} label={entry.label} onPress={() => entry.onPress?.()} />)}
    </Menu>
  </Host>;
}
