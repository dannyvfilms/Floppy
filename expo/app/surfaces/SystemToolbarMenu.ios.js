import React from 'react';
import { Button, Divider, Host, HStack, Image, Menu, Text, Toggle } from '@expo/ui/swift-ui';
import {
  accessibilityLabel, buttonStyle, disabled, font, foregroundStyle, frame, lineLimit,
  menuActionDismissBehavior, menuIndicator, menuOrder, padding,
} from '@expo/ui/swift-ui/modifiers';
import { AdaptivePresentationSheet } from '../components/AdaptivePresentationSheet';
import { SheetBodyScrollView } from '../components/SheetHost';

// A toolbar trigger on iOS: the system Liquid Glass menu, which places itself under the trigger.
// `items` rows: { key, label, detail?, checked?, keepOpen?, disabled?, onPress?, items?, separator? }.
// A row with `checked` is a toggle (the system draws the checkmark); one with `items` is a submenu.
function row(item) {
  if (item.separator) return <Divider key={item.key} />;
  // A second Text is the system's subtitle line: the row's current value.
  const title = item.detail ? <><Text>{item.label}</Text><Text>{item.detail}</Text></> : null;
  if (item.items) {
    return <Menu key={item.key} label={title || item.label} modifiers={[menuOrder('fixed')]}>{item.items.map(row)}</Menu>;
  }
  const modifiers = [disabled(Boolean(item.disabled)), ...(item.keepOpen ? [menuActionDismissBehavior('disabled')] : [])];
  if (item.checked !== undefined) {
    return <Toggle key={item.key} label={item.label} isOn={item.checked} onIsOnChange={item.onPress} modifiers={modifiers} />;
  }
  return <Button key={item.key} onPress={item.onPress} modifiers={modifiers} {...(title ? {} : { label: item.label })}>{title}</Button>;
}

// The host takes the label's natural width, so a long value needs a set width to be cut short
// (web and Android triggers do this with maxWidth). 8 points is a wide 14-point letter.
const cutTo = (value, maxTextWidth) => (maxTextWidth && String(value).length * 8 > maxTextWidth
  ? [frame({ width: maxTextWidth, alignment: 'leading' })] : []);

export default function SystemToolbarMenu({ value, label, items, color, caret = true, isDisabled = false, maxTextWidth, chip = false }) {
  return <Host matchContents>
    <Menu modifiers={[buttonStyle('plain'), menuIndicator('hidden'), menuOrder('fixed'), accessibilityLabel(label),
      disabled(isDisabled)]}
      label={<HStack spacing={6} modifiers={[frame({ minHeight: chip ? 32 : 36 }), ...(chip ? [padding({ horizontal: 12 })] : [])]}>
        <Text modifiers={[font({ size: 14 }), lineLimit(1), foregroundStyle(color), ...cutTo(value, maxTextWidth)]}>{value}</Text>
        {caret ? <Image systemName="arrowtriangle.down.fill" size={8} color={color} /> : null}
      </HStack>}>
      {items.map(row)}
    </Menu>
  </Host>;
}

// The keyboard fields a system menu cannot host (ranges, text rules) open in the app's native sheet.
SystemToolbarMenu.Sheet = function FilterSheet({ open, title, onClose, children, palette }) {
  return <AdaptivePresentationSheet isPresented={open} onDismiss={onClose} onClose={onClose} title={title}
    containerColor={palette.surfaceStrong} titleColor={palette.text}>
    <SheetBodyScrollView contentContainerStyle={{ paddingHorizontal: 16, paddingBottom: 16 }}>{children}</SheetBodyScrollView>
  </AdaptivePresentationSheet>;
};
