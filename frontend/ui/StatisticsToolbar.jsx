import React, { useRef, useState } from 'react';
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { actionIcons } from './actionIcons';
import { Button } from './Button';
import { DateTimePicker } from './DateTimePicker';
import { DropdownBackItem, DropdownItem, DropdownMenu, DropdownSeparator } from './DropdownMenu';
import { toggleDropdownSelection } from './dropdownMetrics';
import { Icon } from './Icon';
import { Modal } from './Modal';

const toolbarLabels = {
  range: 'Range',
  mediaType: 'Media type',
  compareTo: 'Compare to:',
  refresh: 'Refresh statistics',
  refreshing: 'Refreshing statistics',
  close: 'Close',
  cancel: 'Cancel',
  apply: 'Apply range',
  customRange: 'Custom range',
  startDate: 'Start date',
  endDate: 'End date',
  allMedia: 'All media',
  selectedTypes: 'types selected',
  updated: 'Updated',
};

export function statisticsButtonPalette(palette) {
  return {
    radius: palette.radiusSmall,
    primary: {
      background: palette.accentStrong,
      pressed: palette.accentStrong,
      hovered: palette.accent,
      text: palette.accentContrast,
      border: 'transparent',
    },
    surface: {
      background: palette.surfaceStrong,
      pressed: palette.surfaceMuted,
      hovered: palette.surfaceMuted,
      text: palette.text,
      border: palette.border,
    },
    focusStyle: {},
  };
}

function dateTimePalette(palette) {
  return {
    text: palette.text,
    textSecondary: palette.textSecondary,
    textMuted: palette.textMuted,
    surface: palette.surface,
    surfaceStrong: palette.surfaceStrong,
    surfaceMuted: palette.surfaceMuted,
    border: palette.border,
    accent: palette.accent,
    accentContrast: palette.accentContrast,
    link: palette.link,
    danger: palette.danger,
    radius: palette.radius,
    radiusSmall: palette.radiusSmall,
    fontSize: 14,
    smallFontSize: 12,
  };
}

export function ToolbarMenu({ id, label, accessibilityLabel, icon, iconOnly, align, items, footer, closeLabel, palette, compact }) {
  const trigger = useRef(null);
  const [anchor, setAnchor] = useState(null);
  const [level, setLevel] = useState(null);
  const close = () => {
    setAnchor(null);
    setLevel(null);
    trigger.current?.focus?.();
  };
  const pick = item => {
    if (item.items) {
      setLevel(item);
      return;
    }
    if (!item.keepOpen) close();
    item.onPress();
  };
  const row = item => <DropdownItem key={item.value} label={item.label}
    detail={item.detail} checked={item.checked} selected={item.checked}
    disabled={item.disabled} chevron={Boolean(item.items)} palette={palette}
    onPress={() => pick(item)} accessibilityRole={item.keepOpen ? 'checkbox' : 'menuitem'} />;

  return <>
    <Pressable ref={trigger} testID={`stats-${id}-trigger`} accessibilityRole='button'
      accessibilityLabel={accessibilityLabel} accessibilityState={{ expanded: Boolean(anchor) }}
      onPress={() => trigger.current?.measureInWindow((x, y, width, height) => setAnchor({ x, y, width, height }))}
      style={({ hovered, pressed }) => [styles.trigger, iconOnly && styles.square,
        compact && { height: 34, minWidth: 86, justifyContent: 'center', borderRadius: 17, paddingHorizontal: 11, gap: 5 }, {
        backgroundColor: hovered || pressed ? palette.surfaceMuted : palette.surface,
        borderColor: palette.border,
      }]}>
      {icon ? <Icon spec={actionIcons[icon]} size={20} color={palette.link} /> : null}
      {!iconOnly && <>
        <Text numberOfLines={1} style={[styles.label, id === 'compare' && styles.compareLabel,
          compact && { fontSize: 12, flex: undefined, flexShrink: 1 }, { color: palette.text }]}>{label}</Text>
        <Icon spec={actionIcons.chevronDown} size={compact ? 12 : 16} color={palette.textMuted} />
      </>}
    </Pressable>
    <DropdownMenu open={Boolean(anchor)} anchor={anchor} onClose={close} closeLabel={closeLabel}
      align={align} palette={palette} estimatedHeight={150}
      preferredWidth={compact ? 210 : id === 'media' ? undefined : 340}>
      <View testID={`stats-${id}-menu`} style={styles.menu}>
        {level ? <DropdownBackItem label={level.label} onPress={() => setLevel(null)} palette={palette} /> : null}
        <ScrollView style={styles.menu} keyboardShouldPersistTaps='handled'>
          {(level?.items ?? items).map(row)}
        </ScrollView>
        {!level && footer ? <>
          <DropdownSeparator palette={palette} />
          {row(footer)}
        </> : null}
      </View>
    </DropdownMenu>
  </>;
}

