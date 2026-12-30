import { uiLabels, uiMessage, uiText } from '../ui/uiText';
import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Button } from '../ui/Button';
import { DisclosureRow, ExpandableRow, GroupBody, GroupNote, GroupedRow, GroupedSelectRow, GroupedSwitchRow, GroupedTextRow, RowGroup } from '../ui/GroupedRows';
import { ConfirmDialog } from './ConfirmDialog';
import { themePalette } from '../ui/themePalette';

const defaultPalette = themePalette([
  'background', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted',
  'accent', 'accentStrong', 'success', 'warning', 'danger',
], {
  radius: 6,
  focusStyle: {},
});

const defaultLabels = uiLabels({
  accountTokenTitle: 'API Token',
  accountTokenDescription: 'Full access. Used by webhooks and feeds.',
  regenerateRow: 'Regenerate token',
  copy: 'Copy',
  regenerate: 'Regenerate',
  regenerateTitle: 'Regenerate the API token?',
  regenerateCopy: 'The previous token stops working immediately. Webhooks and RSS feed links that use it will fail until they are updated.',
  appTokensTitle: 'App tokens',
  appTokensDescription: 'One token per app, with its own limits.',
  appTokenCreated: 'Token created',
  appTokenCopy: 'Copy it now. Floppy stores only a hash, so this is the only time it can be shown.',
  copySecret: 'Copy secret',
  noAppTokens: 'No app tokens yet.',
  name: 'Name',
  namePlaceholder: 'Nuvio living room',
  expires: 'Expires',
  permissions: 'Permissions',
  presetHint: 'Preset for tracking apps.',
  newToken: 'New token',
  createToken: 'Create token',
  creatingToken: 'Creating token…',
  revoke: 'Revoke',
  revokeTitle: 'Revoke this token?',
  revokeCopy: 'The token stops working immediately. Your other apps are unaffected.',
  expired: 'Expired',
  created: 'Created',
  lastUsed: 'Last used',
  neverUsed: 'Never used',
  expiresOn: 'Expires',
  catalogTitle: 'Install credentials',
  catalogDescription: 'Create one credential per install. Revoking it breaks only that install, not your account token.',
  noGrants: 'No install credentials yet. The add-on URL uses your account token.',
  installName: 'Install name',
  installPlaceholder: 'Living room TV',
  allowPlayback: 'Mark items in progress on playback',
  createInstall: 'Create install',
  creatingInstall: 'Creating install…',
  catalogsOnly: 'Catalogs only',
  oauthTitle: 'Connected applications',
  oauthDescription: 'Apps signed in with a device code.',
  noApplications: 'No connected applications',
  clientRevoked: 'Client revoked',
  connected: 'Connected',
  oauthRevoke: 'Revoke access',
  oauthRevokeTitle: 'Revoke application access?',
  oauthRevokeCopy: 'Every OAuth token issued to this application for your account is revoked immediately.',
});

const expiryOptions = [
  { value: '', label: uiText('Never') },
  { value: '30', label: uiText('30 days') },
  { value: '90', label: uiText('90 days') },
  { value: '365', label: uiText('1 year') },
];

function StatusNote({ error, success, palette }) {
  if (!error && !success) return null;
  return <GroupNote tone={error ? 'danger' : 'success'} palette={palette}>{error || success}</GroupNote>;
}

const SESSION_NOTE = uiText('Sign in with your username and password to manage this.');

