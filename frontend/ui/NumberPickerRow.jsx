import React, { useEffect, useRef } from 'react';
import { Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { GroupedRow, separatorStyle } from './GroupedRows';
import { Icon } from './Icon';
import { IconButton } from './IconButton';
import { actionIcons } from './actionIcons';
import { systemFillColor } from './separatorColor';
import { clampValue, formatScore, isFilled } from './ratingScaleModel';

// A number row in the Tracking date picker's style: at rest one pill shows the value; pressing it opens a
// panel beneath the row. The panel is a native wheel where a platform supplies one (`renderWheel`, iOS) and
// the shared stepper elsewhere. Desktop web has no pills: the row holds a plain number input, like the old
// score field (`inline`). Props only: the caller owns the value and which row is open.

/** A plain number input. Whole numbers unless `decimal`; an empty field means no value. */
export function NumberInput({ value, min, max, decimal = false, label, onChange, palette, width = 64, align = 'center',
  digits, inputStyle, onFocus, onBlur, onKeyPress, onSubmitEditing }) {
  const text = isFilled(value) ? String(value) : '';
  return <TextInput accessibilityLabel={label} keyboardType={decimal ? 'decimal-pad' : 'number-pad'}
    inputMode={decimal ? 'decimal' : 'numeric'} value={text} selectionColor={palette.accent}
    maxLength={digits} selectTextOnFocus={Boolean(digits)} onFocus={onFocus} onBlur={onBlur}
    onKeyPress={onKeyPress} onSubmitEditing={onSubmitEditing}
    onChangeText={next => {
      // Calendar fields keep leading zeroes and handle incomplete values in their owner.
      if (digits) {
        if (/^\d*$/.test(next)) onChange(next);
        return;
      }
      const cleaned = next.replace(decimal ? /[^0-9.-]/g : /[^0-9-]/g, '');
      if (cleaned === '' || cleaned === '-') { onChange(''); return; }
      if (/\.$/.test(cleaned)) { onChange(cleaned); return; }
      const number = Number(cleaned);
      if (Number.isFinite(number)) onChange(String(clampValue({ min, max }, number)));
    }}
    style={inputStyle ?? [styles.numberInput, { width, textAlign: align, color: palette.text,
      backgroundColor: systemFillColor() || palette.surfaceStrong || palette.surface }]} />;
}

const chevronUp = {
  viewBox: '0 0 24 24',
  root: { fill: 'none', stroke: 'currentColor', 'stroke-width': '2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round' },
  children: [{ tag: 'path', attrs: { d: 'm18 15-6-6-6 6' }, children: [] }],
};

function stepValue(value, field, direction) {
  const step = Number(field.step) || 1;
  const current = value === '' || value == null ? null : Number(String(value).replace(',', '.'));
  let next = (Number.isFinite(current) ? current : (direction > 0 ? (field.min ?? 0) - step : (field.max ?? 0) + step))
    + direction * step;
  if (field.min != null) next = Math.max(Number(field.min), next);
  if (field.max != null) next = Math.min(Number(field.max), next);
  const decimals = (String(step).split('.')[1] || '').length;
  return next.toFixed(decimals);
}

// Held this long, a stepper button starts to repeat, then steps this often. The same feel as a browser's
// own number field.
const HOLD_DELAY = 400;
const HOLD_INTERVAL = 80;

/** Press handlers that step once on a tap and keep stepping while the button is held. */
function useHoldToStep(step) {
  // Each step changes the value, so the timer must call the newest `step`, not the one it started with.
  const latest = useRef(step);
  latest.current = step;
  const timer = useRef(null);
  const repeated = useRef(false);
  const stop = () => { clearTimeout(timer.current); timer.current = null; };
  useEffect(() => stop, []);
  return direction => ({
    onPressIn: () => {
      stop();
      repeated.current = false;
      const repeat = () => {
        repeated.current = true;
        latest.current(direction);
        timer.current = setTimeout(repeat, HOLD_INTERVAL);
      };
      timer.current = setTimeout(repeat, HOLD_DELAY);
    },
    onPressOut: stop,
    // A tap, a keyboard press and a screen reader's activation all arrive here. After a hold the value has
    // already moved, so letting go must not add one more step.
    onPress: () => {
      stop();
      if (!repeated.current) latest.current(direction);
      repeated.current = false;
    },
  });
}

// The field variant keeps a directly editable value and vertical steppers.
export function NumberStepper({ value, min, max, step, label, onChange, palette, variant, field,
  error, labels = {}, inputRef, inputStyle }) {
  const number = isFilled(value) ? Number(value) : null;
  const move = direction => {
    if (variant === 'field') {
      const next = stepValue(value, field, direction);
      if (next !== String(value ?? '')) onChange(next);
      return;
    }
    const base = number ?? (direction > 0 ? Number(min) - step : Number(min));
    const next = clampValue({ min, max }, base + direction * step);
    if (next !== number) onChange(next);
  };
  const holdToStep = useHoldToStep(move);
  if (variant === 'field') {
    const button = (direction, icon, name) => <IconButton icon={icon} label={`${name} ${field.label}`}
      {...holdToStep(direction)} shape="square" size={34} iconSize={14} hitSlop={0}
      palette={{ ...palette, text: palette.textSecondary, surface: 'transparent', surfaceHover: palette.surfaceMuted }}
      style={[styles.fieldButton, { borderColor: palette.inputBorder || palette.border }]} />;
    const keyboardType = Number(field.step) % 1 ? 'decimal-pad' : 'numeric';
    return <View>
      <TextInput ref={inputRef} accessibilityLabel={field.label} keyboardType={keyboardType} value={String(value ?? '')}
        placeholder={field.placeholder} placeholderTextColor={palette.textMuted}
        onChangeText={next => onChange(Number(field.step) % 1 ? next.replace(',', '.') : next)} selectionColor={palette.accent}
        onKeyPress={event => {
          const key = event.nativeEvent.key;
          if (key === 'ArrowUp' || key === 'ArrowDown') {
            event.preventDefault?.();
            move(key === 'ArrowUp' ? 1 : -1);
          }
        }}
        style={[styles.fieldInput, { backgroundColor: palette.surfaceStrong,
          borderColor: error ? palette.danger : (palette.inputBorder || palette.border), color: palette.text }, inputStyle]} />
      <View style={styles.fieldStepper}>
        {button(1, chevronUp, labels.increase || 'Increase')}
        {button(-1, actionIcons.chevronDown, labels.decrease || 'Decrease')}
      </View>
    </View>;
  }
  const button = (direction, glyph, name) => <IconButton glyph={glyph} label={`${label}: ${name}`} {...holdToStep(direction)}
    size={44} palette={{ ...palette, text: palette.textSecondary, surfaceHover: palette.surfaceMuted }}
    style={[styles.stepButton, { borderColor: palette.border }]} glyphStyle={styles.glyph} />;
  return <View style={styles.stepper}>
    {button(-1, '-', 'decrease')}
    <NumberInput value={number === null ? '' : formatScore(number)} min={min} max={max} decimal label={label}
      onChange={next => onChange(next)} palette={palette} width={88} align="center" />
    {button(1, '+', 'increase')}
  </View>;
}

export function NumberPickerRow({
  label, icon, value, min, max, step = 1, open = false, onOpenChange, onChange, onClear,
  placeholder = 'Not set', error, palette, renderWheel, startAt, inline = false, decimal = false, display,
  variant, field, labels, inputRef, inputStyle,
}) {
  if (variant === 'field') return <NumberStepper variant="field" field={field} value={value}
    onChange={onChange} error={error} palette={palette} labels={labels} inputRef={inputRef} inputStyle={inputStyle} />;
  const filled = isFilled(value);
  const shown = display ?? (filled ? formatScore(value) : '');
  // A wheel only lists steps, so the value it opens on is the nearest one.
  const snap = number => Math.min(Number(max), Math.max(Number(min), Math.round((number - Number(min)) / step) * step + Number(min)));
  const args = { value: snap(filled ? Number(value) : Number(startAt ?? min)), min: Number(min), max: Number(max), step,
    label, palette, onChange: next => onChange(String(next)) };
  const fill = systemFillColor() || palette.surfaceStrong;
  if (inline) {
    return <View>
      <GroupedRow icon={icon} label={label} palette={palette}>
        <NumberInput value={shown} min={min} max={max} decimal={decimal} label={label} palette={palette}
          onChange={next => (next === '' && onClear ? onClear() : onChange(next))} />
      </GroupedRow>
      {error ? <Text accessibilityLiveRegion="polite" style={[styles.error, { color: palette.danger }]}>{error}</Text> : null}
    </View>;
  }
  return <View>
    <GroupedRow icon={icon} label={label} palette={palette}>
      <View style={styles.pills}>
        {open && filled && onClear ? <Pressable accessibilityRole="button" accessibilityLabel={`${label}: clear`}
          onPress={() => { onClear(); onOpenChange?.(false); }}
          style={({ pressed }) => [styles.clear, { backgroundColor: fill, opacity: pressed ? 0.72 : 1 }]}>
          <Icon spec={actionIcons.x} size={14} color={palette.textMuted} />
        </Pressable> : null}
        <Pressable accessibilityRole="button" accessibilityLabel={`${label}: ${shown || placeholder}`}
          accessibilityState={{ expanded: open }} onPress={() => onOpenChange?.(!open)}
          style={({ pressed }) => [styles.pill, { backgroundColor: fill, opacity: pressed ? 0.72 : 1 }]}>
          <Text numberOfLines={1} style={[styles.pillText, { color: shown ? palette.text : palette.textMuted }]}>
            {shown || placeholder}</Text>
        </Pressable>
      </View>
    </GroupedRow>
    {open ? <View>
      <View style={[separatorStyle(palette), { marginLeft: icon ? 28 : 0 }]} />
      <View style={styles.panel}>{renderWheel ? renderWheel(args) : <NumberStepper {...args} />}</View>
    </View> : null}
    {error ? <Text accessibilityLiveRegion="polite" style={[styles.error, { color: palette.danger }]}>{error}</Text> : null}
  </View>;
}

const styles = StyleSheet.create({
  pills: { flexDirection: 'row', alignItems: 'center', gap: 8, flexShrink: 1, minWidth: 0 },
  pill: { borderRadius: 17, paddingHorizontal: 12, paddingVertical: 6, minWidth: 48, alignItems: 'center' },
  pillText: { fontSize: 17 },
  clear: { width: 30, height: 30, borderRadius: 15, alignItems: 'center', justifyContent: 'center' },
  panel: { alignItems: 'center', paddingVertical: 14 },
  stepper: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  stepButton: { borderWidth: 1 },
  glyph: { fontSize: 22, lineHeight: 24 },
  // A filled pill with no outline, like the iOS value pills; the browser's focus ring is dropped (the fill darkens instead).
  numberInput: { height: 34, borderRadius: 17, borderWidth: 0, paddingHorizontal: 12, fontSize: 16, outlineStyle: 'none' },
  fieldInput: { minHeight: 46, borderWidth: 1, borderRadius: 6, paddingLeft: 10, paddingRight: 44, fontSize: 14 },
  fieldStepper: { position: 'absolute', top: 0, right: 0, bottom: 0, width: 34 },
  fieldButton: { width: '100%', height: '50%', borderWidth: 1 },
  error: { fontSize: 13, lineHeight: 18, paddingHorizontal: 16, paddingBottom: 10 },
});
