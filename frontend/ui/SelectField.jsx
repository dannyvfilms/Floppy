import { actionIcons } from './actionIcons';
import { Button } from './Button';
import { Icon } from './Icon';
import { Title } from './Title';
import { Modal } from './Modal';
import { DropdownBackItem, DropdownField, DropdownItem, DropdownMenu } from './DropdownMenu';
import { dropdownRowLayout, filterDropdownOptions, pinDropdownOptions, searchDropdownOptions, toggleDropdownSelection } from './dropdownMetrics';
import React, { useMemo, useRef, useState, useEffect } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { themePalette } from './themePalette';

const defaultPalette = themePalette([
  'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted', 'accent',
  'accentStrong', 'accentText', 'danger', 'overlay', 'disabled',
]);

// Same stroke as templates/app/icons/chevron-down.svg.
const CHEVRON_DOWN = {
  viewBox: '0 0 24 24',
  root: { fill: 'none', stroke: 'currentColor', 'stroke-width': '2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round' },
  children: [{ tag: 'path', attrs: { d: 'm6 9 6 6 6-6' }, children: [] }],
};

const defaultLabels = {
  placeholder: 'Select an option',
  close: 'Close options',
  closeAction: 'Close',
};

/**
 * Shared preference dropdown. The caller owns the value and receives the same
 * `{ target: { name, value } }` change shape as the legacy browser control.
 */
const SEARCHABLE_DIALOG_WIDTH = 320;

