import React, { useContext, useRef, useState } from 'react';
import { Animated, Pressable, StyleSheet, Text, TextInput, View, useWindowDimensions } from 'react-native';
import { Modal } from './Modal';
import { DROPDOWN, dropdownPlacement } from './dropdownMetrics';
import { DropdownInsetsContext, KeyboardOverlapContext } from './keyboardOverlapContext';

// Anchor coordinates are in the window, while a sheet's modal host is local to
// the sheet. Measure the host so the same menu positions correctly in both.
export function DropdownMenu({ open, onClose, children, palette, closeLabel, anchor,
  estimatedHeight = 112, align = 'end', layerProps, preferredWidth = DROPDOWN.width, onRequestClose }) {
  // A caller may clear the anchor in the same update that closes the menu. It must close the way it opened:
  // switching to the fade animation while closing flashes a dark overlay across the page and leaves a layer
  // over it that swallows clicks until the fade ends.
  const openedAnchored = useRef(false);
  if (open) openedAnchored.current = Boolean(anchor);
  const anchored = open ? Boolean(anchor) : openedAnchored.current;
  return <Modal transparent visible={open} animationType={anchored ? 'none' : 'fade'}
    // Escape and Android Back may step up one menu level; a press outside always closes.
    onRequestClose={onRequestClose || onClose} singleEscape={Boolean(onRequestClose)}>
    <DropdownMenuContent {...{ onClose, children, palette, closeLabel, anchor, estimatedHeight, align, layerProps, preferredWidth }} />
  </Modal>;
}

// Keep keyboard-driven layout inside the modal host: Duo registers modal children in a separate
// commit, which would otherwise consume the keyboard's LayoutAnimation before the menu resizes.
function DropdownMenuContent({ onClose, children, palette, closeLabel, anchor, estimatedHeight, align, layerProps, preferredWidth }) {
  const viewport = useWindowDimensions();
  const host = useRef(null);
  const [bounds, setBounds] = useState(null);
  const dropdown = Boolean(anchor);
  const inset = useContext(DropdownInsetsContext);
  const useKeyboardOverlap = useContext(KeyboardOverlapContext);
  const keyboard = useKeyboardOverlap(true);
  const width = bounds?.width || viewport.width;
  const fullHeight = bounds?.height || viewport.height;
  // Placement ignores the keyboard, so opening it never moves the menu: the top stays where it was and only
  // the bottom comes up, the menu getting shorter and scrolling (the Search suggestions fit the same way).
  const menuWidth = Math.min(preferredWidth, width - inset.left - inset.right - 16);
  const placement = anchor ? dropdownPlacement(anchor, { ...(bounds || { x: 0, y: 0 }), width, height: fullHeight }, estimatedHeight, menuWidth, align, inset) : null;
  const baseRoom = placement?.top != null ? fullHeight - inset.bottom - placement.top - 8
    : placement?.bottom != null ? fullHeight - placement.bottom - 8 : fullHeight - 16;
  const overlap = placement?.bottom != null ? 0 : keyboard;
  const room = typeof overlap === 'number' ? Math.max(80, baseRoom - overlap)
    : overlap.interpolate({ inputRange: [0, Math.max(1, baseRoom - 80)], outputRange: [Math.max(80, baseRoom), 80], extrapolate: 'clamp' });
  const paddingBottom = typeof keyboard === 'number' ? 24 + keyboard : Animated.add(24, keyboard);
  // An anchored menu is placed at window coordinates inside the safe area, so the web's rail-safe border skips it.
  return <Animated.View ref={host} {...layerProps} testID={dropdown ? 'anchored-menu' : layerProps?.testID} style={dropdown ? StyleSheet.absoluteFill : [styles.modalRoot, { paddingBottom }]}
      onLayout={() => host.current?.measureInWindow?.((hostX, hostY, hostWidth, hostHeight) => {
        setBounds(current => current?.x === hostX && current?.y === hostY && current?.width === hostWidth && current?.height === hostHeight
          ? current : { x: hostX, y: hostY, width: hostWidth, height: hostHeight });
      })}>
      <Pressable accessibilityRole="button" accessibilityLabel={closeLabel} onPress={onClose}
        style={[StyleSheet.absoluteFill, dropdown ? null : { backgroundColor: palette.overlay }]} />
      <Animated.View accessibilityViewIsModal style={[styles.menu, dropdown && [styles.popover, placement], {
        width: menuWidth, maxHeight: room, backgroundColor: dropdown ? palette.surface : palette.surfaceStrong,
        borderColor: palette.border,
      }]}>{children}</Animated.View>
    </Animated.View>;
}

