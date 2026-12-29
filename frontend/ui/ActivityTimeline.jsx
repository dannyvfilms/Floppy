import { uiCount, uiLabels, uiMessage } from './uiText';
import React, { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { actionIcons } from './actionIcons';
import { BreakdownRow, ExpandableRow, GroupBody, GroupedRow, RowGroup, groupPalette } from './GroupedRows';
import { videoWatchLabel } from './HistoryRow';
import { Icon } from './Icon';
import { IconButton } from './IconButton';
import { textRoles } from './textRoles';

const LABELS = uiLabels({
  watched: 'Watched',
  unknown: 'Unknown',
  position: 'YouTube position',
  positions: 'YouTube positions',
  updates: count => uiCount('%(count)s update', '%(count)s updates', count),
  instance: number => uiMessage('Entry %(value_1)s', number),
  tracking: 'Tracking',
  remove: 'Remove',
});

function positionItems(positions) {
  return positions.map((position, index) => ({ key: index, label: position.time, value: position.value, swatch: false }));
}

// How long one play counts for and why, then the positions YouTube reported behind one row.
function watchRows(watch, labels, palette) {
  const positions = watch.positions || [];
  return [
    <GroupedRow key={`watch-${watch.id}`} label={labels.watched} detail={watch.reason || undefined} palette={palette}
      value={videoWatchLabel({
        watch_seconds: watch.seconds, is_estimate: watch.estimate,
        published_runtime_seconds: watch.runtime, unknown_label: labels.unknown,
      })} />,
    positions.length > 1 ? <ExpandableRow key={`positions-${watch.id}`} label={labels.positions}
      summary={labels.updates(positions.length)} items={positionItems(positions)} palette={palette} /> : null,
    positions.length === 1 ? <GroupedRow key={`position-${watch.id}`} label={labels.position}
      value={positions[0].value} palette={palette} /> : null,
  ];
}

// The activity of one title, newest day first: what was watched, then what changed.
// `entries` are the tracked entries themselves; the caller confirms a removal.
export function ActivityTimeline({ days = [], entries = [], multiple = false, palette, labels, onRemove }) {
  const copy = { ...LABELS, ...labels };
  return <View style={styles.timeline}>
    {days.map(day => <RowGroup key={day.day} title={day.label} palette={palette} testID="activity-day">
      {(day.watches || []).flatMap(watch => watchRows(watch, copy, palette))}
      {/* One row per change, so a subtitle never becomes a stack of lines (C-ROW.5). */}
      {(day.entries || []).flatMap(entry => entry.changes.map((change, index) => <GroupedRow key={`${entry.id}-${index}`}
        label={change} detail={multiple && entry.instance ? copy.instance(entry.instance) : undefined}
        value={entry.time || entry.date} palette={palette} />))}
    </RowGroup>)}
    {entries.length ? <RowGroup title={copy.tracking} palette={palette} testID="activity-entries">
      {entries.map(entry => <GroupedRow key={entry.id} label={entry.title}
        detail={[entry.date, entry.detail].filter(Boolean).join(' · ') || undefined} palette={palette}
        accessory={entry.editable !== false && onRemove
          ? <IconButton icon={actionIcons.trash} label={`${copy.remove} ${entry.title}`} tone="danger" size={44} iconSize={20}
            palette={{ ...palette, surface: 'transparent', surfaceHover: palette.surfaceMuted }}
            onPress={() => onRemove(entry)} /> : undefined} />)}
    </RowGroup> : null}
  </View>;
}

// One line of explanation for a row that already shows the watch time (the web history sheet).
export function WatchEvidence({ reason, positions = [], summary, palette: suppliedPalette, labels }) {
  const copy = { ...LABELS, ...labels };
  const palette = groupPalette(suppliedPalette);
  const [open, setOpen] = useState(false);
  const muted = [textRoles.meta, { color: palette.textMuted }];
  if (positions.length < 2) {
    const line = [reason, positions[0]?.value].filter(Boolean).join(' · ');
    return line ? <Text style={muted}>{line}</Text> : null;
  }
  const toggle = summary || `${copy.positions} · ${copy.updates(positions.length)}`;
  return <View>
    {reason ? <Text style={muted}>{reason}</Text> : null}
    <Pressable accessibilityRole="button" accessibilityLabel={toggle} aria-expanded={open} hitSlop={6}
      accessibilityState={{ expanded: open }} onPress={() => setOpen(value => !value)}
      style={({ pressed }) => [styles.toggle, pressed && styles.pressed]}>
      <Text style={[textRoles.meta, { color: palette.textSecondary }]}>{toggle}</Text>
      <View style={open ? styles.open : undefined}>
        <Icon spec={actionIcons.chevronDown} size={14} color={palette.textMuted} />
      </View>
    </Pressable>
    {open ? <GroupBody style={styles.positions}>
      {positionItems(positions).map(({ key, ...item }) => <BreakdownRow key={key} {...item} swatch={undefined} palette={palette} />)}
    </GroupBody> : null}
  </View>;
}

const styles = StyleSheet.create({
  timeline: { gap: 24 },
  toggle: { flexDirection: 'row', alignItems: 'center', alignSelf: 'flex-start', gap: 6, minHeight: 32 },
  pressed: { opacity: 0.6 },
  open: { transform: [{ rotate: '180deg' }] },
  positions: { paddingTop: 0, paddingBottom: 8, gap: 8, maxWidth: 320 },
});
