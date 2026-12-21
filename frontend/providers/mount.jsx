import { uiText } from '../ui/uiText';
import React from 'react';
import { mountRoot } from '../settings/root';
import { ProviderPageView } from './ProviderPageView';
import { ProviderSettingsView } from './ProviderSettingsView';
import { ProviderActivityView } from './ProviderActivityView';
import { ProviderMetadataView } from './ProviderMetadataView';
import { ProviderSendView } from './ProviderSendView';
import {
  confirmAction,
  linkRequest,
  copyText,
  submitNativeForm,
  formRequest,
} from './transport.web';

const palette = {
  background: 'var(--color-surface)',
  surface: 'var(--color-surface)',
  page: 'var(--color-page-bg)',
  surfaceStrong: 'var(--color-surface-strong)',
  surfaceMuted: 'var(--color-surface-muted)',
  border: 'var(--color-surface-border)',
  text: 'var(--color-text)',
  textSecondary: 'var(--color-text-secondary)',
  textMuted: 'var(--color-text-muted)',
  link: 'var(--color-link)',
  accent: 'var(--color-accent)',
  accentStrong: 'var(--color-accent)',
  accentText: 'var(--color-accent-contrast)',
  danger: 'var(--color-error-text)',
  success: 'var(--color-status-clean)',
  warning: 'var(--color-warning-text)',
  focus: 'var(--color-accent)',
  radius: 'var(--theme-radius, .5rem)',
  badgeBorder: 'var(--color-surface-border)',
  badgeBackground: 'var(--color-surface-strong)',
  badgeText: 'var(--color-text-secondary)',
  badgeHover: 'var(--color-surface-hover)',
  fontFamily: 'inherit',
  interactiveStyle: {
    cursor: 'pointer', textDecorationLine: 'none',
    transitionProperty: 'background-color, border-color, color, box-shadow',
  },
  focusStyle: {},
  infoBorder: 'rgba(99, 102, 241, .3)',
  infoBackground: 'rgba(99, 102, 241, .1)',
  infoBadgeBorder: 'rgba(99, 102, 241, .3)',
  infoBadgeBackground: 'rgba(99, 102, 241, .1)',
  infoBadgeText: 'var(--color-info-text)',
  warningBorder: 'rgba(245, 158, 11, .3)',
  warningBackground: 'rgba(245, 158, 11, .1)',
  warningBadgeBorder: 'rgba(245, 158, 11, .4)',
  warningBadgeBackground: 'rgba(245, 158, 11, .2)',
  warningBadgeText: 'var(--color-warning-text)',
};

function draftFromFallback(host, model) {
  // Preserve edits made to the fallback while the lazy module was loading.
  // These are local drafts only; no saved keys arrive in the serialized model.
  const draft = { instance: {}, personal: {} };
  for (const form of host.querySelectorAll('form')) {
    const scope = form.getAttribute('action') === model.credentials?.personalUrl ? 'personal' : 'instance';
    for (const input of form.querySelectorAll('input[name="client_id"], input[name="client_secret"]')) {
      if (!input.disabled && input.value !== input.defaultValue) draft[scope][input.name] = input.value;
    }
  }
  return draft;
}