export function StatisticsToolbar({
  model, labels: suppliedLabels, palette, comparison, onChangeRange, onChangeMediaTypes, onCompareMode, onRefresh,
  Menu = ToolbarMenu, renderControls,
}) {
  const { width } = useWindowDimensions();
  const compact = width < 769;
  const labels = { ...toolbarLabels, ...suppliedLabels };
  const [custom, setCustom] = useState(false);
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const range = model.range || {};
  const rangeLabel = range.label || labels.range;
  const mediaOptions = model.mediaTypes?.options || [];
  const selected = model.mediaTypes?.selected || [];
  const mediaLabel = model.mediaTypes?.label || (selected.length === 0 ? labels.allMedia
    : selected.length <= 2
      ? selected.map(value => mediaOptions.find(option => option.value === value)?.label || value).join(', ')
      : `${selected.length} ${labels.selectedTypes}`);
  const refreshing = Boolean(model.refreshing || model.loading);
  const ranges = (range.options || []).filter(option => !option.custom).map(option => ({
    value: option.value, label: option.label, detail: option.dateLabel,
    checked: range.selected === option.value,
    onPress: () => {
      if (range.selected !== option.value) onChangeRange?.(option);
    },
  }));
  ranges.push({
    value: 'custom', label: labels.customRange, checked: range.selected === 'custom',
    onPress: () => {
      setStartDate(range.startDate === 'all' ? '' : range.startDate || '');
      setEndDate(range.endDate === 'all' ? '' : range.endDate || '');
      setCustom(true);
    },
  });
  const media = [
    { value: 'all', label: labels.allMedia, checked: selected.length === 0, onPress: () => onChangeMediaTypes?.([]) },
    ...mediaOptions.map(option => ({
      value: option.value, label: option.label, checked: selected.includes(option.value), keepOpen: true,
      onPress: () => onChangeMediaTypes?.(toggleDropdownSelection(selected, option.value)),
    })),
  ];
  const compare = (range.selected === 'All Time' ? [] : comparison?.options || []).map(option => ({
    ...option, checked: comparison.selected === option.value,
    onPress: () => {
      if (comparison.selected !== option.value) onCompareMode?.(option.value);
    },
  }));
  const compareSelection = compare.find(option => option.checked)?.label;
  const compareLabel = compareSelection ? `${labels.compareTo} ${compareSelection}` : labels.compareTo;
  const compareFooter = compare.length ? { value: 'compare', label: labels.compareTo, detail: compareSelection, items: compare } : null;
  const closeCustom = () => setCustom(false);
  const apply = () => {
    if (!startDate || !endDate) return;
    const end = endDate < startDate ? startDate : endDate;
    onChangeRange?.({ value: 'custom', label: `${startDate} – ${end}`, startDate, endDate: end });
    closeCustom();
  };
  const menuProps = { palette, closeLabel: labels.close };
  const rangeControl = {
    label: rangeLabel, accessibilityLabel: `${labels.range}: ${rangeLabel}`,
    items: ranges, footer: compareFooter,
  };
  const mediaControl = {
    label: mediaLabel, accessibilityLabel: `${labels.mediaType}: ${mediaLabel}`, items: media,
  };
  const refreshControl = {
    accessibilityLabel: refreshing ? labels.refreshing : labels.refresh,
    disabled: refreshing, onPress: onRefresh,
  };

  return <>
    {renderControls ? (!custom ? renderControls({ range: rangeControl, media: mediaControl, refresh: { ...refreshControl, busy: refreshing }, palette }) : null)
      : <View style={styles.root}>
        <View style={[styles.row, !compact && styles.wideRow]} testID='stats-toolbar'>
          <View style={compact ? styles.primary : styles.wideRange}>
            <Menu {...menuProps} {...rangeControl} id='range' align={compact ? 'start' : 'end'} icon='calendar'
              footer={compact ? compareFooter : null} />
          </View>
          <View style={compact ? styles.compactControl : styles.wideMedia}>
            <Menu {...menuProps} {...mediaControl} id='media' icon='funnel' iconOnly={compact} />
          </View>
          {!compact && compare.length > 0 ? <View style={styles.wideCompare}>
            <Menu {...menuProps} id='compare' label={compareLabel} accessibilityLabel={compareLabel} items={compare} />
          </View> : null}
          <Pressable {...refreshControl} accessibilityRole='button' testID='stats-refresh-trigger'
            accessibilityState={{ busy: refreshing, disabled: refreshing }}
            style={({ hovered, pressed }) => [styles.trigger, styles.square, {
              backgroundColor: hovered || pressed ? palette.surfaceMuted : palette.surface,
              borderColor: palette.border,
            }]}>
            {refreshing ? <ActivityIndicator size='small' color={palette.link} />
              : <Icon spec={actionIcons.refresh} size={20} color={palette.link} />}
          </Pressable>
        </View>
        {model.updatedLabel ? <Text style={[styles.updated, { color: palette.textMuted }]}>{labels.updated} {model.updatedLabel}</Text> : null}
      </View>}
    <Modal visible={custom} transparent animationType='fade' onRequestClose={closeCustom}>
      <View style={styles.overlay}>
        <Pressable accessibilityRole='button' accessibilityLabel={labels.close}
          onPress={closeCustom} style={StyleSheet.absoluteFill} />
        <View accessibilityViewIsModal style={[styles.dialog, { backgroundColor: palette.surfaceStrong, borderColor: palette.border }]}>
          <ScrollView keyboardShouldPersistTaps='handled' contentContainerStyle={styles.fields}>
            <Text accessibilityRole='header' style={[styles.heading, { color: palette.text }]}>{labels.customRange}</Text>
            <Text style={{ color: palette.textSecondary }}>{labels.startDate}</Text>
            <DateTimePicker value={startDate} onChange={setStartDate} trackTime={false}
              labels={{ field: labels.startDate, picker: labels.startDate }}
              palette={dateTimePalette(palette)} />
            <Text style={{ color: palette.textSecondary }}>{labels.endDate}</Text>
            <DateTimePicker value={endDate} onChange={setEndDate} trackTime={false}
              labels={{ field: labels.endDate, picker: labels.endDate }}
              palette={dateTimePalette(palette)} />
            <View style={styles.actions}>
              <Button label={labels.cancel} tone='surface' onPress={closeCustom} palette={statisticsButtonPalette(palette)} />
              <Button label={labels.apply} disabled={!startDate || !endDate} onPress={apply} palette={statisticsButtonPalette(palette)} />
            </View>
          </ScrollView>
        </View>
      </View>
    </Modal>
  </>;
}