// One row of an app dropdown: the sidebar options, the Search media type and the library settings menu all
// draw it, so their size, spacing, colours and hover match. The row owns its colours (text, muted detail and
// the surface-muted hover/selected background) and reads them from the caller's palette; a caller only adds
// `danger` for a destructive row. `icon` is an already-rendered node (each platform supplies its own glyph).
//
// Slots, left to right, each a separate semantic position the row owns (never the caller):
//   selection gutter | icon slot | label | secondary value | disclosure chevron
// `selectionGutter` reserves the gutter and draws the checkmark in it when `checked`. Pass it on EVERY peer
// row of a group of values (see `dropdownRowLayout`), including when none is checked, so a row's label does not
// move when it is selected. `iconSlot` reserves the icon slot the same way; a row without an `icon` draws
// `fallbackIcon` there. The secondary value and the chevron are trailing: the chevron is always the last thing.
// `linkProps` (web: href) keeps a row that navigates a real link, so it can open in a new tab.
// Without `selectionGutter` a checked row keeps the legacy trailing checkmark (existing consumers, to be moved).
export function DropdownItem({ label, icon, fallbackIcon, detail, description, chevron = false, checked = false, selected = false, disabled = false, danger = false, onPress, palette,
  numberOfLines, accessibilityRole = 'menuitem', testID, selectionGutter = false, iconSlot = false,
  optionId, shortcut, linkProps }) {
  const color = danger ? palette.danger : palette.textSecondary;
  const checkable = accessibilityRole === 'checkbox' || accessibilityRole === 'radio';
  // `icon` is a rendered node. A spec object (the shape `Icon` takes) is not one and would crash the row, so it is ignored.
  const leading = (React.isValidElement(icon) ? icon : null) || (iconSlot ? fallbackIcon : null);
  return <Pressable accessibilityRole={accessibilityRole} accessibilityLabel={label}
    nativeID={optionId} role={optionId ? 'option' : undefined} aria-selected={optionId ? selected : undefined}
    aria-checked={checkable ? checked : undefined}
    accessibilityState={{ disabled, selected, ...(checkable ? { checked } : {}) }} disabled={disabled} onPress={onPress} testID={testID} {...linkProps}
    style={({ hovered, pressed }) => [styles.item, shortcut && { borderTopWidth: 1, borderTopColor: palette.border },
      (hovered || pressed || selected) && !disabled && { backgroundColor: palette.surfaceMuted },
      disabled && { opacity: 0.5 }]}>
    {selectionGutter ? <View accessible={false} style={styles.gutter}>
      {checked ? <Text accessible={false} style={[styles.check, { color: palette.accent || palette.textSecondary }]}>✓</Text> : null}
    </View> : null}
    {iconSlot ? <View accessible={false} style={styles.iconSlot}>{leading}</View> : leading}
    {description ? <View style={styles.itemBody}>
      <Text numberOfLines={numberOfLines} style={[styles.itemText, { color }]}>{label}</Text>
      {/* A second line for facts too long to trail the label (a release's date, country and format). */}
      <Text style={[styles.itemSubtitle, { color: palette.textMuted }]}>{description}</Text>
    </View> : <Text numberOfLines={numberOfLines} style={[styles.itemText, { color }]}>{label}</Text>}
    {shortcut ? <Text style={[styles.keycap, { color: palette.textMuted, borderColor: palette.border }]}>{shortcut}</Text> : null}
    {detail ? <Text style={[styles.itemDetail, { color: palette.textMuted }]}>{detail}</Text> : null}
    {checked && !selectionGutter ? <Text accessible={false} style={[styles.itemDetail, { color: palette.accent || palette.textSecondary }]}>✓</Text> : null}
    {chevron ? <Text accessible={false} style={[styles.chevron, !detail && styles.chevronTrailing, { color: palette.textMuted }]}>›</Text> : null}
  </Pressable>;
}

