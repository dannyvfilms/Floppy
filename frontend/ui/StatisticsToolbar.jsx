import { uiText } from './uiText';
import React, { useMemo, useRef, useState } from 'react';
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { actionIcons } from './actionIcons';
import { Button } from './Button';
import { DateTimePicker } from './DateTimePicker';
import { DropdownBackItem, DropdownHeading, DropdownItem, DropdownMenu, DropdownSeparator } from './DropdownMenu';
import { toggleDropdownSelection } from './dropdownMetrics';
import { Icon } from './Icon';
import { infoIconSize } from './infoIconSize';
import { Modal } from './Modal';
import { RatingSheet } from './RatingSheet';
import { exportDoneLabel, exportLabels } from './statisticsExportOptions';

const toolbarLabels = {
  range: uiText('Range'),
  mediaType: uiText('Media type'),
  compareTo: uiText('Compare to:'),
  refresh: uiText('Refresh statistics'),
  refreshing: uiText('Refreshing statistics'),
  close: uiText('Close'),
  cancel: uiText('Cancel'),
  apply: uiText('Apply range'),
  customRange: uiText('Custom range'),
  startDate: uiText('Start date'),
  endDate: uiText('End date'),
  allMedia: uiText('All media'),
  selectedTypes: uiText('types selected'),
  updated: uiText('Updated'),
  ...exportLabels,
};

const PREVIEW_BLOCK_LINES = 150;