const styles = StyleSheet.create({
  root: { gap: 8, width: '100%' },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  wideRow: { justifyContent: 'flex-end' },
  primary: { flex: 1, minWidth: 0 },
  compactControl: { width: 44 },
  wideRange: { width: 190, flexShrink: 1 },
  wideMedia: { width: 224, flexShrink: 1 },
  wideCompare: { width: 244, flexShrink: 1 },
  trigger: {
    height: 44, flexDirection: 'row', alignItems: 'center', gap: 8,
    paddingHorizontal: 12, borderRadius: 8, borderWidth: 1,
  },
  square: { width: 44, paddingHorizontal: 0, justifyContent: 'center' },
  label: { flex: 1, minWidth: 0, fontSize: 16, fontWeight: '600' },
  compareLabel: { fontSize: 15 },
  menu: { flexShrink: 1 },
  updated: { fontSize: 11 },
  overlay: { flex: 1, justifyContent: 'center', alignItems: 'center', backgroundColor: 'rgba(0,0,0,0.55)' },
  dialog: { width: 400, maxWidth: '92%', maxHeight: '85%', borderRadius: 12, borderWidth: 1 },
  fields: { gap: 12, padding: 16 },
  heading: { fontSize: 16, fontWeight: '700' },
  actions: { flexDirection: 'row', justifyContent: 'flex-end', gap: 8 },
});