export function SelectField({
  label,
  labelHidden = false,
  id,
  name,
  options = [],
  value,
  displayValue,
  onChange,
  disabled = false,
  help,
  error,
  placeholder = defaultLabels.placeholder,
  accessibilityLabel,
  palette = {},
  filter = false,
  leadingIcon,
  iconChevron = false,
  indicator,
  testID,
  triggerStyle,
  triggerTextStyle,
  labelStyle,
  popover = false,
  // Which edge of the field the menu lines up with; a value in a label column uses 'start'.
  menuAlign,
  multiple = false,
  // Opt-in searchable expansion: a row at the foot of the first level (`customLabel`, e.g. "Other Platforms…")
  // opens a second level listing these choices (strings or {value,label})
  // behind a search field. Choosing one sets the field to that actual value;
  // the expansion row itself is never a value. Other selects are unchanged.
  customOptions = [],
  customLabel = 'More…',
  searchPlaceholder = 'Search',
  emptyLabel = 'No results',
  // Drawn in the icon slot of a row that has no `icon` while a peer row has one (identity-logo selectors).
  fallbackIcon,
  // A long list: a search field over the choices (`searchPlaceholder`, `emptyLabel`). In a multi-select the
  // choices made before it opened lead the list; ticking one does not move rows while it stays open.
  searchable = false,
}) {
  const [open, setOpen] = useState(false);
  const [anchor, setAnchor] = useState(null);
  const [level, setLevel] = useState('root');
  const [query, setQuery] = useState('');
  const [pinned, setPinned] = useState([]);
  const trigger = useRef(null);
  const colors = useMemo(() => ({ ...defaultPalette, ...palette }), [palette]);
  const customChoices = useMemo(() => (customOptions || []).map(option =>
    typeof option === 'string' ? { value: option, label: option } : option), [customOptions]);
  const hasCustom = !multiple && customChoices.length > 0;
  const selectedValues = multiple && Array.isArray(value) ? value : [];
  const selected = multiple ? options.filter(option => selectedValues.includes(option.value))
    : options.find(option => option.value === value) || customChoices.find(option => option.value === value);
  const selectedLabel = multiple ? selected.map(option => option.label).join(', ') : selected?.label;
  const labelId = id ? `${id}-label` : undefined;
  const triggerLabel = accessibilityLabel || `${label}: ${selectedLabel || placeholder}`;

  // Every way of closing ends here, so a reopened picker starts at its first level with an empty search.
  useEffect(() => { if (!open) { setLevel('root'); setQuery(''); } }, [open]);
  // The order is fixed at opening, so ticking a row never moves it under the finger.
  useEffect(() => { if (open) setPinned(selectedValues); }, [open]);

  function choose(option) {
    if (option.disabled) return;
    const next = multiple ? toggleDropdownSelection(selectedValues, option.value) : option.value;
    onChange?.({ target: { name, value: next } });
    if (!multiple) setOpen(false);
  }

  // One layout for every level: the selection gutter is reserved on each row whether or not it is checked,
  // and the icon slot on each row when any peer has an identity logo (`dropdownRowLayout`).
  const layout = dropdownRowLayout([...options, ...customChoices]);
  const row = (option, active, key = option.value) => <DropdownItem key={key} label={option.label} icon={option.icon}
    fallbackIcon={fallbackIcon} accessibilityRole={multiple ? 'checkbox' : 'radio'} checked={active}
    disabled={option.disabled || disabled} palette={colors} onPress={() => choose(option)} {...layout} />;

  const customRow = hasCustom ? <DropdownItem key="__custom" label={customLabel} chevron palette={colors}
    onPress={() => setLevel('custom')} selectionGutter iconSlot={layout.iconSlot} /> : null;
  const customResults = hasCustom ? filterDropdownOptions(customChoices, query) : [];
  const customLevel = hasCustom ? <>
    <DropdownBackItem label={label} palette={colors} onPress={() => setLevel('root')} />
    <DropdownField accessibilityLabel={searchPlaceholder} placeholder={searchPlaceholder}
      value={query} onChangeText={setQuery} palette={colors}
      // The web text field keeps Escape to itself, so the menu's own key handler never hears it from here.
      onKeyPress={event => { if (event.nativeEvent.key === 'Escape') setLevel('root'); }} />
    <ScrollView keyboardShouldPersistTaps="handled" style={styles.customResults}>
      {customResults.length ? customResults.map(option => row(option, option.value === value))
        : <Text accessibilityRole="text" style={[styles.empty, { color: colors.textMuted }]}>{emptyLabel}</Text>}
    </ScrollView>
  </> : null;

  // A value chosen from the expanded list is not one of the first-level options; show it there, checked, so the
  // current choice is always visible and checked in the level that opened.
  const expanded = hasCustom && value && !options.some(option => option.value === value)
    ? customChoices.find(option => option.value === value) : null;
  const listed = searchable ? searchDropdownOptions(pinDropdownOptions(options, pinned), query) : options;
  const choices = [...(expanded ? [expanded] : []), ...listed].map(option =>
    row(option, multiple ? selectedValues.includes(option.value) : option.value === value));
  const search = searchable ? <>
    <DropdownField accessibilityLabel={searchPlaceholder} placeholder={searchPlaceholder}
      value={query} onChangeText={setQuery} palette={colors}
      // The web text field keeps Escape to itself, so the menu's own key handler never hears it from here.
      onKeyPress={event => { if (event.nativeEvent.key === 'Escape') setOpen(false); }} />
    {listed.length ? null
      : <Text accessibilityRole="text" style={[styles.empty, { color: colors.textMuted }]}>{emptyLabel}</Text>}
  </> : null;

  return <View style={styles.field} testID={testID}>
    {!labelHidden && <Text nativeID={labelId} style={[styles.label, { color: colors.textMuted }, colors.preferenceCards && { fontSize: 14, lineHeight: 19 }, labelStyle]}>{label}</Text>}
    {help ? <Text style={[styles.help, { color: colors.textMuted }]}>{help}</Text> : null}
    <Pressable ref={trigger}
      accessibilityRole="button"
      accessibilityLabel={triggerLabel}
      accessibilityState={{ expanded: open, disabled }}
      accessibilityHint={labelHidden ? undefined : `Opens ${label} choices`}
      disabled={disabled}
      onPress={() => {
        if (popover && trigger.current?.measureInWindow) {
          trigger.current.measureInWindow((x, y, width, height) => { setAnchor({ x, y, width, height }); setOpen(true); });
        } else { setAnchor(null); setOpen(true); }
      }}
      style={({ pressed }) => [
        styles.trigger,
        filter && styles.filterTrigger,
        {
          backgroundColor: filter ? colors.surfaceStrong : colors.surface,
          borderColor: error ? colors.danger : colors.fieldBorder || colors.border,
          opacity: disabled ? 0.5 : 1,
        },
        pressed && !disabled && { backgroundColor: filter ? colors.surfaceMuted : colors.surfaceStrong },
        triggerStyle,
      ]}>
      {filter && leadingIcon ? <View style={styles.filterIcon}>{leadingIcon}</View> : null}
      <Text numberOfLines={colors.preferenceCards ? undefined : 1} style={[styles.triggerText, { color: filter ? colors.text : colors.textSecondary }, colors.preferenceCards && { lineHeight: 20, textAlign: 'center' }, triggerTextStyle]}>{displayValue ?? (selectedLabel || placeholder)}</Text>
      {indicator || (filter ? <View style={styles.filterChevron}><Icon spec={CHEVRON_DOWN} color={colors.textMuted} size={16} /></View>
        : iconChevron
          ? <View style={styles.chevron}><Icon spec={actionIcons.chevronDown} color={colors.textMuted} size={16} style={{ color: colors.textMuted, fontSize: 14 }}>{'▾'}</Icon></View>
          : <Text style={[styles.chevron, { color: colors.textMuted }]}>▾</Text>)}
    </Pressable>
    {error ? <Text accessibilityRole="alert" style={[styles.error, { color: colors.danger }]}>{error}</Text> : null}
    {/* A long list needs the menu's second level and search field, so such a field always uses the menu. */}
    {popover || hasCustom || searchable ? <DropdownMenu open={open} anchor={anchor} align={menuAlign} closeLabel={defaultLabels.close}
      // Unanchored, the menu is a dialog: give it the same surface as the other fields' dialogs.
      palette={popover ? colors : { ...colors, surfaceStrong: colors.surface }}
      estimatedHeight={Math.min(420, options.length * 40 + 8)} onClose={() => setOpen(false)}
      // The dialog form of a searchable list is wider, so its title and search field fit on one line.
      preferredWidth={searchable && !popover ? SEARCHABLE_DIALOG_WIDTH : undefined}
      // Always passed so one Escape does one thing: without it, the key's release also closes the dialog behind
      // the menu, or the menu that the same press had just stepped back.
      onRequestClose={() => (hasCustom && level === 'custom' ? setLevel('root') : setOpen(false))}>
      {/* Unanchored (the web form), it keeps the title and Close the field's plain dialog has. */}
      {popover ? null : <View style={styles.dialogHeader}>
        <Title size="compact" color={colors.text} style={styles.dialogTitle}>{label}</Title>
        <Button tone="ghost" label={defaultLabels.closeAction}
          accessibilityLabel={`${defaultLabels.closeAction}: ${label}`} onPress={() => setOpen(false)} />
      </View>}
      {hasCustom && level === 'custom' ? customLevel : <>
        {search}
        <ScrollView keyboardShouldPersistTaps="handled">{choices}{customRow}</ScrollView>
      </>}
    </DropdownMenu> : <Modal transparent visible={open} animationType="fade" onRequestClose={() => setOpen(false)}>
      <View style={styles.overlay}>
        <Pressable accessibilityRole="button" accessibilityLabel={defaultLabels.close} onPress={() => setOpen(false)} style={styles.backdrop} />
        <View accessibilityViewIsModal style={[styles.dialog, { backgroundColor: colors.surface, borderColor: colors.border }]}>
          <View style={styles.dialogHeader}>
            <Title size="compact" color={colors.text} style={styles.dialogTitle}>{label}</Title>
            <Pressable accessibilityRole="button" accessibilityLabel={`${defaultLabels.closeAction}: ${label}`}
              onPress={() => setOpen(false)} style={({ pressed }) => [styles.close, pressed && { opacity: 0.7 }]}>
              <Text style={[styles.closeText, { color: colors.accent }]}>{defaultLabels.closeAction}</Text>
            </Pressable>
          </View>
          <ScrollView style={styles.options} keyboardShouldPersistTaps="handled">
            {choices}
          </ScrollView>
        </View>
      </View>
    </Modal>}
  </View>;
}

