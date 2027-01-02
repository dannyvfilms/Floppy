import React, { useCallback, useEffect, useState } from 'react';
import * as ExpoLinking from 'expo-linking';
import { Alert, AppState, Linking, Text } from 'react-native';
import { providerReturnUrl, watchProviderReturn } from '../data/incomingLinks';
import { ProviderDetailView } from '../../../frontend/pages/ProviderDetailView';
import { Button } from '../../../frontend/ui/Button';
import { resolveServerUrl } from '../data/detailTransportCore';
import { copyText, pickImportFile, saveTextFile } from '../data/fileFlows';
import { createProvidersTransport, detailFromPayload } from '../data/providersTransport';
import { createSettingsTransport } from '../data/settingsTransport';
import { renderBrowseSheet } from '../components/AdaptivePresentationSheet';
import { integrationPalette } from './integrationPalette';
import { palette } from '../theme';
import { SettingsSurface } from './SettingsScreen';

export const surface = {
  id: 'PROVIDER_DETAIL',
  status: 'ported',
  title: 'Provider detail: connect, credentials, webhooks, import, schedules',
  where: 'Providers, one provider (web: /settings/providers/<slug>)',
  note: 'Renders the shared ProviderPageView with ProviderSettingsView bodies from GET /api/v1/providers/<slug>/. Credentials are write-only. Trakt, Storyteller and WeTrakr connect with an in-app device code (start/poll JSON); Trakt, Simkl, Plex, MAL, AniList and TMDB open the provider sign-in in the browser and return through the app scheme (floppy-expo://connect/<slug>). The screen refetches on return and when the app comes to the foreground.',
};

const SIGNED_OUT = 'Sign in to your Floppy server to manage providers.';

export default function ProviderDetailScreen({ params, onBack, navigate }) {
  const slug = params?.slug || '';
  const [transport] = useState(() => createProvidersTransport());
  const [tab, setTab] = useState(params?.tab || 'overview');
  const [detail, setDetail] = useState(null);
  const [state, setState] = useState(transport.mode === 'server' ? 'loading' : 'signedOut');
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);

  useEffect(() => {
    if (transport.mode !== 'server') return undefined;
    let active = true;
    if (!detail) setState('loading');
    transport.detail(slug, tab)
      .then(payload => { if (active) { setDetail(detailFromPayload(payload, transport.serverUrl)); setState('ready'); } })
      .catch(cause => { if (active) { setError(cause?.message || 'This provider could not be loaded.'); setState('error'); } });
    return () => { active = false; };
    // The detail is refetched per tab and after every write.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [transport, slug, tab, reload]);

  const refresh = useCallback(() => setReload(value => value + 1), []);

  const returnTo = providerReturnUrl(ExpoLinking, slug);
  useEffect(() => watchProviderReturn(AppState, ExpoLinking, returnTo, refresh), [returnTo, refresh]);
  const write = useCallback(action => async (...args) => {
    const result = await action(...args);
    refresh();
    return result;
  }, [refresh]);

  const colors = integrationPalette();

  // The template page needs a browser session, so the app downloads it over the API.
  function openUrl(url) {
    if (!url) return;
    if (url.includes('/import/yamtrack/template')) {
      createSettingsTransport().downloadImportTemplate()
        .then(csv => saveTextFile({ name: 'floppy-import-template.csv', text: String(csv || ''), mimeType: 'text/csv' }))
        .catch(cause => Alert.alert('Template not downloaded', cause?.message || 'Try again.'));
      return;
    }
    Linking.openURL(url.startsWith('/') ? resolveServerUrl(url, transport.serverUrl) : url).catch(() => {});
  }

  if (state !== 'ready') {
    const signedOut = state === 'signedOut';
    return <SettingsSurface navigate={navigate}>
      {state === 'loading' ? <Text style={{ color: palette.textMuted }}>Loading provider…</Text> : <>
        <Text accessibilityRole="alert" style={{ color: palette.danger }}>{signedOut ? SIGNED_OUT : error}</Text>
        <Button label={signedOut ? 'Sign In' : 'Retry'} tone="surface" size="base"
          onPress={signedOut ? () => navigate?.('Auth') : refresh} />
      </>}
    </SettingsSurface>;
  }

  return <SettingsSurface navigate={navigate}>
    <ProviderDetailView detail={detail} tab={tab} palette={colors}
      installCredentials={{ onLoad: transport.loadGrants, onCreate: transport.createGrant, onRevoke: transport.revokeGrant,
        sessionRequired: Boolean(detail.settingsModel.guidesSessionRequired) }}
      onTab={setTab}
      renderSheet={renderBrowseSheet}
      onReview={() => navigate?.('NetflixReview')}
      onOpenUrl={openUrl}
      onCopy={text => copyText(text)}
      onStartLink={values => transport.startLink(slug, { ...values, ...(returnTo ? { returnTo } : {}) })}
      onPollLink={() => transport.pollLink(slug)}
      onCancelLink={() => transport.cancelLink(slug)}
      onLinked={refresh}
      onConnect={write(values => transport.connect(slug, values))}
      onDisconnect={write(instanceId => transport.disconnect(slug, instanceId ? { instance_id: instanceId } : {}))}
      onSaveCredentials={write((kind, values) => transport.saveCredentials(slug, kind, values))}
      onClearCredentials={write(() => transport.clearCredentials(slug))}
      pickFiles={async ({ accept }) => { const picked = await pickImportFile({ accept }); return picked ? [picked] : []; }}
      onSavePreferences={values => createSettingsTransport().saveImportSettings(Object.fromEntries(Object.entries({
        frequency: values.frequency, time: values.time, mode: values.mode,
        watchlist_status: values.watchlistStatus, clz_wishlist_status: values.clzWishlistStatus,
      }).filter(([, value]) => value)))}
      onUpload={write((files, values) => transport.importUpload(slug, files, values))}
      onImportFile={write(({ name, content, contentBase64, mode, accountId, media_types }) => transport.importFile(slug, { name, content, contentBase64, mode, accountId, media_types }))}
      onSaveForm={write((key, values) => transport.saveForm(slug, key, values, tab))}
      onLoadFieldPreferences={transport.loadFieldPreferences}
      onSaveFieldPreferences={transport.saveFieldPreferences}
      onSaveSource={write(({ key, source, animeMode }) => transport.metadataAction(slug, { action: 'source', key, source, ...(animeMode ? { animeMode } : {}) }))}
      onMove={write(({ key }) => transport.metadataAction(slug, { action: 'move', key }))}
      onSaveProxy={write(proxyUrl => transport.metadataAction(slug, { action: 'proxy', proxyUrl }))}
      onTest={write(() => transport.test(slug))}
      onSync={write((instanceId, preferences) => transport.sync(slug, instanceId, preferences))}
      onSetDefault={write(({ mediaType }) => transport.metadataAction(slug, { action: 'source', key: mediaType, source: slug }))}
      onFetchActivity={({ page }) => transport.activity(slug, page)}
      onActivityAction={write((path, values) => transport.activityAction(path, values))}
      onLoadCatalogs={() => transport.catalogs(slug)}
      onSendStep={(step, values) => transport.sendStep(slug, step, values)}
      onPlaylistTagsStep={(step, values) => transport.playlistTagsStep(step, values)}
      onTrackerStep={(step, payload) => transport.trackerStep(slug, step, payload)}
      onImport={write(form => transport.importNow(slug, form))} />
  </SettingsSurface>;
}
