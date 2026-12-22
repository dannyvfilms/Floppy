import React, { useState } from 'react';
import { Pressable, StyleSheet, Text, View, useColorScheme } from 'react-native';
import { Modal } from '../ui/Modal';
import { Button } from '../ui/Button';
import { Chip } from '../settings/Chip';
import { GroupNote, GroupedSelectRow, GroupedTextRow, GroupedRow, RowGroup } from '../ui/GroupedRows';
import { isLightTheme, toneText } from '../settings/statusTones';

const defaultPalette = {
  background: '#18181b',
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#52525b',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  accent: '#6366f1',
  accentStrong: '#4f46e5',
  success: '#10b981',
  warning: '#f59e0b',
  danger: '#ef4444',
  badgeBorder: '#52525b',
  badgeBackground: '#3f3f46',
  badgeText: '#d4d4d8',
  badgeHover: '#52525b',
  radius: 6,
};

const defaultButtonPalette = {
  primary: { background: '#4f46e5', pressed: '#4338ca', hovered: '#4338ca', text: '#ffffff', border: 'transparent' },
  surface: { background: '#3f3f46', pressed: '#52525b', hovered: '#52525b', text: '#fafafa', border: '#3f3f46' },
  'danger-solid': { background: '#dc2626', pressed: '#b91c1c', hovered: '#b91c1c', text: '#ffffff', border: 'transparent' },
  radius: 6,
};

const defaultLabels = {
  save: 'Save',
  saving: 'Saving…',
  saved: 'Credentials saved',
  saveError: 'Could not save credentials. Try again.',
  remove: 'Remove stored credentials',
  personalSave: 'Save personal key',
  personalSaving: 'Saving…',
  personalSaved: 'Personal key saved',
  personalRemoved: 'Personal key removed',
  personalError: 'Could not save the personal key. Try again.',
  instanceHelp: 'Shared by everyone. Blank keeps the fallback.',
  personalHelp: 'Only for you. Avoids shared rate limits.',
  fallback: 'Leave a field blank to keep the current fallback.',
  getKey: 'Get a key from {name}',
  readOnly: 'Read-only',
  editable: 'Editable',
  publicApi: 'Public API',
  readOnlyHelp: 'Read-only: explain instance credential access',
  close: 'Close',
  stored: 'Stored',
  notSet: 'Not set',
  your: 'Your',
  environment: 'Environment',
  bundled: 'Bundled default',
};

function statusPalette(colors, tone) {
  if (tone === 'success') return { ...colors, badgeBorder: colors.success, badgeBackground: 'rgba(16, 185, 129, 0.15)', badgeText: toneText(colors, 'success') };
  if (tone === 'warning') return { ...colors, badgeBorder: colors.warning, badgeBackground: 'rgba(245, 158, 11, 0.15)', badgeText: toneText(colors, 'warning') };
  if (tone === 'info') return { ...colors, badgeBorder: colors.accent, badgeBackground: 'rgba(99, 102, 241, 0.15)', badgeText: toneText(colors, 'info') };
  return { ...colors, badgeBackground: colors.surface };
}

function fieldHelp(field, labels) {
  if (field.help) return field.help;
  if (field.environment) return `${labels.environment}: ${field.setting}`;
  if (field.usingDefault) return labels.bundled;
  if (field.disabled) return labels.stored;
  return undefined;
}

function FieldRow({ field, value, disabled, onChange, colors, labels }) {
  if (field.type === 'select') {
    return <GroupedSelectRow id={field.name} name={field.name} label={field.label} palette={colors}
      value={value ?? field.value ?? field.options?.[0]?.value} options={field.options || []}
      disabled={disabled} help={field.help} onChange={event => onChange(event.target.value)} />;
  }
  const masked = field.stored && !value ? field.maskedPreview || '••••••••' : undefined;
  return <GroupedTextRow id={field.name} label={field.label} value={value} editable={!disabled}
    secure={Boolean(field.secret) || field.type === 'password'} keyboardType={field.type === 'url' ? 'url' : undefined}
    placeholder={field.placeholder || (field.disabled ? fieldHelp(field, labels) : masked ? undefined : labels.notSet)}
    help={fieldHelp(field, labels)} masked={masked} autoComplete="off" autoCapitalize="none"
    palette={colors} onChangeText={onChange} />;
}

