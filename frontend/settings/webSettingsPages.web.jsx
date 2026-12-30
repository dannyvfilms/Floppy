import React, { useEffect, useMemo, useState } from 'react';
import { View } from 'react-native';
import { createRemoteSettingsActions } from './settingsTransportCore.js';
import { copyText, saveTextFile } from '../../expo/app/data/fileFlows.web.js';
import { Button } from '../ui/Button';
import { CacheStatusCard } from '../ui/CacheStatusCard';
import { getCacheStatus } from '../ui/serviceWorkerStatus';
import { getInstallState, openInstallGuide, requestInstall, subscribeInstallState } from '../ui/installPrompt';
import { GroupNote } from '../ui/GroupedRows';
import { createWatchTogether } from '../ui/watchTogetherApi';
import { createWebRequest } from '../ui/webRequest.web';
import { withBasePath } from '../ui/basePath.web.js';
import { AboutController } from './AboutController';
import { AccessController } from './AccessController';
import { ExportsController, loadExports } from './ExportsController';
import { MaintenanceController } from './MaintenanceController';

// Browser adapter: the same screens as the app, signed in by Django's session.
const go = path => window.location.assign(withBasePath(path));

// Browser side of the About page: real links, file downloads, the install prompt
// and the service-worker status, none of which the native app has.
const newTab = { target: '_blank', rel: 'noopener noreferrer' };
const link = url => ({ linkProps: { href: url, hrefAttrs: newTab } });

async function saveFile(spec) {
  const url = withBasePath(spec.path);
  window.location.assign(`${url}${url.includes('?') ? '&' : '?'}download=1`);
}

function useInstall(labels) {
  const [state, setState] = useState(getInstallState);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const [attempted, setAttempted] = useState(false);
  useEffect(() => subscribeInstallState(setState), []);

  async function install() {
    setBusy(true);
    setStatus('');
    setAttempted(true);
    try {
      const result = await requestInstall();
      setStatus(labels[{ accepted: 'installedStatus', dismissed: 'dismissedStatus', failed: 'failedStatus', unavailable: 'unavailableStatus' }[result?.outcome]] || '');
    } catch {
      setStatus(labels.failedStatus || '');
    } finally {
      setBusy(false);
    }
  }

  return { platform: state.platform, busy, status, onInstall: state.canInstall && !attempted ? install : null };
}

function StaticCache({ presentation, palette }) {
  const [status, setStatus] = useState({ loading: true, supported: true });
  const refresh = async () => {
    setStatus(current => ({ ...current, loading: true }));
    setStatus({ ...await getCacheStatus(), loading: false });
  };
  useEffect(() => { refresh(); }, []);
  return <CacheStatusCard status={status} onRefresh={refresh} busy={status.loading}
    copy={presentation.labels} palette={palette} />;
}

function AboutWeb({ transport, data, palette }) {
  const installLabels = data.presentation?.install?.labels || {};
  const install = useInstall(installLabels);
  const guide = data.guideUrl;
  return <AboutController transport={transport} data={data} palette={palette} heading={false}
    // The installed app opens the guide in the same window so Back returns here.
    link={url => url === guide ? { linkProps: { href: url }, onPress: () => openInstallGuide(url) } : link(url)}
    copyText={copyText} saveFile={saveFile} install={install}
    cache={data.presentation?.cache ? <StaticCache presentation={data.presentation.cache} palette={palette} /> : null} />;
}

const PAGES = {
  about: { load: transport => transport.loadAbout(), render: props => <AboutWeb {...props} /> },
  data: { load: loadExports, render: props => <ExportsController {...props} saveTextFile={saveTextFile} copyText={copyText}
    onOpenRss={() => go('/settings/rss')} onPortable={() => go('/export/portable')} heading={false} /> },
  rss: { load: loadExports, render: props => <ExportsController {...props} page="rss" saveTextFile={saveTextFile} copyText={copyText} /> },
  access: { load: transport => transport.loadAccess(), render: props => <AccessController {...props} copyText={copyText}
    onOpenApplications={() => go('/settings/integrations/applications')} heading={false} /> },
  applications: { load: transport => transport.loadAccess(), render: props => <AccessController {...props} page="applications" copyText={copyText} /> },
  maintenance: { load: transport => transport.loadLibraryMaintenance(), render: props => <MaintenanceController {...props} /> },
};

export function WebSettingsPage({ name, csrfToken, palette }) {
  const request = useMemo(() => createWebRequest({ csrfToken }), [csrfToken]);
  const transport = useMemo(() => createRemoteSettingsActions(request), [request]);
  const together = useMemo(() => createWatchTogether(request), [request]);
  const [result, setResult] = useState({ state: 'loading' });
  const [tick, setTick] = useState(0);
  const page = PAGES[name];

  useEffect(() => {
    let active = true;
    setResult({ state: 'loading' });
    page.load(transport)
      .then(data => { if (active) setResult({ state: 'ready', data }); })
      .catch(() => { if (active) setResult({ state: 'error' }); });
    return () => { active = false; };
  }, [page, transport, tick]);

  if (result.state === 'loading') return <GroupNote palette={palette}>Loading…</GroupNote>;
  if (result.state === 'error') return <View style={{ gap: 8, alignItems: 'flex-start' }}>
    <GroupNote tone="danger" palette={palette}>Settings could not be loaded.</GroupNote>
    <Button label="Retry" width="auto" onPress={() => setTick(value => value + 1)} />
  </View>;
  return <View style={{ maxWidth: 720, width: '100%', minWidth: 0 }}>{page.render({ transport, data: result.data, palette, together })}</View>;
}