export function chunkLines(content) {
  const lines = content.split('\n');
  const chunks = [];
  for (let at = 0; at < lines.length; at += PREVIEW_BLOCK_LINES) chunks.push(lines.slice(at, at + PREVIEW_BLOCK_LINES).join('\n'));
  return chunks;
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
  // Hovering shows an explanation; a press keeps it, so a click right after the hover does not hide it.
  const [hovered, setHovered] = useState('');
  const [pinned, setPinned] = useState('');
  const close = () => {
    setAnchor(null);
    setLevel(null);
    setHovered('');
    setPinned('');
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
  // A menu may group its rows: a rule, or a heading with an optional explanation behind an info button.
  const heading = item => <View key={item.value}>
    <View style={styles.headingRow}>
      <DropdownHeading palette={palette}>{item.heading}</DropdownHeading>
      {item.info ? <Pressable accessibilityRole='button' accessibilityLabel={item.infoLabel} hitSlop={12}
        accessibilityState={{ expanded: pinned === item.value || hovered === item.value }}
        onHoverIn={() => setHovered(item.value)} onHoverOut={() => setHovered('')}
        onPress={() => setPinned(pinned === item.value ? '' : item.value)}>
        <Icon spec={actionIcons.info} size={infoIconSize(16)} color={palette.textSecondary} />
      </Pressable> : null}
    </View>
    {item.info && (pinned === item.value || hovered === item.value) ? <Text style={[styles.headingInfo, { color: palette.textSecondary }]}>{item.info}</Text> : null}
  </View>;
  const row = item => item.separator ? <DropdownSeparator key={item.value} palette={palette} />
    : item.heading ? heading(item) : <DropdownItem key={item.value} label={item.label}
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
  Menu = ToolbarMenu, renderControls, exporter, renderSheet, settings,
}) {
  const labels = { ...toolbarLabels, ...suppliedLabels };
  const [custom, setCustom] = useState(false);
  // 'busy' while the report is prepared, then a short result line.
  const [exportState, setExportState] = useState({ busy: false, message: '' });
  // The prepared document, shown in full before the device's own share or save step.
  const [preview, setPreview] = useState(null);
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
  const runExport = async option => {
    setExportState({ busy: true, message: labels.exporting });
    try {
      const doc = await exporter.load(option);
      setPreview({ option, doc, subtitle: `${rangeLabel} · ${mediaLabel}` });
      setExportState({ busy: false, message: '' });
    } catch (failure) {
      console.warn('Statistics export failed', failure);
      setExportState({ busy: false, message: labels.exportFailed, failed: true });
    }
  };
  // A phone cannot draw one very long Text, so the preview shows the document in blocks of lines.
  const previewChunks = useMemo(() => chunkLines(preview?.doc.content || ''), [preview]);
  const runAction = async action => {
    const { doc } = preview;
    try {
      const result = await exporter.deliver(action, doc);
      if (result === 'cancelled') return;
      setPreview(null);
      setExportState({ busy: false, message: exportDoneLabel(result, labels) });
    } catch (failure) {
      console.warn('Statistics export failed', failure);
      setPreview(null);
      setExportState({ busy: false, message: labels.exportFailed, failed: true });
    }
  };
  const previewActions = (exporter?.actions || []).map(action => ({
    key: action.value, label: action.label, systemImage: action.systemImage, onPress: () => runAction(action),
  }));
  // Commands, not choices: the menu carries no checkmarks.
  const exportControl = exporter?.options?.length ? {
    accessibilityLabel: labels.export, busy: exportState.busy,
    items: exporter.options.map(option => ({
      value: option.value, label: option.label, disabled: exportState.busy, onPress: () => runExport(option),
    })),
  } : null;
  const refreshControl = {
    accessibilityLabel: refreshing ? labels.refreshing : labels.refresh,
    disabled: refreshing, onPress: onRefresh,
  };

  return <>
    {renderControls ? (!custom ? renderControls({ range: rangeControl, media: mediaControl, exporter: exportControl, refresh: { ...refreshControl, busy: refreshing }, palette }) : null)
      : <View style={styles.root}>
        <View style={styles.row} testID='stats-toolbar'>
          <View style={styles.primary}>
            <Menu {...menuProps} {...rangeControl} id='range' align='start' icon='calendar' footer={compareFooter} />
          </View>
          <View style={styles.compactControl}>
            <Menu {...menuProps} {...mediaControl} id='media' icon='funnel' iconOnly />
          </View>
          {exportControl ? <View style={styles.compactControl}>
            {exportControl.busy
              ? <View style={[styles.trigger, styles.square, { backgroundColor: palette.surface, borderColor: palette.border }]}>
                <ActivityIndicator size='small' color={palette.link} accessibilityLabel={labels.exporting} />
              </View>
              : <Menu {...menuProps} {...exportControl} id='export' icon='share' iconOnly align='end' />}
          </View> : null}
          {settings ? <View style={styles.compactControl}>
            <Menu {...menuProps} {...settings} id='settings' icon='settings' iconOnly align='end' />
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
    {exportState.message ? <Text testID='stats-export-status' accessibilityRole='alert'
      style={[styles.updated, { color: exportState.failed ? palette.danger : palette.textMuted }]}>
      {exportState.message}
    </Text> : null}
    <RatingSheet renderSheet={renderSheet} open={Boolean(preview)} title={preview?.option.title}
      subtitle={preview?.subtitle} closeLabel={labels.closePreview} onClose={() => setPreview(null)}
      palette={palette} fitContent actions={previewActions}
      footer={renderSheet ? undefined : <View style={[styles.actions, styles.previewActions]}>
        {previewActions.map(action => <Button key={action.key} label={action.label}
          disabled={action.disabled} onPress={action.onPress} />)}
      </View>}>
      <View testID='stats-export-preview' style={[styles.previewBody, { borderColor: palette.border }]}>
        {previewChunks.map((chunk, index) => <Text key={index} selectable testID={index ? undefined : 'stats-export-content'}
          style={[styles.previewText, { color: palette.textSecondary }]}>{chunk}</Text>)}
      </View>
    </RatingSheet>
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
              <Button label={labels.cancel} tone='surface' onPress={closeCustom} />
              <Button label={labels.apply} disabled={!startDate || !endDate} onPress={apply} />
            </View>
          </ScrollView>
        </View>
      </View>
    </Modal>
  </>;
}

const styles = StyleSheet.create({
  headingRow: { flexDirection: 'row', alignItems: 'center', gap: 2 },
  headingInfo: { paddingHorizontal: 12, paddingBottom: 6, fontSize: 12, lineHeight: 17 },
  root: { gap: 8, width: '100%' },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  primary: { flex: 1, minWidth: 0 },
  compactControl: { width: 44 },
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
  previewActions: { justifyContent: 'flex-end', flexWrap: 'wrap', padding: 12 },
  previewBody: { marginTop: 0, padding: 12, borderWidth: 1, borderRadius: 8 },
  previewText: { fontFamily: 'Menlo, Consolas, monospace', fontSize: 12, lineHeight: 17 },
  actions: { flexDirection: 'row', justifyContent: 'flex-end', gap: 8 },
});