// The first row of a level one deeper than the menu's root: it names the level and goes back up. A menu
// goes a level deeper with a `chevron` row (a multi-select, say) whose press swaps the menu's rows for that
// level's rows, led by this one.
export function DropdownBackItem({ label, onPress, palette }) {
  return <DropdownItem label={label} accessibilityRole="button" onPress={onPress} palette={palette}
    icon={<Text accessible={false} style={[styles.back, { color: palette.textMuted }]}>‹</Text>} />;
}

// The quiet rule between groups of rows: the collection Summary divider (muted text colour at 40%).
export function DropdownSeparator({ palette }) {
  return <View accessibilityRole="none" style={[styles.separator, { backgroundColor: palette.textMuted }]} />;
}

// A labelled text field inside a menu level (a search box, a range's From and To).
export function DropdownField({ label, palette, inSheet = false, ...input }) {
  return <View style={inSheet ? styles.sheetField : styles.field}>
    {label ? <Text style={[styles.fieldLabel, inSheet && styles.sheetFieldLabel, { color: palette.textMuted }]}>{label}</Text> : null}
    <TextInput accessibilityLabel={input.accessibilityLabel || label} placeholderTextColor={palette.textMuted}
      {...input} style={[styles.input, inSheet && styles.sheetInput, {
        color: palette.text, borderColor: palette.border, backgroundColor: palette.background || palette.surfaceStrong,
      }]} />
  </View>;
}

export function DropdownHeading({ children, palette }) {
  return <Text accessibilityRole="header" style={[styles.heading, { color: palette.textMuted }]}>{children}</Text>;
}

const styles = StyleSheet.create({
  keycap: { fontSize: 11, borderWidth: 1, borderRadius: 3, paddingHorizontal: 6, paddingVertical: 1, marginLeft: 'auto' },
  item: { flexDirection: 'row', alignItems: 'center', gap: DROPDOWN.itemGap,
    paddingHorizontal: DROPDOWN.itemPaddingHorizontal, paddingVertical: DROPDOWN.itemPaddingVertical },
  itemBody: { flex: 1, minWidth: 0, gap: 2 },
  itemText: { flexShrink: 1, fontSize: DROPDOWN.fontSize },
  itemDetail: { marginLeft: 'auto', maxWidth: '50%', flexShrink: 1, fontSize: 12 },
  itemSubtitle: { fontSize: 12 },
  chevron: { fontSize: 16, lineHeight: 18, width: DROPDOWN.chevronSlot, textAlign: 'right' },
  chevronTrailing: { marginLeft: 'auto' },
  gutter: { width: DROPDOWN.selectionGutter, alignItems: 'center', justifyContent: 'center' },
  check: { fontSize: 14, fontWeight: '700' },
  iconSlot: { width: DROPDOWN.iconSlot, height: DROPDOWN.iconSlot, alignItems: 'center', justifyContent: 'center' },
  field: { gap: 4, paddingHorizontal: DROPDOWN.itemPaddingHorizontal, paddingVertical: 4 },
  fieldLabel: { fontSize: 12 },
  input: { minHeight: 36, paddingHorizontal: 10, borderRadius: 6, borderWidth: 1, fontSize: DROPDOWN.fontSize },
  sheetField: { gap: 6 },
  sheetFieldLabel: { fontWeight: '600' },
  sheetInput: { minHeight: 44, borderRadius: 8 },
  back: { fontSize: 18, lineHeight: 18, width: 16, textAlign: 'center' },
  separator: { height: 1, opacity: 0.4, marginVertical: 4 },
  heading: { fontSize: 12, paddingHorizontal: DROPDOWN.itemPaddingHorizontal, paddingVertical: 8 },
  modalRoot: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 24 },
  menu: { borderRadius: DROPDOWN.radius, borderWidth: 1, paddingVertical: DROPDOWN.paddingVertical },
  popover: { position: 'absolute', shadowColor: '#000', shadowOpacity: 0.35, shadowRadius: 12,
    shadowOffset: { width: 0, height: 6 }, elevation: 8 },
});
