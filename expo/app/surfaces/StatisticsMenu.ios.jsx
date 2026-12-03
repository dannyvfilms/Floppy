import React from 'react';
import { StyleSheet, View } from 'react-native';
import { Stack } from 'expo-router';
import { useVerticalBarEdgeIOS } from 'expo-status-bar';
import { useDevicePose } from '../data/useDevicePose';
import { Button, Divider, Host, HStack, Image, Menu, Text } from '@expo/ui/swift-ui';
import {
  accessibilityIdentifier, accessibilityLabel, buttonStyle, disabled, font, foregroundStyle,
  contentShape, frame, lineLimit, menuActionDismissBehavior, menuIndicator, menuOrder, padding, shapes,
} from '@expo/ui/swift-ui/modifiers';

const symbols = { calendar: 'calendar', funnel: 'line.3.horizontal.decrease' };
const quickRanges = new Set(['Last 7 Days', 'This Month', 'This Year']);

function groupRanges(items) {
  // Keep the current range, Custom range and Compare within reach on short rails.
  const extra = items.filter(item => !item.checked && !quickRanges.has(item.value) && item.value !== 'custom');
  return {
    extra,
    primary: items.filter(item => item.value !== 'custom' && !extra.includes(item)),
    custom: items.find(item => item.value === 'custom'),
  };
}

export function useStatisticsRail() {
  const pose = useDevicePose();
  const edge = useVerticalBarEdgeIOS();
  // Expo Go can report the Duo hinge without the vertical status bar trait.
  return pose.hasHinge || edge ? StatisticsRailControls : null;
}

function StatisticsRailControls({ range, media, refresh, palette, onOpenPreferences }) {
  const { primary, extra, custom } = groupRanges(range.items);
  // The native bottom toolbar closes the menu when the selection changes.
  // Reopening the filter shows the latest checkmarks for further selections.
  const action = item => <Stack.Toolbar.MenuAction key={item.value} isOn={item.checked}
    disabled={item.disabled} onPress={item.onPress}>{item.label}</Stack.Toolbar.MenuAction>;

  // One native toolbar owns the rail. Preferences keeps its separate glass
  // background and the three Statistics controls share their own background.
  return <Stack.Toolbar placement="bottom">
    <Stack.Toolbar.Spacer />
    <Stack.Toolbar.Menu icon={symbols.calendar} accessibilityLabel={range.accessibilityLabel} tintColor={palette.text}>
      {primary.map(action)}
      {extra.length ? <Stack.Toolbar.Menu title="More ranges">{extra.map(action)}</Stack.Toolbar.Menu> : null}
      {custom ? action(custom) : null}
      {range.footer ? <Stack.Toolbar.Menu inline>
        <Stack.Toolbar.Menu title={range.footer.detail ? `${range.footer.label} ${range.footer.detail}` : range.footer.label}>
          {range.footer.items.map(action)}
        </Stack.Toolbar.Menu>
      </Stack.Toolbar.Menu> : null}
    </Stack.Toolbar.Menu>
    <Stack.Toolbar.Menu icon={symbols.funnel} accessibilityLabel={media.accessibilityLabel} tintColor={palette.text}>
      {media.items.map(action)}
    </Stack.Toolbar.Menu>
    <Stack.Toolbar.Button {...refresh} icon="arrow.clockwise" tintColor={palette.text} />
    {onOpenPreferences ? <Stack.Toolbar.Spacer width={8} sharesBackground={false} /> : null}
    {onOpenPreferences ? <Stack.Toolbar.Button icon="slider.vertical.3" separateBackground
      accessibilityLabel="Statistics preferences" tintColor={palette.text} onPress={onOpenPreferences} /> : null}
  </Stack.Toolbar>;
}

// SwiftUI supplies the system Liquid Glass menu on supported iOS versions.
export default function StatisticsMenu({ id, label, accessibilityLabel: spokenLabel, icon, iconOnly, items, footer, palette }) {
  // The compact system menu needs only the option name and its selection mark.
  const row = item => <Button key={item.value} label={item.label}
    systemImage={item.checked ? 'checkmark' : undefined} onPress={item.onPress}
    modifiers={[disabled(Boolean(item.disabled)), ...(item.keepOpen ? [menuActionDismissBehavior('disabled')] : [])]} />;

  const { extra: extraRanges, primary: primaryItems, custom: customRange } = id === 'range'
    ? groupRanges(items) : { extra: [], primary: items, custom: null };
  return <View style={[styles.trigger, { backgroundColor: palette.surface, borderColor: palette.border }]}>
    <Host style={styles.host}>
      <Menu modifiers={[buttonStyle('plain'), menuIndicator('hidden'), menuOrder('fixed'),
        accessibilityLabel(spokenLabel), accessibilityIdentifier(`stats-${id}-trigger`)]}
        label={<HStack spacing={8} modifiers={[frame({ height: 42 }), frame({ maxWidth: Infinity }),
          padding({ horizontal: iconOnly ? 0 : 11 }), contentShape(shapes.rectangle())]}>
          {icon ? <Image systemName={symbols[icon]} size={18} color={palette.link} /> : null}
          {!iconOnly ? <>
            <Text modifiers={[font({ size: 16, weight: 'semibold' }), foregroundStyle(palette.text),
              lineLimit(1), frame({ maxWidth: Infinity, alignment: 'leading' })]}>{label}</Text>
            <Image systemName='chevron.down' size={12} color={palette.textMuted} />
          </> : null}
        </HStack>}>
        {primaryItems.map(row)}
        {extraRanges.length ? <Menu label="More ranges" modifiers={[menuOrder('fixed')]}>{extraRanges.map(row)}</Menu> : null}
        {customRange ? row(customRange) : null}
        {footer ? <Divider /> : null}
        {footer ? <Menu label={footer.detail ? `${footer.label} ${footer.detail}` : footer.label}
          modifiers={[menuOrder('fixed')]}>{footer.items.map(row)}</Menu> : null}
      </Menu>
    </Host>
  </View>;
}

const styles = StyleSheet.create({
  trigger: { height: 44, borderRadius: 8, borderWidth: 1 },
  host: { flex: 1 },
});