export function AccessTokenCard({
  sessionRequired = false,
  tokenSlot,
  labels: suppliedLabels,
  maskedToken = '••••••••••••',
  busy = false,
  error,
  success,
  palette = {},
  onCopy,
  onRegenerate,
}) {
  const colors = { ...defaultPalette, ...palette };
  const labels = { ...defaultLabels, ...suppliedLabels };
  const [confirming, setConfirming] = useState(false);
  const [confirmError, setConfirmError] = useState('');

  async function regenerate() {
    setConfirmError('');
    try {
      await onRegenerate?.();
      setConfirming(false);
    } catch (failure) {
      setConfirmError(failure?.message || uiText('Could not regenerate the token.'));
    }
  }

  if (sessionRequired) return <RowGroup title={labels.accountTokenTitle} note={SESSION_NOTE} palette={colors} />;

  return <View style={styles.stack}>
    <RowGroup title={labels.accountTokenTitle} note={labels.accountTokenDescription} palette={colors}>
      <GroupBody style={styles.secretRow}>
        {tokenSlot || <Text style={[styles.secret, { color: colors.textSecondary }]}>{maskedToken}</Text>}
        {tokenSlot ? null : <Button label={labels.copy} tone="surface" size="sm" width="auto" onPress={onCopy} />}
      </GroupBody>
      <GroupedRow label={labels.regenerateRow} tone="danger" disabled={Boolean(busy)} palette={colors}
        onPress={() => { setConfirmError(''); setConfirming(true); }} />
    </RowGroup>
    <StatusNote error={error} success={success} palette={colors} />
    <ConfirmDialog visible={confirming} title={labels.regenerateTitle} message={labels.regenerateCopy}
      warning={uiText("This cannot be undone.")} confirmLabel={labels.regenerate} busy={busy}
      error={confirmError} palette={colors}
      onCancel={() => setConfirming(false)} onConfirm={regenerate} />
  </View>;
}

export function AppTokensCard({
  secretSlot,
  model = {},
  busy = false,
  error,
  success,
  palette = {},
  onCreate,
  onRevoke,
  onCopySecret,
}) {
  const colors = { ...defaultPalette, ...palette };
  const labels = { ...defaultLabels, ...(model.labels || {}) };
  const tokens = model.tokens || [];
  const scopes = model.scopes || [];
  const expiry = model.expiryOptions || expiryOptions;
  const [name, setName] = useState('');
  const [expiresInDays, setExpiresInDays] = useState('');
  const [selectedScopes, setSelectedScopes] = useState(model.presetScopes || []);
  const [pending, setPending] = useState(null);
  const [confirmError, setConfirmError] = useState('');
  const [formError, setFormError] = useState('');
  const [creating, setCreating] = useState(false);
  const [formOpen, setFormOpen] = useState(false);

  function toggleScope(value, active) {
    setSelectedScopes(current => active ? [...current, value] : current.filter(item => item !== value));
  }

  async function create() {
    setFormError('');
    if (!name.trim()) {
      setFormError(uiText('Give the token a name.'));
      return;
    }
    if (!selectedScopes.length) {
      setFormError(uiText('Choose at least one permission.'));
      return;
    }
    setCreating(true);
    try {
      await onCreate?.({ name: name.trim(), expiresInDays, scopes: selectedScopes });
      setName('');
      setExpiresInDays('');
      setFormOpen(false);
    } catch (failure) {
      setFormError(failure?.message || uiText('Could not create the token.'));
    } finally {
      setCreating(false);
    }
  }

  async function revoke() {
    setConfirmError('');
    try {
      await onRevoke?.(pending);
      setPending(null);
    } catch (failure) {
      setConfirmError(failure?.message || uiText('Could not revoke the token.'));
    }
  }

  return <View style={styles.stack}>
    <RowGroup title={labels.appTokensTitle} note={labels.appTokensDescription} palette={colors}>
      {tokens.length ? tokens.map(token => <ExpandableRow key={token.id} palette={colors} label={token.name}
        summary={token.expired ? labels.expired : `${token.prefix}…`}>
        <GroupedRow label={labels.created} value={token.createdAt} multiline palette={colors} />
        <GroupedRow label={labels.lastUsed} value={token.lastUsedAt || uiText('Never')} multiline palette={colors} />
        {token.expiresAt ? <GroupedRow label={labels.expiresOn} value={token.expiresAt} multiline palette={colors} /> : null}
        <GroupedRow label={labels.permissions} value={(token.scopes || []).join(', ')} multiline wrap palette={colors} />
        <GroupedRow label={labels.revoke} tone="danger" disabled={Boolean(busy)} palette={colors}
          onPress={() => { setConfirmError(''); setPending(token); }} />
      </ExpandableRow>) : <GroupedRow label={labels.noAppTokens} palette={colors} />}
    </RowGroup>
    {model.oneTimeSecret ? <RowGroup title={`${labels.appTokenCreated}: ${model.oneTimeSecret.name}`} note={uiText("Shown once. Copy it before you leave.")} palette={colors}>
      <GroupBody style={styles.secretRow}>
        {secretSlot || <Text style={[styles.secret, { color: colors.textSecondary }]}>{model.oneTimeSecret.preview || 'flp_new…'}</Text>}
        {secretSlot ? null : <Button label={labels.copySecret} tone="surface" size="sm" width="auto" onPress={onCopySecret} />}
      </GroupBody>
    </RowGroup> : null}
    <StatusNote error={error} success={success} palette={colors} />
    {model.sessionRequired ? <GroupNote palette={colors}>{SESSION_NOTE}</GroupNote> : <>
      <RowGroup palette={colors}>
        <DisclosureRow label={labels.newToken} open={formOpen || !model.collapsible} palette={colors}
          onPress={() => setFormOpen(value => !value)}>
          <GroupedTextRow label={labels.name} value={name} placeholder={labels.namePlaceholder} maxLength={255}
            palette={colors} onChangeText={setName} />
          <GroupedSelectRow label={labels.expires} name="expires_in_days" value={expiresInDays} options={expiry}
            palette={colors} onChange={event => setExpiresInDays(event.target.value)} />
        </DisclosureRow>
      </RowGroup>
      {formOpen || !model.collapsible ? <>
        <RowGroup title={labels.permissions} note={labels.presetHint} palette={colors}>
          {scopes.map(scope => <GroupedSwitchRow key={scope.value} id={`scope-${scope.value}`} label={scope.value}
            help={scope.description} value={selectedScopes.includes(scope.value)} palette={colors}
            onValueChange={active => toggleScope(scope.value, active)} />)}
        </RowGroup>
        {formError ? <GroupNote tone="danger" palette={colors}>{formError}</GroupNote> : null}
        <Button label={creating ? labels.creatingToken : labels.createToken} busy={creating} width="full"
          disabled={creating || Boolean(busy)} onPress={create} />
      </> : null}
    </>}
    <ConfirmDialog visible={Boolean(pending)} title={labels.revokeTitle} message={labels.revokeCopy}
      warning={pending ? uiMessage("%(value_1)s stops working immediately.", pending.name) : undefined}
      confirmLabel={labels.revoke} busy={Boolean(busy)} error={confirmError}
      palette={colors}
      onCancel={() => setPending(null)} onConfirm={revoke} />
  </View>;
}

