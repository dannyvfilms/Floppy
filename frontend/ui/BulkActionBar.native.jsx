import { uiCount, uiText } from './uiText';
import { Button } from './Button';
import { DropdownHeading, DropdownItem, DropdownMenu, DropdownSeparator } from './DropdownMenu';
import { Icon } from './Icon';
import { IconButton } from './IconButton';
import { actionIcons } from './actionIcons';
import React, { useMemo, useRef, useState } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';

const FALLBACK_PALETTE = {
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#3f3f46',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  accent: '#6366f1',
  danger: '#f87171',
  overlay: 'rgba(0, 0, 0, 0.55)',
};

// The shapes the web toolbar draws for each action.
const iconFor = {
  status: 'circleCheck',
  list: 'listAdd',
  collection: 'cube',
  tag: 'tag',
  game: 'link',
  more: 'ellipsis',
  trash: 'trash',
};

function BulkCommand({ action, disabled, expanded, onOpen, colors }) {
  const trigger = useRef(null);
  const icon = actionIcons[iconFor[action.icon]];
  const press = () => {
    if (!action.items) return action.onSelect?.();
    if (!trigger.current?.measureInWindow) return onOpen({ key: action.key });
    trigger.current.measureInWindow((x, y, width, height) =>
      onOpen({ key: action.key, anchor: { x, y, width, height } }));
  };
  return <View ref={trigger} collapsable={false}>
    {action.showLabel ? <Button label={action.label} icon={icon} tone="surface" palette={colors}
      disabled={disabled} expanded={expanded} onPress={press} />
      : <IconButton label={action.label} icon={icon} size={48} palette={colors}
        tone={action.icon === 'trash' ? 'danger' : 'default'} disabled={disabled} dimmed={disabled}
        expanded={expanded} onPress={press} />}
  </View>;
}

export function BulkActionBar({ count, actions = [], disabled = false, deselectDisabled = false, onDeselect,
  onSelectAll, selectAllDisabled = false, selecting = false, palette = {} }) {
  const [open, setOpen] = useState(null);
  const colors = useMemo(() => ({ ...FALLBACK_PALETTE, ...palette }), [palette]);
  const menu = open && actions.find(action => action.key === open.key);
  const close = () => setOpen(null);
  const choose = handler => { close(); handler?.(); };

  return <View accessibilityRole="toolbar" accessibilityLabel={uiText('Bulk actions')}
    style={[styles.bar, { backgroundColor: colors.surfaceStrong, borderColor: colors.border }]}>
    <View style={styles.head}>
      <View style={styles.count}>
        <Icon spec={actionIcons.checkmark} size={16} color={colors.accent} />
        <Text style={[styles.countText, { color: colors.textSecondary }]}>
          {uiCount('%(count)s item selected', '%(count)s items selected', count)}
        </Text>
      </View>
      <View style={styles.links}>
        {onSelectAll ? <Button label={uiText('Select all matching')} pendingLabel={uiText('Selecting…')}
          tone="surface" busy={selecting} disabled={selectAllDisabled} onPress={onSelectAll} palette={colors} /> : null}
        <Button label={uiText('Deselect All')} icon={actionIcons.x} tone="surface"
          disabled={deselectDisabled} onPress={onDeselect} palette={colors} />
      </View>
    </View>
    <View style={styles.actions}>
      {actions.map(action => <BulkCommand key={action.key} action={action} colors={colors}
        disabled={disabled || action.disabled} expanded={action.items ? menu?.key === action.key : undefined}
        onOpen={setOpen} />)}
    </View>
    <DropdownMenu open={Boolean(menu)} anchor={open?.anchor} closeLabel={uiText('Close actions')}
      onClose={close} palette={colors} estimatedHeight={Math.min(420, ((menu?.items?.length || 0) + 1) * 44)}>
      <DropdownHeading palette={colors}>{menu?.label}</DropdownHeading>
      <ScrollView keyboardShouldPersistTaps="handled">
        {menu?.items?.map((item, index) => {
          if (item.separator) return <DropdownSeparator key={index} palette={colors} />;
          if (item.heading) return <DropdownHeading key={index} palette={colors}>{item.heading}</DropdownHeading>;
          if (item.actions) return <View key={index} style={styles.row}>
            <Text style={[styles.rowLabel, { color: colors.textSecondary }]}>{item.label}</Text>
            <View style={styles.rowActions}>{item.actions.map(choice =>
              <Button key={choice.label} label={choice.label} accessibilityLabel={`${item.label}: ${choice.label}`}
                tone="surface" palette={colors} disabled={disabled || choice.disabled}
                onPress={() => choose(choice.onSelect)} />)}</View>
          </View>;
          return <DropdownItem key={index} label={item.label} palette={colors}
            disabled={disabled || item.disabled} onPress={() => choose(item.onSelect)} />;
        })}
        {!menu?.items?.length && menu?.empty ? <DropdownHeading palette={colors}>{menu.empty}</DropdownHeading> : null}
      </ScrollView>
    </DropdownMenu>
  </View>;
}

const styles = StyleSheet.create({
  bar: { gap: 12, paddingVertical: 12, paddingHorizontal: 16, borderWidth: 1, borderRadius: 10 },
  head: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'flex-start', justifyContent: 'space-between', gap: 8 },
  count: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingTop: 6 },
  links: { gap: 4 },
  countText: { fontSize: 14 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 8 },
  row: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 12, paddingHorizontal: 16, paddingVertical: 8 },
  rowLabel: { flexShrink: 1, fontSize: 14 },
  rowActions: { flexDirection: 'row', flexWrap: 'wrap', gap: 4 },
});