/**
 * Shared provider credential card. The adapter supplies field metadata and
 * actions; entered secrets stay in local form state and are never serialized by
 * this presentation.
 */
export function ConnectionSettings({
  model,
  onSave,
  onClear,
  onOpenLink,
  onSetDefault,
  showKeyLink = true,
  // `{ onPress, linkProps }` replaces the default way the key link opens (a setup dialog, a web anchor).
  keyLink,
  palette = {},
  buttonPalette = {},
}) {
  const light = isLightTheme(palette, useColorScheme());
  const colors = { ...defaultPalette, ...palette, isLight: light };
  const buttons = { ...defaultButtonPalette, ...buttonPalette };
  const labels = { ...defaultLabels, ...(model.labels || {}) };
  const [instanceValues, setInstanceValues] = useState(() => Object.fromEntries(
    (model.fields || []).filter(field => field.value !== undefined && field.value !== null)
      .map(field => [field.name, field.value]),
  ));
  const [personalValues, setPersonalValues] = useState(() => Object.fromEntries(
    (model.personalFields || []).filter(field => field.value !== undefined && field.value !== null)
      .map(field => [field.name, field.value]),
  ));
  const [pending, setPending] = useState('');
  const [notice, setNotice] = useState(null);
  const [error, setError] = useState(null);
  const [helpOpen, setHelpOpen] = useState(false);
  const editable = model.editable !== false;
  const badge = statusPalette(colors, model.statusTone || (model.publicAccess ? 'success' : editable ? 'info' : 'warning'));
  const tone = model.statusTone || (model.publicAccess ? 'success' : editable ? 'info' : 'warning');
  const status = model.statusLabel || (model.publicAccess ? labels.publicApi : editable ? labels.editable : labels.readOnly);

  function setField(setter, name, value) {
    setter(current => ({ ...current, [name]: value }));
    setNotice(null);
    setError(null);
  }

  async function submit(kind) {
    if (pending) return;
    setPending(kind);
    setError(null);
    setNotice(null);
    try {
      const values = kind === 'personal' ? personalValues : instanceValues;
      await onSave?.(kind, values);
      // The server removes a personal key saved with every field blank.
      const removed = kind === 'personal' && !Object.values(values || {}).some(value => String(value ?? '').trim());
      setNotice({ kind, text: kind === 'personal' ? (removed ? labels.personalRemoved : labels.personalSaved) : labels.saved });
    } catch (reason) {
      setError({ kind, text: reason?.message || (kind === 'personal' ? labels.personalError : labels.saveError) });
    } finally {
      setPending('');
    }
  }

  async function clear() {
    if (pending) return;
    setPending('clear');
    setError(null);
    setNotice(null);
    try {
      await onClear?.();
      setInstanceValues({});
      setNotice({ kind: 'instance', text: labels.saved });
    } catch (reason) {
      setError({ kind: 'instance', text: reason?.message || labels.saveError });
    } finally {
      setPending('');
    }
  }

  const keyLabel = (model.getKeyLabel || labels.getKey).replace('{name}', model.providerLabel || model.label || 'the provider');

  return <View style={styles.settings}>
    {/* The key link is its own row above both groups, not a chip over the status chip (C-LABEL), and
        it leaves the two groups with matching rows so their buttons line up. */}
    {showKeyLink && (model.getKeyUrl || model.getKeyLabel) ? <RowGroup palette={colors}>
      <GroupedRow chevron palette={colors}
        label={keyLabel} tone="accent"
        linkProps={{ testID: 'provider-key-link', ...(model.linkProps || {}), ...(keyLink?.linkProps || {}) }}
        onPress={keyLink?.onPress || (event => {
          if (onOpenLink && model.getKeyUrl) {
            event?.preventDefault?.();
            onOpenLink(model.getKeyUrl);
          }
        })} />
    </RowGroup> : null}
    <View style={styles.cardGrid}>
    <View style={styles.cardColumn}>
      <RowGroup title={model.title || 'Provider credentials'} palette={colors}
        accessory={<Chip label={status} palette={badge} testID="settings-card-badge"
          onPress={!editable ? () => setHelpOpen(true) : undefined}
          accessibilityLabel={!editable ? labels.readOnlyHelp : undefined}
          hasPopup={!editable ? 'dialog' : undefined} />}
        note={[editable ? labels.instanceHelp : model.readOnlyReason || labels.instanceHelp, model.description].filter(Boolean).join(' ')}>
        {(model.fields || []).map(field => <FieldRow key={field.name} field={field}
          value={instanceValues[field.name]} disabled={!editable || field.disabled}
          onChange={value => setField(setInstanceValues, field.name, value)}
          colors={colors} labels={labels} />)}
      </RowGroup>
      {editable ? <View style={styles.actions}>
        <Button label={pending === 'instance' ? labels.saving : labels.save} busy={pending === 'instance'} width="full"
          disabled={Boolean(pending)} onPress={() => submit('instance')} palette={buttons} />
        {model.canClear ? <Button label={labels.remove} tone="danger-solid" width="full"
          disabled={Boolean(pending)} onPress={clear} palette={buttons} /> : null}
      </View> : null}
      {notice?.kind === 'instance' ? <GroupNote tone="success" palette={colors}>{notice.text}</GroupNote> : null}
      {error?.kind === 'instance' ? <GroupNote tone="danger" palette={colors}>{error.text}</GroupNote> : null}
    </View>
    {model.personalFields?.length ? <View style={styles.cardColumn}>
      <RowGroup title={model.personalTitle || 'Personal credentials'} palette={colors} note={labels.personalHelp}>
        {model.personalFields.map(field => <FieldRow key={field.name}
          field={{ ...field, label: `${labels.your || 'Your'} ${field.label}`, disabled: false,
            environment: false, usingDefault: false, fallback: false, help: undefined,
            placeholder: field.placeholder === labels.fallback ? undefined : field.placeholder }}
          value={personalValues[field.name]} disabled={false}
          onChange={value => setField(setPersonalValues, field.name, value)}
          colors={colors} labels={labels} />)}
      </RowGroup>
      <View style={styles.actions}>
        <Button label={pending === 'personal' ? labels.personalSaving : labels.personalSave} width="full"
          busy={pending === 'personal'} disabled={Boolean(pending)} onPress={() => submit('personal')}
          palette={buttons} />
      </View>
      {notice?.kind === 'personal' ? <GroupNote tone="success" palette={colors}>{notice.text}</GroupNote> : null}
      {error?.kind === 'personal' ? <GroupNote tone="danger" palette={colors}>{error.text}</GroupNote> : null}
    </View> : null}
    </View>
    {model.defaults?.length ? <View style={styles.defaults}>
      <Text style={[styles.copy, { color: colors.textSecondary }]}>{labels.defaultsTitle}</Text>
      <View style={styles.defaultActions}>
        {model.defaults.map(item => <Button key={item.mediaType} label={item.label} tone="surface"
          onPress={() => onSetDefault?.(item)} palette={buttons} />)}
      </View>
    </View> : null}
    <Modal transparent visible={helpOpen} animationType="fade" accessibilityViewIsModal
      onRequestClose={() => setHelpOpen(false)}>
      <View style={styles.backdrop}>
        <View role="dialog" accessibilityLabel={labels.readOnlyDialogTitle || 'Instance credential access'}
          style={[styles.dialog, { borderColor: colors.surfaceMuted, backgroundColor: colors.surface }]}>
          <Text role="heading" aria-level={2} style={[styles.dialogTitle, { color: colors.text }]}>{labels.readOnlyDialogTitle || 'Instance credential access'}</Text>
          <Text style={[styles.copy, { color: colors.textSecondary }]}>{model.readOnlyReason}</Text>
          <Button label={labels.close} tone="surface" onPress={() => setHelpOpen(false)} palette={buttons} />
        </View>
      </View>
    </Modal>
  </View>;
}

const styles = StyleSheet.create({
  settings: { gap: 12 },
  cardGrid: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'flex-start', gap: 12 },
  cardColumn: { flexGrow: 1, flexBasis: 320, minWidth: 0, gap: 12 },
  defaults: { gap: 8 },
  defaultActions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  copy: { fontSize: 12, lineHeight: 17 },
  actions: { flexDirection: 'column', alignItems: 'stretch', gap: 8 },
  backdrop: { flex: 1, justifyContent: 'center', padding: 16, backgroundColor: 'rgba(0, 0, 0, 0.55)' },
  dialog: { gap: 12, borderWidth: 1, borderRadius: 10, padding: 16 },
  dialogTitle: { fontSize: 16, fontWeight: '600' },
});
