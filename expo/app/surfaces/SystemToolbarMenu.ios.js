import React from 'react';
import { StyleSheet, Text as SizerText, View } from 'react-native';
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

const CHIP_PADDING = 12;

// iOS only: a system menu sizes to its own text, so it would run over its neighbours on the one-line toolbar.
// The hidden label takes the room the row can give, and the menu fills it and shortens its name to fit.
export default function SystemToolbarMenu({ value, label, items, color, caret = true, isDisabled = false, chip = false }) {
  return <View style={[styles.trigger, chip && styles.chip]}>
    <SizerText accessible={false} accessibilityElementsHidden allowFontScaling={false} numberOfLines={1}
      style={styles.sizer}>{value}</SizerText>
    {caret ? <View style={styles.caret} /> : null}
    <Host style={StyleSheet.absoluteFill}>
      <Menu modifiers={[buttonStyle('plain'), menuIndicator('hidden'), menuOrder('fixed'), accessibilityLabel(label),
        disabled(isDisabled)]}
        label={<HStack spacing={6} modifiers={[...(chip ? [padding({ horizontal: CHIP_PADDING })] : []),
          frame({ maxWidth: Infinity, minHeight: chip ? 32 : 36, alignment: 'leading' })]}>
          <Text modifiers={[font({ size: 14 }), lineLimit(1), foregroundStyle(color)]}>{value}</Text>
          {caret ? <Image systemName="arrowtriangle.down.fill" size={8} color={color} /> : null}
        </HStack>}>
        {items.map(row)}
      </Menu>
    </Host>
  </View>;
}

const styles = StyleSheet.create({
  trigger: { height: 36, flexDirection: 'row', alignItems: 'center', minWidth: 0 },
  // The menu covers the padding too, so the whole chip opens it.
  chip: { height: 32, paddingHorizontal: CHIP_PADDING },
  // Rounded up, so a name that fits is never shortened by a fraction of a point.
  sizer: { fontSize: 14, flexShrink: 1, minWidth: 0, paddingRight: 2, opacity: 0 },
  caret: { width: 16, flexShrink: 0 },
});

// The keyboard fields a system menu cannot host (ranges, text rules) open in the app's native sheet.
SystemToolbarMenu.Sheet = function FilterSheet({ open, title, onClose, children, palette }) {
  return <AdaptivePresentationSheet isPresented={open} onDismiss={onClose} onClose={onClose} title={title}
    containerColor={palette.surfaceStrong} titleColor={palette.text}>
    <SheetBodyScrollView contentContainerStyle={{ paddingHorizontal: 16, paddingBottom: 16 }}>{children}</SheetBodyScrollView>
  </AdaptivePresentationSheet>;
};
