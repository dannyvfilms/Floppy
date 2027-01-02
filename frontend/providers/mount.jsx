import React, { useCallback, useMemo, useState } from 'react';
import { mountRoot } from '../settings/root';
import { ProviderDetailView } from '../pages/ProviderDetailView';
import { createRemoteProvidersActions, detailFromPayload } from './providersTransportCore';
import { copyText, openExternal, pickBrowserFiles, savePreferenceValues, sessionRequest, submitNativeForm } from './transport.web';
import { themePalette } from '../ui/themePalette';

const palette = themePalette([
  'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted', 'link',
  'accent', 'accentText', 'danger', 'success', 'warning', 'focus', 'badgeBorder', 'badgeBackground',
  'badgeText', 'badgeHover', 'background:surface', 'page:background', 'accentStrong:accent',
  'warningBadgeText:warning',
], {
  radius: 'var(--theme-radius, .5rem)',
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
});

const linkPropsForUrl = url => (url ? { href: url, hrefAttrs: { target: '_blank', rel: 'noopener noreferrer' } } : {});

// A page of this server opens here; another site opens in its own tab.
function openUrl(url) {
  if (!url) return;
  if (new URL(url, window.location.href).origin === window.location.origin) window.location.assign(url);
  else openExternal(url);
}

// Keep each overview row a real link, with the browser's hover hint. RN Web does not forward an HTML title
// on Pressable; the app uses accessibilityHint.
function linkedCards(page) {
  return { ...page, overviewCards: (page.overviewCards || []).map(card => ({
    ...card,
    linkProps: card.url ? {
      href: card.url,
      ref: node => { if (node && card.tooltip) node.setAttribute('title', card.tooltip); },
    } : {},
  })) };
}

function ProviderHost({ payload, guideCopy }) {
  const { csrf, next: returnTo, preferencesUrl } = payload.web;
  const { slug } = payload;
  const actions = useMemo(() => createRemoteProvidersActions(sessionRequest(csrf)), [csrf]);
  const [detail, setDetail] = useState(() => detailFromPayload({ ...payload, guideCopy }));
  const { tab, urls } = detail.page;

  // Every write answers with the server's message, then the tab is read again, so the page never reloads.
  const write = useCallback(action => async (...args) => {
    const result = await action(...args);
    actions.detail(slug, tab).then(next => setDetail(detailFromPayload(next))).catch(() => {});
    return result;
  }, [actions, slug, tab]);
  const post = (action, values) => submitNativeForm({ action, csrf, returnTo, values });
  const metadata = values => actions.metadataAction(slug, values);

  return <ProviderDetailView
    detail={{ ...detail, page: linkedCards(detail.page) }}
    tab={tab}
    palette={palette}
    linkPropsForUrl={linkPropsForUrl}
    onTab={key => window.location.assign(urls[key])}
    onNavigate={url => { if (url) window.location.assign(url); }}
    onOpenUrl={openUrl}
    onCopy={copyText}
    pickFiles={pickBrowserFiles}
    onConnect={write(values => actions.connect(slug, values))}
    // Sign-ins on another site and file uploads are real form posts: the server redirects, and the browser
    // streams a large export instead of holding it in memory. The app has neither, so it uses the API.
    onBrowserConnect={values => post(detail.connection.account?.connectUrl, values)}
    onPostImport={(source, values) => submitNativeForm({ action: source.action, csrf, returnTo, values, encType: 'multipart/form-data' })}
    onDisconnect={write(instanceId => actions.disconnect(slug, instanceId ? { instance_id: instanceId } : {}))}
    onStartLink={values => actions.startLink(slug, values)}
    onPollLink={() => actions.pollLink(slug)}
    onCancelLink={() => actions.cancelLink(slug)}
    onLinked={() => window.location.reload()}
    onSaveCredentials={write((kind, values) => actions.saveCredentials(slug, kind, values))}
    onClearCredentials={write(() => actions.clearCredentials(slug))}
    onSetDefault={write(({ mediaType }) => metadata({ action: 'source', key: mediaType, source: slug }))}
    onSaveForm={write((key, values) => actions.saveForm(slug, key, values, tab))}
    onSavePreferences={values => savePreferenceValues({ url: preferencesUrl, csrf, values })}
    onTest={write(() => actions.test(slug))}
    onSync={write((instanceId, preferences) => actions.sync(slug, instanceId, preferences))}
    onImport={write(form => actions.importNow(slug, form))}
    onFetchActivity={({ page }) => actions.activity(slug, page)}
    onActivityAction={write((path, values) => actions.activityAction(path, values))}
    onLoadCatalogs={() => actions.catalogs(slug)}
    installCredentials={{ onLoad: actions.loadGrants, onCreate: actions.createGrant, onRevoke: actions.revokeGrant }}
    onLoadFieldPreferences={actions.loadFieldPreferences}
    onSaveFieldPreferences={actions.saveFieldPreferences}
    onSaveSource={write(({ key, source, animeMode }) => metadata({ action: 'source', key, source, ...(animeMode ? { animeMode } : {}) }))}
    onMove={write(({ key }) => metadata({ action: 'move', key }))}
    onSaveProxy={write(proxyUrl => metadata({ action: 'proxy', proxyUrl }))}
    onSendStep={(step, values) => actions.sendStep(slug, step, values)}
    onPlaylistTagsStep={(step, values) => actions.playlistTagsStep(step, values)}
    onTrackerStep={(step, request) => actions.trackerStep(slug, step, request)} />;
}

export function mountProvider(host, payload) {
  // Webhook and add-on URLs carry a credential, so the page holds them as hidden inputs, outside the JSON props.
  const guideCopy = Object.fromEntries([...document.querySelectorAll('[data-provider-copy]')]
    .map(input => [input.dataset.providerCopy, input.value]));
  return mountRoot(host, <ProviderHost payload={payload} guideCopy={guideCopy} />);
}
