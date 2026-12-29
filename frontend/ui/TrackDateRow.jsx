import { uiText } from './uiText';
import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Button } from './Button';
import { IconButton } from './IconButton';
import { GroupedRow, separatorStyle } from './GroupedRows';
import { actionIcons } from './actionIcons';
import { systemFillColor } from './separatorColor';
import { TrackCalendar } from './TrackCalendar';
import { dateRowLayout, numericDateText } from './dateRowLayout';
import { formatDisplayText, pad2, parseDateValue, valueFromDate } from './dateTime';

// A date row modelled on iOS Calendar's: at rest two buttons show the chosen date and, when the form
// tracks time, the time. Pressing the date opens a calendar beneath the row, pressing the time opens
// hour, minute and second wheels.
// The calendar is TrackCalendar; the time wheels and the calendar's month and year wheels are native
// controls a platform supplies (`renderTime`, `renderMonthYear`).
// There is no Clear text: while a picker is open an X button left of the date bubbles clears the date.

function timeText(parts, use12Hour) {
  if (!use12Hour) return { clock: `${pad2(parts.hour)}:${pad2(parts.minute)}`, meridiem: '' };
  const hour = parts.hour % 12 || 12;
  // Hours and minutes only, as iOS Calendar shows; the seconds are on the wheels.
  return { clock: `${hour}:${pad2(parts.minute)}`, meridiem: parts.hour >= 12 ? 'PM' : 'AM' };
}

function partsToDate(parts) {
  return new Date(parts.year, parts.month, parts.day, parts.hour, parts.minute, parts.second);
}

export function TrackDateRow({
  label, icon, value, trackTime, use12Hour = true, error, palette, labels = {}, onChange,
  renderMonthYear, renderTime, mode, onModeChange,
}) {
  const parts = parseDateValue(value);
  const date = parts ? partsToDate(parts) : new Date();
  const emit = next => onChange(valueFromDate(next, trackTime), { source: 'picker' });
  // One picker is open at a time; the form owns which, so opening another row closes this one.
  const toggle = which => onModeChange(mode === which ? null : which);
  const [width, setWidth] = useState(0);
  const dateText = parts ? formatDisplayText(parts, false, false) : (labels.notSet || uiText('Not set'));
  const layout = dateRowLayout({
    width, label, icon: Boolean(icon), dateText,
    numericText: parts ? numericDateText(parts) : dateText,
    time: parts && trackTime ? timeText(parts, use12Hour) : null,
    clearable: Boolean(mode && parts),
  });
  // The time button sets AM or PM smaller than the clock, as iOS Calendar does.
  const fill = systemFillColor() || palette.surfaceStrong;
  const pill = (which, text, muted, spoken) => <Button tone="surface" chip paddingX={layout.padding - 1} expanded={mode === which}
    accessibilityLabel={`${label}: ${spoken || (typeof text === 'string' ? text : `${text.clock} ${text.meridiem}`.trim())}`}
    onPress={() => toggle(which)}>
    <Text numberOfLines={1} adjustsFontSizeToFit minimumFontScale={0.8} style={{ fontSize: layout.fontSize, color: muted ? palette.textMuted : palette.text }}>{typeof text === 'string' ? text
      : <>{text.clock}{text.meridiem ? <Text style={{ fontSize: layout.meridiemSize }}> {text.meridiem}</Text> : null}</>}</Text>
  </Button>;
  const args = { date, onChange: emit, onValue: onChange, trackTime, use12Hour, palette };
  let panel = null;
  if (mode === 'date') panel = <TrackCalendar date={date} onSelect={emit} palette={palette} renderMonthYear={renderMonthYear} />;
  else if (mode === 'time') panel = renderTime?.(args) ?? null;
  // The group's hairline, indented past the icon like its other dividers, between the row and its panel.
  const divider = <View style={[separatorStyle(palette), { marginLeft: icon ? 28 : 0 }]} />;
  const clear = mode && parts ? <IconButton icon={actionIcons.x} iconSize={14} size={30}
    label={`${label}: ${labels.clear || uiText('Clear')}`} onPress={() => { onChange('', { source: 'picker' }); onModeChange(null); }}
    palette={{ ...palette, surface: fill, surfaceHover: palette.surfaceStrong, text: palette.textMuted }} /> : null;
  return <View onLayout={event => setWidth(event.nativeEvent.layout.width)}>
    <GroupedRow icon={icon} label={label} palette={palette}>
      <View style={[styles.pills, { gap: layout.gap }]}>
        {layout.clearInPanel ? null : clear}
        {pill('date', parts && layout.numeric ? numericDateText(parts) : dateText, !parts, dateText)}
        {parts && trackTime ? pill('time', timeText(parts, use12Hour)) : null}
      </View>
    </GroupedRow>
    {mode ? <View style={styles.panel}>
      {divider}
      {layout.clearInPanel ? <View style={styles.panelClear}>{clear}</View> : null}
      {panel ? <View style={styles.centered}>{panel}</View> : null}
    </View> : null}
    {error ? <Text accessibilityLiveRegion="polite" style={[styles.error, { color: palette.danger }]}>{error}</Text> : null}
  </View>;
}

const styles = StyleSheet.create({
  pills: { flexDirection: 'row', alignItems: 'center', flexShrink: 0, marginLeft: 'auto' },
  panel: { paddingBottom: 4 },
  panelClear: { alignItems: 'flex-end', paddingTop: 8, paddingHorizontal: 16 },
  // Spacing measured from iOS Calendar: 44pt from the divider to the month header, 41pt from the last week to the next divider.
  centered: { alignItems: 'center', paddingTop: 20, paddingBottom: 24 },
  error: { fontSize: 13, lineHeight: 18, paddingHorizontal: 16, paddingBottom: 10 },
});
