import React from 'react';
import { Button, HStack, Host, Image, Menu } from '@expo/ui/swift-ui';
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

const VIEW_SYMBOLS = { fourSquare: 'square.grid.2x2', table: 'tablecells', list: 'list.bullet' };

// The narrow layout switch in the same system menu; the current layout has a checkmark.
export function renderViewMenu({ label, options, value, color, onChange }) {
  const current = options.find(option => option.value === value);
  return <Host matchContents>
    <Menu modifiers={[buttonStyle('plain'), accessibilityLabel(label)]}
      label={<HStack spacing={6} modifiers={[frame({ minWidth: 44, minHeight: 44 }), contentShape(shapes.rectangle())]}>
        <Image systemName={VIEW_SYMBOLS[current?.icon]} size={18} color={color} />
        <Image systemName="arrowtriangle.down.fill" size={11} color={color} />
      </HStack>}>
      {options.map(option => <Button key={option.value} label={option.label}
        systemImage={option.value === value ? 'checkmark' : VIEW_SYMBOLS[option.icon]}
        onPress={() => onChange?.(option.value)} />)}
    </Menu>
  </Host>;
}
