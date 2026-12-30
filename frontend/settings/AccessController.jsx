import React, { useRef, useState } from 'react';
import { Text, View } from 'react-native';
import { applicationsFromPayload, tokensFromPayload } from './settingsTransportCore.js';
import { SettingsAccessView } from '../pages/SettingsAccessView';
import { CopyField } from '../ui/CopyField';
import { TrustedPeople } from '../ui/WatchTogether';
import { useCardStatus } from './useCardStatus';
import { t } from './copy.js';

// Account token, app tokens and OAuth grants, on every platform. The host loads
// `data` and supplies the clipboard, the palette and the watch-together API.
export function AccessController({ transport, data, page = 'access', onOpenApplications, palette, copyText, together, heading = true }) {
  const [token, setToken] = useState(data.account.token || '');
  const [tokenStatus, runToken, setTokenStatus] = useCardStatus();
  const [appTokens, setAppTokens] = useState(() => tokensFromPayload(data.tokens));
  const [appStatus, runApp, setAppStatus] = useCardStatus();
  const secretRef = useRef(null);
  const [oneTimeSecret, setOneTimeSecret] = useState(null);
  const [applications, setApplications] = useState(() => applicationsFromPayload(data.applications));
  const [applicationStatus, runApplication] = useCardStatus();

  async function regenerate() {
    const result = await runToken(
      () => transport.regenerateAccountToken(),
      t('Token regenerated successfully.'),
      t('Could not regenerate the token.'),
    );
    setToken(result?.token || '');
  }

  async function createToken({ name, expiresInDays, scopes }) {
    const created = await runApp(
      () => transport.createAppToken({ name, expiresInDays, scopes }),
      result => t("Created token '{name}'. Copy the secret now.", { name: result.name }),
      t('Could not create the token.'),
    );
    secretRef.current = created.secret;
    setOneTimeSecret({ id: created.id, name: created.name, preview: `${created.prefix}…` });
    const [row] = tokensFromPayload({ results: [created], scope_choices: [] }).tokens;
    setAppTokens(current => ({ ...current, tokens: [row, ...current.tokens] }));
  }

  async function revokeToken(item) {
    await runApp(() => transport.revokeAppToken({ id: item.id }), t("Revoked token '{name}'.", { name: item.name }), t('Could not revoke the token.'));
    setAppTokens(current => ({ ...current, tokens: current.tokens.filter(entry => entry.id !== item.id) }));
    if (oneTimeSecret?.id === item.id) {
      secretRef.current = null;
      setOneTimeSecret(null);
    }
  }

  async function revokeApplication(application) {
    await runApplication(
      () => transport.revokeApplication({ clientId: application.clientId }),
      t("Access for '{name}' revoked.", { name: application.name }),
      t('Could not revoke access.'),
    );
    setApplications(current => current.filter(entry => entry.id !== application.id));
  }

  const value = (text, label) => <CopyField variant="inline" label={label} palette={palette}
    valueSlot={<Text selectable accessibilityLabel={label} style={{ color: palette.textSecondary, fontFamily: 'monospace', fontSize: 13 }}>{text}</Text>}
    onCopy={async () => { await copyText(text); return true; }} />;

  return <View style={{ gap: 12 }}>
    <SettingsAccessView
      heading={heading}
      applicationsOnly={page === 'applications'} onOpenApplications={onOpenApplications}
      accountToken={{
        sessionRequired: !transport.canManageCredentials,
        tokenSlot: token ? <View style={{ flex: 1, minWidth: 0 }}>{value(token, t('API token'))}</View> : null,
        maskedToken: t('No token yet'), ...tokenStatus, onRegenerate: regenerate,
      }}
      appTokens={{
        secretSlot: oneTimeSecret ? <View style={{ flex: 1, minWidth: 0 }}>{value(secretRef.current, t('New token secret'))}</View> : null,
        model: { sessionRequired: !transport.canManageCredentials, tokens: appTokens.tokens, scopes: appTokens.scopes, presetScopes: appTokens.presetScopes, oneTimeSecret, collapsible: true },
        ...appStatus, onCreate: createToken, onRevoke: revokeToken,
      }}
      applications={{ applications, ...applicationStatus, onRevoke: revokeApplication }}
      palette={palette} />
    {together && page !== 'applications' ? <TrustedPeople api={together} variant="inset" palette={palette} /> : null}
  </View>;
}
