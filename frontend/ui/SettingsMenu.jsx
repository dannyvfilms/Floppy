import { uiText } from './uiText';
import React, { useRef, useState } from 'react';
import { View } from 'react-native';
import { Button } from './Button';
import { DropdownHeading, DropdownItem, DropdownMenu, DropdownSeparator } from './DropdownMenu';
import { Icon } from './Icon';
import { actionIcons } from './actionIcons';

const FALLBACK_PALETTE = {
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#52525b',
  text: '#f4f4f5',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  overlay: 'rgba(0, 0, 0, 0.55)',
};

/**
 * A square icon button and its menu, on the app's standard dropdown (`DropdownMenu`, the same popover the
 * Search media type and the sidebar options use): the settings gear, or with `icon` another trigger such as
 * "more". Rows are `{ label, icon, onSelect, detail?, disabled?, danger?, role?, checked?, selectionGutter? }`,
 * `{ heading }` or `{ separator: true }`. `items` may be a function, read each time the menu opens, so
 * a page that owns the state (the web's Alpine scope) always shows the current labels.
 */
export function SettingsMenu({ label = uiText('View settings'), items, palette, closeLabel = uiText('Close menu'), testID,
  icon = actionIcons.settings }) {
  const [open, setOpen] = useState(false);
  const [anchor, setAnchor] = useState(null);
  const trigger = useRef(null);
  const colors = { ...FALLBACK_PALETTE, ...palette };
  const rows = open ? (typeof items === 'function' ? items() : items) : [];

  function show() {
    if (trigger.current?.measureInWindow) {
      trigger.current.measureInWindow((x, y, width, height) => { setAnchor({ x, y, width, height }); setOpen(true); });
    } else { setAnchor(null); setOpen(true); }
  }

  return <View testID={testID}>
    <View ref={trigger} collapsable={false}>
      <Button tone="surface" iconOnly accessibilityLabel={label} expanded={open} onPress={show}
        palette={{ ...colors, radius: 6 }}>
        <Icon spec={icon} size={20} color={colors.textSecondary} />
      </Button>
    </View>
    <DropdownMenu open={open} anchor={anchor} palette={colors} closeLabel={closeLabel}
      estimatedHeight={rows.length * 40 + 8} onClose={() => setOpen(false)}>
      {rows.map((row, index) => {
        if (row.separator) return <DropdownSeparator key={`separator-${index}`} palette={colors} />;
        if (row.heading) return <DropdownHeading key={`heading-${row.heading}`} palette={colors}>{row.heading}</DropdownHeading>;
        return <DropdownItem key={row.key || row.label} label={row.label} detail={row.detail} disabled={row.disabled}
          accessibilityRole={row.role} checked={row.checked} danger={row.danger} selectionGutter={row.selectionGutter}
          onPress={() => { setOpen(false); row.onSelect?.(); }}
          palette={colors}
          icon={row.icon ? <Icon spec={row.icon} size={16} color={colors.textSecondary} /> : null} />;
      })}
    </DropdownMenu>
  </View>;
}
