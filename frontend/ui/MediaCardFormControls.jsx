import { ModalCloseButton } from './Modal';
import { Title } from './Title';
import React, { useEffect } from 'react';
import { Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { Button } from './Button';
import { Spinner } from './Spinner';
import { IconButton } from './IconButton';
import { actionIcons } from './actionIcons';

const DEFAULT_PALETTE = {
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#3f3f46',
  accent: '#6366f1',
  accentContrast: '#ffffff',
  danger: '#f87171',
  radius: 8,
  radiusSmall: 6,
  fontSize: 14,
  smallFontSize: 12,
  focusStyle: {},
};

function resolvePalette(palette) {
  return { ...DEFAULT_PALETTE, ...(palette || {}) };
}

// Editors own validation and effects. Tracking, nested editors and confirmation
// steps share the same placement and scale, including when only Add is shown.
export function EditorActions({ label, cancelLabel, onCancel, onSubmit, busy = false, disabled = false, destructive = false, align = 'stretch', pendingLabel, palette: suppliedPalette }) {
  const palette = resolvePalette(suppliedPalette);
  // `end` is the web dialog footer (A-EDITOR): natural widths, right-aligned, the primary rightmost.
  const end = align === 'end';
  const size = end ? undefined : 'lg';
  const width = end ? 'auto' : 'full';
  return <View style={[styles.editorActions, end && styles.editorActionsEnd]}>
    {onCancel ? <View style={end ? undefined : styles.actionSlot}>
      <Button label={cancelLabel} tone="ghost" size={size} width={width} disabled={busy}
        onPress={onCancel} palette={{ ...palette, ghost: {
          background: 'transparent', pressed: palette.surfaceStrong, hovered: palette.surfaceStrong,
          text: palette.textSecondary, border: end ? 'transparent' : palette.border,
        } }} />
    </View> : null}
    <View style={end ? undefined : styles.actionSlot}>
      <Button label={label} pendingLabel={pendingLabel} tone={destructive ? 'danger-solid' : 'primary'} size={size} width={width}
        palette={palette} busy={busy} disabled={busy || disabled} onPress={onSubmit} />
    </View>
  </View>;
}

export function FormHeader({ title, closeLabel, onClose, closeRef, palette }) {
  const colors = resolvePalette(palette);
  return <View style={styles.header}>
    <Title color={colors.text} style={styles.headerTitle}>{title}</Title>
    {onClose ? <ModalCloseButton ref={closeRef} accessibilityRole="button" accessibilityLabel={closeLabel} onPress={onClose}
      style={({ focused }) => [styles.close, focused && colors.focusStyle]}>
      <Text style={[styles.closeText, { color: colors.textMuted }]}>×</Text>
    </ModalCloseButton> : null}
  </View>;
}

export function FormField({ label, required = false, error, help, children, palette }) {
  const colors = resolvePalette(palette);
  return <View style={styles.field}>
    <Text style={[styles.label, { color: colors.textSecondary }]}>
      {label}{required ? ' *' : ''}
    </Text>
    {children}
    {help ? <Text style={[styles.help, { color: colors.textMuted }]}>{help}</Text> : null}
    {error ? <Text accessibilityLiveRegion="polite" style={[styles.error, { color: colors.danger }]}>{error}</Text> : null}
  </View>;
}

export function FormTextField({
  label,
  value,
  onChangeText,
  placeholder,
  required = false,
  error,
  help,
  multiline = false,
  keyboardType = 'default',
  editable = true,
  palette,
  accessibilityLabel,
}) {
  const colors = resolvePalette(palette);
  return <FormField label={label} required={required} error={error} help={help} palette={colors}>
    <TextInput
      accessibilityLabel={accessibilityLabel || label}
      aria-invalid={error ? true : undefined}
      editable={editable}
      keyboardType={keyboardType}
      multiline={multiline}
      numberOfLines={multiline ? 4 : 1}
      onChangeText={onChangeText}
      placeholder={placeholder}
      placeholderTextColor={colors.textMuted}
      selectionColor={colors.accent}
      style={[
        styles.input,
        multiline && styles.textarea,
        {
          backgroundColor: colors.surfaceStrong,
          borderColor: error ? colors.danger : colors.border,
          color: colors.text,
          opacity: editable ? 1 : 0.6,
        },
      ]}
      value={value == null ? '' : String(value)}
    />
  </FormField>;
}

export function FormSelect({
  label,
  value,
  options,
  onChange,
  required = false,
  error,
  help,
  palette,
}) {
  const colors = resolvePalette(palette);
  return <FormField label={label} required={required} error={error} help={help} palette={colors}>
    <View accessibilityRole="radiogroup" style={styles.options}>
      {(options || []).map(option => {
        const selected = String(option.value) === String(value);
        return <Pressable
          key={option.value}
          accessibilityRole="radio"
          accessibilityLabel={option.label}
          accessibilityState={{ checked: selected }}
          aria-checked={selected}
          onPress={() => onChange?.(option.value)}
          style={({ pressed, hovered }) => [
            styles.option,
            {
              backgroundColor: selected ? colors.accent : pressed || hovered ? colors.surfaceMuted : colors.surfaceStrong,
              borderColor: selected ? colors.accent : colors.border,
            },
          ]}>
          <Text style={[styles.optionText, { color: selected ? colors.accentContrast : colors.textSecondary }]}>
            {option.label}
          </Text>
        </Pressable>;
      })}
    </View>
  </FormField>;
}

export function FormStatus({ message, tone = 'muted', palette }) {
  const colors = resolvePalette(palette);
  const color = tone === 'danger' ? colors.danger : colors.textSecondary;
  return <View accessibilityLiveRegion="polite" style={styles.status}>
    {tone === 'loading' ? <Spinner size={16} color={colors.accent} /> : null}
    <Text style={[styles.statusText, { color }]}>{message}</Text>
  </View>;
}

/**
 * A short message that floats over the page and leaves by itself, so it never moves content (C-FEEDBACK).
 * @param duration milliseconds before `onDismiss`; leave it out when the caller owns the timer
 * @param style where the caller floats it
 */
export function Toast({ message, palette, duration, dismissLabel = 'Dismiss', onDismiss, children, style }) {
  useEffect(() => {
    if (!message || !duration) return undefined;
    const timer = setTimeout(() => onDismiss?.(), duration);
    return () => clearTimeout(timer);
  }, [message, duration]);
  return <View accessibilityLiveRegion="polite"
    style={[styles.toast, { backgroundColor: palette.surface, borderColor: palette.border }, style]}>
    <Text style={[styles.toastText, { color: palette.text }]}>{message}</Text>
    {children}
    <IconButton icon={actionIcons.x} label={dismissLabel} size={24} onPress={onDismiss} palette={{ text: palette.textMuted }} />
  </View>;
}

export function FormError({ message, palette }) {
  if (!message) return null;
  const colors = resolvePalette(palette);
  return <Text accessibilityRole="alert" style={[styles.alert, { color: colors.danger, borderColor: colors.danger }]}>
    {message}
  </Text>;
}

const styles = StyleSheet.create({
  editorActions: { flexDirection: 'row', width: '100%', gap: 8, paddingTop: 12, paddingBottom: 8 },
  editorActionsEnd: { justifyContent: 'flex-end', alignItems: 'center', gap: 8, width: '100%' },
  actionSlot: { flex: 1, minWidth: 0 },
  header: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12, marginBottom: 4 },
  headerTitle: { flexShrink: 1 },
  close: { width: 32, height: 32, alignItems: 'center', justifyContent: 'center' },
  closeText: { fontSize: 24, lineHeight: 26 },
  field: { gap: 6 },
  label: { fontSize: 13, fontWeight: '600' },
  help: { fontSize: 12, lineHeight: 17 },
  error: { fontSize: 12, lineHeight: 17, fontWeight: '600' },
  input: { minHeight: 44, borderWidth: 1, borderRadius: 8, paddingHorizontal: 10, paddingVertical: 8, fontSize: 14 },
  textarea: { minHeight: 96, textAlignVertical: 'top' },
  options: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  option: { minHeight: 36, borderWidth: 1, borderRadius: 18, paddingHorizontal: 12, alignItems: 'center', justifyContent: 'center' },
  optionText: { fontSize: 13, fontWeight: '600' },
  toast: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 10,
    flexDirection: 'row', alignItems: 'center', gap: 8 },
  toastText: { flex: 1, fontSize: 13, lineHeight: 18 },
  status: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 6 },
  statusText: { flexShrink: 1, fontSize: 13, lineHeight: 19 },
  alert: { borderWidth: 1, borderRadius: 8, padding: 10, fontSize: 13, lineHeight: 19 },
});
