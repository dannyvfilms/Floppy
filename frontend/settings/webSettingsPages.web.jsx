import { uiText } from '../ui/uiText';
import React, { useEffect, useMemo, useState } from 'react';
import { View } from 'react-native';
import { createRemoteSettingsActions } from './settingsTransportCore.js';
import { copyText, saveTextFile } from '../../expo/app/data/fileFlows.web.js';
import { Button } from '../ui/Button';
import { GroupNote } from '../ui/GroupedRows';
import { createWatchTogether } from '../ui/watchTogetherApi';
import { createWebRequest } from '../ui/webRequest.web';
import { withBasePath } from '../ui/basePath.web.js';
import { AccessController } from './AccessController';
import { ExportsController, loadExports } from './ExportsController';
import { MaintenanceController } from './MaintenanceController';

// Browser adapter: the same screens as the app, signed in by Django's session.
const go = path => window.location.assign(withBasePath(path));

const PAGES = {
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

  if (result.state === 'loading') return <GroupNote palette={palette}>{uiText('Loading…')}</GroupNote>;
  if (result.state === 'error') return <View style={{ gap: 8, alignItems: 'flex-start' }}>
    <GroupNote tone="danger" palette={palette}>{uiText('Settings could not be loaded.')}</GroupNote>
    <Button label={uiText("Retry")} width="auto" onPress={() => setTick(value => value + 1)} />
  </View>;
  return <View style={{ maxWidth: 720, width: '100%', minWidth: 0 }}>{page.render({ transport, data: result.data, palette, together })}</View>;
}