export function CatalogGrantsCard({
  sessionRequired = false,
  oneTimeSecret,
  secretSlot,
  onCopySecret,
  grants = [],
  busy = false,
  error,
  success,
  palette = {},
  onCreate,
  onRevoke,
}) {
  const colors = { ...defaultPalette, ...palette };
  const labels = defaultLabels;
  const [name, setName] = useState('');
  const [allowPlaybackStart, setAllowPlaybackStart] = useState(true);
  const [pending, setPending] = useState(null);
  const [confirmError, setConfirmError] = useState('');
  const [formError, setFormError] = useState('');
  const [creating, setCreating] = useState(false);

  async function create() {
    setFormError('');
    if (!name.trim()) {
      setFormError(uiText('Give the install a name.'));
      return;
    }
    setCreating(true);
    try {
      await onCreate?.({ name: name.trim(), allowPlaybackStart });
      setName('');
      setAllowPlaybackStart(true);
    } catch (failure) {
      setFormError(failure?.message || uiText('Could not create the install credential.'));
    } finally {
      setCreating(false);
    }
  }

  async function revoke() {
    setConfirmError('');
    try {
      await onRevoke?.(pending);
      setPending(null);
    } catch (failure) {
      setConfirmError(failure?.message || uiText('Could not revoke the install credential.'));
    }
  }

  return <View style={styles.grantStack}>
    <RowGroup title={labels.catalogTitle} intro={labels.catalogDescription} palette={colors}>
      {grants.length ? grants.map(grant => <GroupedRow key={grant.id} multiline palette={colors} label={grant.name}
        detail={[grant.lastUsedAt ? `${labels.lastUsed} ${grant.lastUsedAt}` : labels.neverUsed,
          grant.allowPlaybackStart ? '' : labels.catalogsOnly].filter(Boolean).join(' · ')}
        accessory={<Button label={labels.revoke} tone="ghost-danger" size="sm" width="auto" disabled={busy}
          onPress={() => { setConfirmError(''); setPending(grant); }} />} />)
        : <GroupedRow label={labels.noGrants} palette={colors} />}
    </RowGroup>
    {oneTimeSecret ? <RowGroup title={oneTimeSecret.name} note={uiText("Shown once. Copy it before you leave.")} palette={colors}>
      <GroupBody style={styles.secretRow}>
        {secretSlot}
        <Button label={labels.copySecret} tone="surface" size="sm" width="auto" onPress={onCopySecret} />
      </GroupBody>
    </RowGroup> : null}
    {error ? <GroupNote tone="danger" palette={colors}>{error}</GroupNote>
      : success ? <GroupNote tone="success" palette={colors}>{success}</GroupNote> : null}
    {sessionRequired ? <GroupNote palette={colors}>{SESSION_NOTE}</GroupNote> : <>
      <RowGroup title={labels.createInstall} palette={colors}>
        <GroupedTextRow id="grant-name" label={labels.installName} value={name} placeholder={labels.installPlaceholder}
          maxLength={255} error={formError} palette={colors} onChangeText={setName} />
        <GroupedSwitchRow id="grant-playback" label={labels.allowPlayback} value={allowPlaybackStart} palette={colors}
          onValueChange={setAllowPlaybackStart} />
      </RowGroup>
      <Button label={creating ? labels.creatingInstall : labels.createInstall} busy={creating} width="full" size="base"
        disabled={creating || Boolean(busy)} onPress={create} />
    </>}
    <ConfirmDialog visible={Boolean(pending)} title={labels.revokeTitle} message={labels.revokeCopy}
      warning={pending ? uiMessage("%(value_1)s stops working immediately.", pending.name) : undefined}
      confirmLabel={labels.revoke} busy={Boolean(busy)} error={confirmError}
      palette={colors}
      onCancel={() => setPending(null)} onConfirm={revoke} />
  </View>;
}