export function mountProvider(host, model) {
  const draft = draftFromFallback(host, model);
  const t = text => model.labels?.[text] ?? text;
  const navigate = url => { if (url) window.location.assign(url); };
  const credentials = model.credentials;
  const account = model.account || model.accountConnection;
  const metadata = model.metadata;
  const csrf = model.csrf;
  const returnTo = model.next;
  const post = (action, values = {}) => submitNativeForm({ action, csrf, returnTo, values });

  const saveCredentials = (kind, values) => post(kind === 'personal' ? credentials?.personalUrl : credentials?.saveUrl, values);
  const clearCredentials = () => post(credentials?.clearUrl);
  const setDefaultProvider = item => post(item?.action, { source: credentials?.slug });
  const connectAccount = values => post(account?.connectUrl, values);
  const disconnectAccount = instanceId => post(account?.disconnectUrl, instanceId ? { instance_id: instanceId } : {});
  const saveProxy = url => post(metadata?.proxy?.action, { tmdb_proxy_url: url ?? '' });
  const saveSource = ({ source, animeMode, action }) => post(action, {
    source,
    ...(animeMode !== undefined ? { anime_library_mode: animeMode } : {}),
  });
  const moveEntries = ({ action }) => post(action);

  async function fetchActivity({ page, signal }) {
    if (!model.activityUrl) throw new Error(uiText('Activity is not available.'));
    const separator = model.activityUrl.includes('?') ? '&' : '?';
    const response = await fetch(`${model.activityUrl}${separator}page=${page}`, {
      signal,
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
    });
    if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
      throw new Error(uiText('Activity unavailable'));
    }
    return response.json();
  }

  const onOpenLink = url => { if (url) window.open(url, '_blank', 'noopener'); };
  const linkPropsForUrl = url => url ? {
    href: url,
    hrefAttrs: { target: '_blank', rel: 'noopener noreferrer' },
  } : {};
  const browserModel = {
    ...model,
    overviewCards: (model.overviewCards || []).map(card => ({
      ...card,
      linkProps: card.url ? {
        href: card.url,
        // RN Web does not forward an HTML title on Pressable. Keep the real
        // browser hover hint in the web adapter; native uses accessibilityHint.
        ref: node => {
          if (node && card.tooltip) node.setAttribute('title', card.tooltip);
        },
      } : {},
    })),
  };

  return mountRoot(host, <ProviderPageView
    model={browserModel}
    draft={draft}
    palette={palette}
    onOpenUrl={navigate}
    onNavigate={navigate}
    slots={{
      connection: ({ palette: slotPalette, buttonPalette }) => <ProviderSettingsView
        model={{ ...model, credentials, account, labels: model.labels }}
        tab="connection"
        palette={slotPalette}
        buttonPalette={buttonPalette}
        onSave={saveCredentials}
        onClear={clearCredentials}
        onOpenLink={onOpenLink}
        linkPropsForUrl={linkPropsForUrl}
        onSetDefault={setDefaultProvider}
        onFollowUp={navigate}
        onConnect={connectAccount}
        onDisconnect={disconnectAccount}
        onCopy={copyText}
        labels={model.credentials?.labels}
      />,
      activity: ({ palette: slotPalette, buttonPalette }) => <ProviderActivityView
        model={{ labels: model.labels, csrf, next: returnTo }}
        palette={slotPalette}
        buttonPalette={buttonPalette}
        onFetch={fetchActivity}
        onCopy={copyText}
        onConfirm={confirmAction}
        onSubmit={submitNativeForm}
        t={t}
      />,
      sync: model.send ? ({ palette: slotPalette, buttonPalette }) => <ProviderSendView
        send={model.send}
        // A crashed server answers with a web page; say the standard line, not the parser error.
        request={(step, values) => formRequest({ url: model.send.urls[step], csrf, values })
          .catch(() => { throw new Error(model.send.labels.failed); })}
        palette={slotPalette}
        buttonPalette={buttonPalette}
      /> : null,
      metadata: ({ palette: slotPalette, buttonPalette }) => <ProviderMetadataView
        model={model}
        palette={slotPalette}
        buttonPalette={buttonPalette}
        onLoadFieldPreferences={() => linkRequest({ url: model.metadata.fieldPreferencesUrl, method: 'GET', csrf })}
        onSaveFieldPreferences={values => linkRequest({ url: model.metadata.fieldPreferencesUrl, method: 'PATCH', csrf, values })}
        onSaveProxy={saveProxy}
        onSaveSource={saveSource}
        onMove={moveEntries}
        onOpenLink={navigate}
      />,
    }}
  />);
}
