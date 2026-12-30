import React, { useRef, useState } from 'react';
import { Pressable, ScrollView, Text, View } from 'react-native';
import { actionIcons } from './actionIcons';
import { DropdownItem, DropdownMenu } from './DropdownMenu';
import { Icon } from './Icon';
import { uiMessage, uiText } from './uiText';
import { themePalette } from './themePalette';

const menuColors = themePalette(['surfaceMuted'], {
  overlay: 'rgba(0, 0, 0, 0.4)',
});

/**
 * A season page's "Season N" title that opens the show's other seasons.
 * Presentation only: each adapter supplies the label, the seasons (`key`, `number`,
 * optional `label` and `detail`) and what choosing one does. The web adapter
 * navigates in place; native opens the season's detail screen.
 */
export function SeasonPicker({ label, options = [], currentKey, palette, textStyle, align = 'center',
  accessibilityLabel = uiText('Select season'), closeLabel = uiText('Close'), onSelect }) {
  const trigger = useRef(null);
  const [anchor, setAnchor] = useState(null);
  const colors = { ...menuColors, ...palette };
  if (!label) return null;
  const choosable = options.length > 0;
  const open = () => {
    if (!trigger.current?.measureInWindow) { setAnchor({ x: 0, y: 0, width: 0, height: 0 }); return; }
    trigger.current.measureInWindow((x, y, width, height) => setAnchor({ x, y, width, height }));
  };
  const close = () => setAnchor(null);
  const color = textStyle?.color || colors.textSecondary;
  return <View style={{ alignItems: align }}>
    <Pressable ref={trigger} accessibilityRole="button" accessibilityLabel={accessibilityLabel}
      accessibilityState={{ expanded: Boolean(anchor) }} aria-haspopup="listbox"
      onPress={open} disabled={!choosable} style={{ flexDirection: 'row', alignItems: 'center', gap: 4 }}>
      <Text style={textStyle}>{label}</Text>
      {choosable ? <View style={anchor ? { transform: [{ rotate: '180deg' }] } : undefined}>
        <Icon spec={actionIcons.chevronDown} color={color} size={16}>{'\u2304'}</Icon>
      </View> : null}
    </Pressable>
    <DropdownMenu open={Boolean(anchor)} onClose={close} palette={colors} closeLabel={closeLabel}
      anchor={anchor} align="start" estimatedHeight={Math.min(300, 56 * options.length)}>
      <ScrollView>{options.map(season => <DropdownItem key={season.key} palette={colors} selectionGutter
        label={season.label || (season.number === 0 ? uiText('Specials') : uiMessage('Season %(value_1)s', season.number))}
        description={season.detail} checked={season.key === currentKey} selected={season.key === currentKey}
        onPress={() => { close(); onSelect?.(season); }} />)}</ScrollView>
    </DropdownMenu>
  </View>;
}