const styles = StyleSheet.create({
  field: { gap: 4 },
  label: { fontSize: 12, fontWeight: '600' },
  help: { fontSize: 12, lineHeight: 17 },
  trigger: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
    borderWidth: 1,
    borderRadius: 8,
    paddingHorizontal: 12,
    paddingVertical: 9,
  },
  filterTrigger: { minHeight: 40, paddingLeft: 16, paddingRight: 40, borderRadius: 6 },
  filterIcon: { width: 16, height: 16, alignItems: 'center', justifyContent: 'center' },
  filterChevron: { position: 'absolute', right: 12 },
  triggerText: { flexShrink: 1, fontSize: 14 },
  chevron: { fontSize: 14 },
  error: { fontSize: 12, lineHeight: 17 },
  overlay: { flex: 1, justifyContent: 'center', padding: 16 },
  backdrop: { position: 'absolute', top: 0, right: 0, bottom: 0, left: 0, backgroundColor: 'rgba(0, 0, 0, 0.55)' },
  dialog: { width: '100%', maxWidth: 300, alignSelf: 'center', maxHeight: '80%',
    borderWidth: 1, borderRadius: 12, paddingVertical: 8 },
  dialogHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12, paddingHorizontal: 16, paddingBottom: 8 },
  dialogTitle: { flexShrink: 1 },
  close: { paddingVertical: 4, paddingHorizontal: 4 },
  closeText: { fontSize: 13, fontWeight: '600' },
  options: { maxHeight: 420 },
  customResults: { maxHeight: 420, flexShrink: 1 },
  empty: { fontSize: 14, paddingHorizontal: 16, paddingVertical: 12 },
});
