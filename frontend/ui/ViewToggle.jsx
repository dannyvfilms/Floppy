import React, { useRef, useState } from 'react';
import { Pressable, StyleSheet, useWindowDimensions, View } from 'react-native';
import { DropdownItem, DropdownMenu } from './DropdownMenu';
import { Icon } from './Icon';
import { actionIcons } from './actionIcons';

// The layout switch beside the shared filter bar. Options are { value, label, icon } where icon is an
// actionIcons key; the owner decides which layouts exist. Wide screens show one icon per layout. Narrow ones
// show the current layout's icon as a menu button, so the filters and the switch always share one line.
export function ViewToggle({ options = [], value, label = 'View', closeLabel = 'Close', palette = {}, renderMenu, onChange }) {
  const { width } = useWindowDimensions();
  const trigger = useRef(null);
  const [anchor, setAnchor] = useState(null);
  const accent = palette.primary || palette.accentStrong || palette.accent;
  const track = palette.surfaceStrong || palette.surface;
  const active = palette.primaryText || palette.accentText || palette.accentContrast || palette.text;
  const idle = palette.textSecondary || palette.text;
  const current = options.find(option => option.value === value) || options[0];
  if (!current) return null;

  if (width < 720) {
    const name = `${label}: ${current.label}`;
    if (renderMenu) return renderMenu({ label: name, options, value: current.value, color: idle, onChange });
    const close = () => setAnchor(null);
    return <>
      <Pressable ref={trigger} accessibilityRole="button" accessibilityLabel={name}
        accessibilityState={{ expanded: Boolean(anchor) }}
        onPress={() => trigger.current?.measureInWindow((x, y, w, h) => setAnchor({ x, y, width: w, height: h }))}
        style={({ pressed }) => [styles.trigger, pressed && styles.pressed]}>
        <Icon spec={actionIcons[current.icon]} size={20} color={idle} />
        <View style={[styles.caret, { borderTopColor: idle }]} />
      </Pressable>
      <DropdownMenu open={Boolean(anchor)} onClose={close} anchor={anchor} closeLabel={closeLabel} palette={palette}
        preferredWidth={200} estimatedHeight={options.length * 44 + 8}>
        {options.map(option => <DropdownItem key={option.value} accessibilityRole="radio" selectionGutter iconSlot
          label={option.label} checked={option.value === current.value} palette={palette}
          icon={<Icon spec={actionIcons[option.icon]} size={18} color={idle} />}
          onPress={() => { close(); onChange?.(option.value); }} />)}
      </DropdownMenu>
    </>;
  }

  return <View accessibilityLabel={label} style={[styles.group, { backgroundColor: track }]}>
    {options.map(option => {
      const selected = option.value === value;
      return <Pressable
        key={option.value}
        accessibilityRole="button"
        accessibilityLabel={option.label}
        accessibilityState={{ selected }}
        aria-pressed={selected}
        onPress={() => onChange?.(option.value)}
        style={[styles.item, selected && { backgroundColor: accent }]}>
        <Icon spec={actionIcons[option.icon]} size={20} color={selected ? active : idle} />
      </Pressable>;
    })}
  </View>;
}

const styles = StyleSheet.create({
  group: { flexDirection: 'row', alignItems: 'center', borderRadius: 8, overflow: 'hidden' },
  item: { width: 36, height: 36, alignItems: 'center', justifyContent: 'center' },
  trigger: { minWidth: 44, height: 44, flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6 },
  pressed: { opacity: 0.72 },
  caret: { width: 0, height: 0, borderLeftWidth: 5, borderRightWidth: 5, borderTopWidth: 6,
    borderLeftColor: 'transparent', borderRightColor: 'transparent' },
});
