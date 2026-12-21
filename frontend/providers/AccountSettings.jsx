import { uiLabels, uiText } from '../ui/uiText';
import React, { useState } from 'react';
import { StyleSheet, Text, View, useColorScheme } from 'react-native';
import { Button } from '../ui/Button';
import { Chip } from '../settings/Chip';
import { isLightTheme, toneText } from '../settings/statusTones';
import { GroupBody, GroupNote, GroupedSelectRow, GroupedTextRow, RowGroup } from '../ui/GroupedRows';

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

const defaultLabels = uiLabels({
  connect: 'Connect',
  reconnect: 'Reconnect',
  addInstance: 'Add instance',
  saving: 'Connecting…',
  saved: 'Connection saved',
  saveError: 'Could not save the connection. Try again.',
  disconnect: 'Disconnect',
  disconnecting: 'Disconnecting…',
  disconnected: 'Connection removed',
  disconnectError: 'Could not disconnect. Try again.',
  edit: 'Edit connection',
  editInstance: 'Edit',
  saveConnection: 'Save connection',
  cancel: 'Cancel',
  connected: 'Connected',
  disconnectedStatus: 'Not connected',
  attention: 'Needs attention',
  connectedMessage: 'This account is connected.',
  disconnectedMessage: 'Connect an account to start syncing.',
  attentionMessage: 'The saved connection needs attention. Reconnect to continue.',
  close: 'Close',
});

function statusPalette(colors, tone) {
  if (tone === 'success') return { ...colors, badgeBorder: colors.success, badgeBackground: 'rgba(16, 185, 129, 0.15)', badgeText: toneText(colors, 'success') };
  if (tone === 'warning') return { ...colors, badgeBorder: colors.warning, badgeBackground: 'rgba(245, 158, 11, 0.15)', badgeText: toneText(colors, 'warning') };
  if (tone === 'info') return { ...colors, badgeBorder: colors.accent, badgeBackground: 'rgba(99, 102, 241, 0.15)', badgeText: toneText(colors, 'info') };
  return { ...colors, badgeBackground: colors.surface };
}

function FieldRow({ field, value, onChange, colors }) {
  if (field.type === 'select') {
    return <GroupedSelectRow id={field.name} name={field.name} label={field.label} palette={colors}
      value={value ?? field.value ?? field.options?.[0]?.value} options={field.options || []}
      disabled={field.disabled} help={field.help} onChange={event => onChange(event.target.value)} />;
  }
  return <GroupedTextRow id={field.name} label={field.label} value={value} onChangeText={onChange}
    placeholder={field.placeholder} help={field.help} masked={field.maskedPreview} secure={field.type === 'password'}
    keyboardType={field.type === 'url' ? 'url' : undefined} editable={!field.disabled}
    autoComplete="off" autoCapitalize="none" palette={colors} />;
}

/**
 * Shared account-connection card. Field metadata, status text and intents come
 * from the adapter; saved credentials and server URLs are never serialized here.
 */
