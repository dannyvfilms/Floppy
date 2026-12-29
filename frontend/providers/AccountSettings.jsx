import { uiLabels, uiText } from '../ui/uiText';
import React, { useState } from 'react';
import { StyleSheet, Text, View, useColorScheme } from 'react-native';
import { Button } from '../ui/Button';
import { Chip } from '../settings/Chip';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { isLightTheme, toneText } from '../settings/statusTones';
import { GroupBody, GroupNote, GroupedRow, GroupedSelectRow, GroupedTextRow, ManagementRow, RowGroup } from '../ui/GroupedRows';
import { themePalette } from '../ui/themePalette';

const defaultPalette = themePalette([
  'background', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted',
  'accent', 'accentStrong', 'success', 'warning', 'danger', 'badgeBorder', 'badgeBackground', 'badgeText',
  'badgeHover',
], {
  radius: 6,
});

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
  disconnectConfirm: 'Syncing stops. What was already imported stays.',
  instanceActions: 'Actions',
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
  server: 'Server',
  lastSync: 'Last sync',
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
}) {
  // Judged on the palette the app passed in: the dark defaults would hide a light theme that omits a colour.
  const light = isLightTheme(palette, useColorScheme());
  const colors = { ...defaultPalette, ...palette, isLight: light };
  const labels = { ...defaultLabels, ...(model.labels || {}) };
  const [values, setValues] = useState({});
  const [editing, setEditing] = useState(false);
  // A saved connection being edited, for providers that hold several at once.
  const [editingId, setEditingId] = useState(null);
  const [pending, setPending] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  // What a pending Disconnect would remove: a saved instance, or `{}` for the account.
  const [removing, setRemoving] = useState(null);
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
    setPending('disconnect');
    setError('');
    setNotice('');
    try {
      await onDisconnect?.(instanceId);
      setValues({});
      setNotice(labels.disconnected);
      setRemoving(null);
    } catch (reason) {
      setError(reason?.message || labels.disconnectError);
    } finally {
      setPending('');
    }
  }

  const fields = showForm ? (model.fields || []) : [];

  return <View style={styles.stack}>
    <RowGroup title={model.title || uiText('Account connection')} palette={colors} intro={[model.description, model.instances?.length ? '' : message].filter(Boolean).join(' ') || null}
      accessory={<Chip label={status} palette={statusPalette(colors, tone)} />}>
      {(model.facts || []).map(fact => <GroupedRow key={fact.label} label={fact.label} value={fact.value} palette={colors} />)}
      {model.summary?.url ? <GroupedRow key="server" label={labels.server} value={model.summary.url} palette={colors} /> : null}
      {model.summary?.lastSync ? <GroupedRow key="synced" label={labels.lastSync} value={model.summary.lastSync} palette={colors} /> : null}
      {model.summary?.error ? <GroupBody key="summary-error"><Text accessibilityRole="alert" style={[styles.copy, { color: colors.danger }]}>{model.summary.error}</Text></GroupBody> : null}
      {(model.instances || []).map(instance => {
        const title = instance.name;
        const detail = instance.error || [instance.connected ? '' : labels.disconnectedStatus, instance.url].filter(Boolean).join(' · ');
        const remove = { label: labels.disconnect, destructive: true, onPress: () => setRemoving(instance) };
        return instance.editable && canConnect ? <ManagementRow key={instance.id} title={title} detail={detail} palette={colors}
          primary={{ label: labels.editInstance, onPress: () => startEdit(instance) }} actions={[remove]}
          menuLabel={`${labels.instanceActions}: ${title}`} closeLabel={labels.close} />
          : <GroupedRow key={instance.id} label={title} detail={detail} multiline palette={colors}
            accessory={<Button label={remove.label} tone="ghost-danger" size="sm" width="auto" disabled={Boolean(pending)}
              onPress={remove.onPress} />} />;
      })}
    </RowGroup>
    {formContent || null}
    {fields.length ? <RowGroup title={editingInstance?.name} palette={colors}>
      {fields.map(field => <FieldRow key={`${editingId || 'new'}-${field.name}`}
        field={editingId && field.name === 'api_key' ? { ...field, required: false } : field}
        value={values[field.name]} onChange={value => change(field.name, value)} colors={colors} />)}
    </RowGroup> : null}
    {showForm ? <View style={styles.actions}>
      <Button label={pending === 'connect' ? labels.saving : (editingId ? labels.saveConnection : (model.submitLabel || (editing || model.saved ? labels.reconnect : labels.connect)))}
        busy={pending === 'connect'} width="full" disabled={Boolean(pending)} onPress={submit} size="base" />
      {editing || editingId ? <Button label={labels.cancel} tone="surface" width="full" disabled={Boolean(pending)}
        onPress={cancelEdit} size="base" /> : null}
    </View> : null}
    {!showForm && !hasInstances && model.editable && canConnect ? <View style={styles.actions}>
      <Button label={labels.edit} tone="surface" width="full" onPress={() => setEditing(true)} size="base" />
    </View> : null}
    {model.saved && !hasInstances ? <View style={[styles.actions, styles.apart]}>
      <Button label={labels.disconnect} tone="ghost-danger" width="full" disabled={Boolean(pending)}
        onPress={() => setRemoving({})} size="base" />
    </View> : null}
    {notice ? <GroupNote tone="success" palette={colors}>{notice}</GroupNote> : null}
    {error && !removing ? <GroupNote tone="danger" palette={colors}>{error}</GroupNote> : null}
    <ConfirmDialog visible={Boolean(removing)} title={removing?.name ? `${labels.disconnect} ${removing.name}` : labels.disconnect}
      message={labels.disconnectConfirm} confirmLabel={labels.disconnect} cancelLabel={labels.cancel}
      busy={pending === 'disconnect'} error={error} palette={colors}
      onCancel={() => { setRemoving(null); setError(''); }} onConfirm={() => disconnect(removing?.id)} />
    {model.followUp ? <>
      <RowGroup title={model.followUp.title} palette={colors} note={model.followUp.description} />
      <Button label={model.followUp.label} width="full" onPress={() => onFollowUp?.(model.followUp)} size="base" />
    </> : null}
  </View>;
}

const styles = StyleSheet.create({
  stack: { gap: 12, minWidth: 0 },
  copy: { fontSize: 13, lineHeight: 19 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  apart: { marginTop: 4 },
});
