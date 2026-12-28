import React from 'react';
import { ActivityIndicator, Alert, StyleSheet, View } from 'react-native';
import { Stack } from 'expo-router';
import { useVerticalBarEdgeIOS } from 'expo-status-bar';
import { GlassView, isLiquidGlassAvailable } from 'expo-glass-effect';
import { useDevicePose } from '../data/useDevicePose';
import { Button, Divider, Host, HStack, Image, Menu, Picker, Section, Text } from '@expo/ui/swift-ui';
import {
  accessibilityIdentifier, accessibilityLabel, buttonStyle, disabled, font, foregroundStyle,
  contentShape, fixedSize, frame, lineLimit, menuActionDismissBehavior, menuIndicator, menuOrder, padding, pickerStyle, shapes, tag,
} from '@expo/ui/swift-ui/modifiers';

const symbols = { calendar: 'calendar', funnel: 'line.3.horizontal.decrease', settings: 'gearshape' };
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

function StatisticsRailControls({ range, media, exporter, refresh, palette, onOpenPreferences }) {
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
    {exporter ? (exporter.busy
      ? <Stack.Toolbar.View><ActivityIndicator accessibilityLabel={exporter.accessibilityLabel} color={palette.text} /></Stack.Toolbar.View>
      : <Stack.Toolbar.Menu icon="square.and.arrow.up" accessibilityLabel={exporter.accessibilityLabel} tintColor={palette.text}>
        {exporter.items.map(item => <Stack.Toolbar.MenuAction key={item.value} disabled={item.disabled}
          onPress={item.onPress}>{item.label}</Stack.Toolbar.MenuAction>)}
      </Stack.Toolbar.Menu>) : null}
    {refresh.busy
      ? <Stack.Toolbar.View><ActivityIndicator accessibilityLabel={refresh.accessibilityLabel} color={palette.text} /></Stack.Toolbar.View>
      : <Stack.Toolbar.Button accessibilityLabel={refresh.accessibilityLabel} disabled={refresh.disabled}
        onPress={refresh.onPress} icon="arrow.clockwise" tintColor={palette.text} />}
    {onOpenPreferences ? <Stack.Toolbar.Spacer width={8} sharesBackground={false} /> : null}
    {onOpenPreferences ? <Stack.Toolbar.Button icon="slider.vertical.3" separateBackground
      accessibilityLabel="Statistics preferences" tintColor={palette.text} onPress={onOpenPreferences} /> : null}
  </Stack.Toolbar>;
}

// SwiftUI supplies the system Liquid Glass menu on supported iOS versions.
export default function StatisticsMenu({ id, label, accessibilityLabel: spokenLabel, icon, iconOnly, items, footer, palette, compact }) {
  // The compact system menu needs only the option name and its selection mark.
  const row = item => <Button key={item.value} label={item.label}
    systemImage={item.checked ? 'checkmark' : undefined} onPress={item.onPress}
    modifiers={[disabled(Boolean(item.disabled)), ...(item.keepOpen ? [menuActionDismissBehavior('disabled')] : [])]} />;

  const { extra: extraRanges, primary: primaryItems, custom: customRange } = id === 'range'
    ? groupRanges(items) : { extra: [], primary: items, custom: null };
  // A system menu has no tooltip, so a grouped menu's explanation is a row that opens an alert.
  const grouped = list => {
    const sections = [];
    list.forEach(item => {
      if (item.heading) sections.push({ ...item, rows: [] });
      else if (item.separator) sections.push({ value: item.value, divider: true, rows: [] });
      else if (sections.length) sections[sections.length - 1].rows.push(item);
      else sections.push({ value: item.value, rows: [item] });
    });
    return sections.map(section => <React.Fragment key={section.value}>
      {section.divider ? <Divider /> : null}
      {section.heading ? <Section title={section.heading}>
        {section.rows.map(row)}
        {section.info ? <Button label={section.infoLabel} systemImage="info.circle"
          onPress={() => Alert.alert(section.infoLabel, section.info)} /> : null}
      </Section> : section.rows.map(row)}
    </React.Fragment>);
  };
  const chipSize = compact && { width: Math.max(86, Math.min(154, label.length * 8 + 32)) };
  const menu = (
    <Host style={styles.host}>
      <Menu modifiers={[buttonStyle('plain'), menuIndicator('hidden'), menuOrder('fixed'),
        accessibilityLabel(spokenLabel), accessibilityIdentifier(`stats-${id}-trigger`)]}
        label={<HStack spacing={compact ? 4 : 8} modifiers={[frame({ height: compact ? 34 : 42 }), frame({ maxWidth: Infinity }),
          padding({ horizontal: iconOnly ? 0 : compact ? 8 : 11 }), contentShape(shapes.rectangle())]}>
          {icon ? <Image systemName={symbols[icon]} size={18} color={palette.link} /> : null}
          {!iconOnly ? <>
            <Text modifiers={[font({ size: compact ? 12 : 16, weight: 'semibold' }), foregroundStyle(palette.text),
              lineLimit(1), compact ? fixedSize({ horizontal: true }) : frame({ maxWidth: Infinity, alignment: 'leading' })]}>{label}</Text>
            <Image systemName='chevron.down' size={12} color={palette.textMuted} />
          </> : null}
        </HStack>}>
        {compact ? <Picker label={spokenLabel} selection={items.find(item => item.checked)?.value}
          onSelectionChange={value => items.find(item => item.value === value)?.onPress()}
          modifiers={[pickerStyle('inline')]}>
          {items.map(item => <Text key={item.value} modifiers={[tag(item.value)]}>{item.label}</Text>)}
        </Picker> : grouped(primaryItems)}
        {extraRanges.length ? <Menu label="More ranges" modifiers={[menuOrder('fixed')]}>{extraRanges.map(row)}</Menu> : null}
        {customRange ? row(customRange) : null}
        {footer ? <Divider /> : null}
        {footer ? <Menu label={footer.detail ? `${footer.label} ${footer.detail}` : footer.label}
          modifiers={[menuOrder('fixed')]}>{footer.items.map(row)}</Menu> : null}
      </Menu>
    </Host>
  );
  // iOS supplies a system glass surface; native versions without it keep the same touch target.
  if (compact && isLiquidGlassAvailable()) {
    return <GlassView isInteractive glassEffectStyle="regular" style={[styles.compact, chipSize]}>{menu}</GlassView>;
  }
  return <View style={[styles.trigger, compact && styles.compact, chipSize,
    { backgroundColor: palette.surface, borderColor: palette.border }]}>{menu}</View>;
}

const styles = StyleSheet.create({
  trigger: { height: 44, borderRadius: 8, borderWidth: 1 },
  compact: { height: 34, borderRadius: 17 },
  host: { flex: 1 },
});