export function AuthorizedApplicationsCard({
  labels: suppliedLabels,
  applications = [],
  busy = false,
  error,
  success,
  palette = {},
  onRevoke,
}) {
  const colors = { ...defaultPalette, ...palette };
  const labels = { ...defaultLabels, ...suppliedLabels };
  const [pending, setPending] = useState(null);
  const [confirmError, setConfirmError] = useState('');

  async function revoke() {
    setConfirmError('');
    try {
      await onRevoke?.(pending);
      setPending(null);
    } catch (failure) {
      setConfirmError(failure?.message || uiText('Could not revoke access.'));
    }
  }

  return <View style={styles.stack}>
    <RowGroup title={labels.oauthTitle} note={labels.oauthDescription} palette={colors}>
      {applications.length ? applications.map(application => <ExpandableRow key={application.id} palette={colors}
        label={application.name} summary={application.active ? '' : labels.clientRevoked}>
        <GroupedRow label={uiText("Client ID")} value={application.clientId} multiline wrap palette={colors} />
        {application.connectedAt ? <GroupedRow label={labels.connected} value={application.connectedAt} multiline palette={colors} /> : null}
        {application.lastUsedAt ? <GroupedRow label={labels.lastUsed} value={application.lastUsedAt} multiline palette={colors} /> : null}
        <GroupedRow label={labels.permissions} value={(application.scopes || []).map(scope => scope.label).join(', ')} multiline wrap palette={colors} />
        <GroupedRow label={labels.oauthRevoke} tone="danger" disabled={Boolean(busy)} palette={colors}
          onPress={() => { setConfirmError(''); setPending(application); }} />
      </ExpandableRow>) : <GroupedRow label={labels.noApplications} palette={colors} />}
    </RowGroup>
    <StatusNote error={error} success={success} palette={colors} />
    <ConfirmDialog visible={Boolean(pending)} title={labels.oauthRevokeTitle} message={labels.oauthRevokeCopy}
      warning={pending ? uiMessage("%(value_1)s loses access immediately.", pending.name) : undefined}
      confirmLabel={labels.oauthRevoke} busy={busy} error={confirmError}
      palette={colors}
      onCancel={() => setPending(null)} onConfirm={revoke} />
  </View>;
}

const styles = StyleSheet.create({
  stack: { gap: 12, minWidth: 0 },
  grantStack: { gap: 12, minWidth: 0 },
  secretRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 },
  secret: { fontSize: 13, flexShrink: 1, flexGrow: 1, minWidth: 0 },
});