export function AccountSettings({
  model,
  onConnect,
  onDisconnect,
  onFollowUp,
  formContent,
  palette = {},
  buttonPalette = {},
}) {
  // Judged on the palette the app passed in: the dark defaults would hide a light theme that omits a colour.
  const light = isLightTheme(palette, useColorScheme());
  const colors = { ...defaultPalette, ...palette, isLight: light };
  const buttons = { ...defaultButtonPalette, ...buttonPalette };
  // On a light card the shared surface button is the same grey as the card and vanishes, so Edit gets the page colour and a border.
  const editButtons = light ? {
    ...buttons,
    surface: {
      background: (palette.background || '#ffffff'), pressed: palette.surfaceStrong || '#e4e4e7',
      hovered: palette.surface || '#f4f4f5', text: palette.text || '#18181b',
      border: palette.border || '#a1a1aa',
    },
  } : buttons;
  const labels = { ...defaultLabels, ...(model.labels || {}) };
  const [values, setValues] = useState({});
  const [editing, setEditing] = useState(false);
  // A saved connection being edited, for providers that hold several at once.
  const [editingId, setEditingId] = useState(null);
  const [pending, setPending] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const connected = Boolean(model.connected);
  const attention = Boolean(model.attention);
  const hasInstances = Boolean(model.instances?.length);
  const tone = model.statusTone || (connected ? 'success' : attention ? 'warning' : 'neutral');
  const status = model.statusLabel || (connected ? labels.connected : attention ? labels.attention : labels.disconnectedStatus);
  const message = model.message || model.messages?.[connected ? 'connected' : attention ? 'attention' : 'disconnected']
    || (connected ? labels.connectedMessage : attention ? labels.attentionMessage : labels.disconnectedMessage);
  const canConnect = model.canConnect !== false;
  const showForm = canConnect && (hasInstances || !connected || attention || editing);
  const editingInstance = editingId ? (model.instances || []).find(row => row.id === editingId) : null;

  function change(name, value) {
    setValues(current => ({ ...current, [name]: value }));
    setNotice('');
    setError('');
  }

  async function submit() {
    if (pending) return;
    setPending('connect');
    setError('');
    setNotice('');
    try {
      await onConnect?.(editingId ? { ...values, instance_id: editingId } : values);
      setNotice(labels.saved);
      setEditing(false);
      setEditingId(null);
    } catch (reason) {
      setError(reason?.message || labels.saveError);
    } finally {
      setPending('');
    }
  }

  function startEdit(instance) {
    // Saved keys are never serialized, so the key stays blank and means "unchanged".
    setValues({ name: instance.label ?? '', base_url: instance.baseUrl ?? '', username: instance.username ?? '' });
    setEditingId(instance.id);
    setNotice('');
    setError('');
  }

  function cancelEdit() {
    setValues({});
    setEditingId(null);
    setEditing(false);
  }

  async function disconnect(instanceId) {
    if (pending) return;
    setPending(instanceId ? `disconnect-${instanceId}` : 'disconnect');
    setError('');
    setNotice('');
    try {
      await onDisconnect?.(instanceId);
      setValues({});
      setNotice(labels.disconnected);
    } catch (reason) {
      setError(reason?.message || labels.disconnectError);
    } finally {
      setPending('');
    }
  }

  const fields = showForm ? (model.fields || []) : [];
  const summary = [model.summary?.url, model.summary?.lastSync].filter(Boolean).join(' • ');

  return <View style={styles.stack}>
    <RowGroup title={model.title || uiText('Account connection')} palette={colors} intro={[model.description, model.instances?.length ? '' : message].filter(Boolean).join(' ') || null}
      accessory={<Chip label={status} palette={statusPalette(colors, tone)} />}>
      {model.badges?.length ? <GroupBody key="badges" style={styles.badges}>{model.badges.map(badge =>
        <Chip key={badge.label} label={badge.label} palette={statusPalette(colors, badge.tone)} />)}</GroupBody> : null}
      {summary ? <GroupBody key="summary"><Text style={[styles.copy, { color: colors.textMuted }]}>{summary}</Text></GroupBody> : null}
      {model.summary?.error ? <GroupBody key="summary-error"><Text accessibilityRole="alert" style={[styles.copy, { color: colors.danger }]}>{model.summary.error}</Text></GroupBody> : null}
      {(model.instances || []).map(instance => <GroupBody key={instance.id} style={styles.instance}>
        <View style={styles.instanceHeading}>
          <Text style={[styles.instanceName, { color: colors.text }]}>{instance.name}</Text>
          <Chip label={instance.connected ? labels.connected : labels.disconnectedStatus}
            palette={statusPalette(colors, instance.connected ? 'success' : 'neutral')} />
        </View>
        <Text style={[styles.copy, { color: colors.textMuted }]}>{instance.url}</Text>
        {instance.error ? <Text style={[styles.copy, { color: colors.danger }]}>{instance.error}</Text> : null}
        <View style={styles.instanceActions}>
          {instance.editable && canConnect ? <View style={styles.instanceAction}>
            <Button label={labels.editInstance} tone="surface" size="sm" width="full"
              disabled={Boolean(pending)} onPress={() => startEdit(instance)} palette={editButtons} />
          </View> : null}
          <View style={instance.editable && canConnect ? styles.instanceAction : undefined}>
            <Button label={pending === `disconnect-${instance.id}` ? labels.disconnecting : labels.disconnect}
              tone="danger-solid" size="sm" width={instance.editable && canConnect ? 'full' : 'auto'}
              busy={pending === `disconnect-${instance.id}`} disabled={Boolean(pending)}
              onPress={() => disconnect(instance.id)} palette={buttons} />
          </View>
        </View>
      </GroupBody>)}
    </RowGroup>
    {formContent || null}
    {fields.length ? <RowGroup title={editingInstance?.name} palette={colors}>
      {fields.map(field => <FieldRow key={`${editingId || 'new'}-${field.name}`}
        field={editingId && field.name === 'api_key' ? { ...field, required: false } : field}
        value={values[field.name]} onChange={value => change(field.name, value)} colors={colors} />)}
    </RowGroup> : null}
    {showForm ? <View style={styles.actions}>
      <Button label={pending === 'connect' ? labels.saving : (editingId ? labels.saveConnection : (model.submitLabel || (editing || model.saved ? labels.reconnect : labels.connect)))}
        busy={pending === 'connect'} width="full" disabled={Boolean(pending)} onPress={submit} palette={buttons} />
      {editing || editingId ? <Button label={labels.cancel} tone="surface" width="full" disabled={Boolean(pending)}
        onPress={cancelEdit} palette={editButtons} /> : null}
    </View> : null}
    {!showForm && !hasInstances && model.editable && canConnect ? <View style={styles.actions}>
      <Button label={labels.edit} tone="surface" width="full" onPress={() => setEditing(true)} palette={editButtons} />
    </View> : null}
    {model.saved && !hasInstances ? <View style={styles.actions}>
      <Button label={pending === 'disconnect' ? labels.disconnecting : labels.disconnect} tone="danger-solid"
        busy={pending === 'disconnect'} width="full" disabled={Boolean(pending)}
        onPress={() => disconnect()} palette={buttons} />
    </View> : null}
    {notice ? <GroupNote tone="success" palette={colors}>{notice}</GroupNote> : null}
    {error ? <GroupNote tone="danger" palette={colors}>{error}</GroupNote> : null}
    {model.followUp ? <>
      <RowGroup title={model.followUp.title} palette={colors} note={model.followUp.description} />
      <Button label={model.followUp.label} width="full" onPress={() => onFollowUp?.(model.followUp)} palette={buttons} />
    </> : null}
  </View>;
}

const styles = StyleSheet.create({
  stack: { gap: 12, minWidth: 0 },
  copy: { fontSize: 13, lineHeight: 19 },
  badges: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  instance: { gap: 6 },
  instanceHeading: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  instanceActions: { flexDirection: 'row', gap: 8 },
  instanceAction: { flex: 1 },
  instanceName: { flexShrink: 1, fontSize: 14, fontWeight: '600' },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
});
