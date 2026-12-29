import React, { useEffect, useRef, useState } from 'react';
import { SettingsActivityView } from '../../../frontend/pages/SettingsActivityView';
import { ProviderActivityView } from '../../../frontend/providers/ProviderActivityView';
import { renderBrowseSheet } from '../components/AdaptivePresentationSheet';
import { absoluteUrl } from '../data/settingsTransport';
import { copyText } from '../data/fileFlows';
import SettingsLoadState from './SettingsLoadState';
import { useSettingsPalettes } from './settingsPalettes';
import { useSettingsResource } from './useSettingsResource';

export const surface = {
  id: 'SET-ACTIVITY',
  title: 'Activity',
  where: 'Settings, Activity (web: /settings/activity)',
  status: 'in_progress',
  note: 'Periodic imports, paged history, import runs and source cleanup use the shared ProviderActivityView model from /api/v1/imports/activity/. The same endpoint supplies per-user MAL mapping tabs and outbound tracker delivery counts and delegates whitelisted actions to their existing web handlers. Browser comparisons are recorded separately; iOS and Android have not been exercised.',
};

function ActivityForm({ resource, onNavigate }) {
  const { settingsPalette } = useSettingsPalettes();
  const activityPalette = { ...settingsPalette, pageCards: true, pageGap: 24 };
  const [data, setData] = useState(resource.data);
  const [refreshKey, setRefreshKey] = useState(0);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const mapPresentation = payload => {
    const model = payload.presentation || {};
    return { ...Object.fromEntries(Object.entries(model).map(([key, value]) => [key,
      ['schedules', 'results', 'runs', 'cleanup'].includes(key) ? value.map(row => ({
        ...row, sourceLogo: absoluteUrl(resource.transport.serverUrl, row.sourceLogo),
      })) : value,
    ])), active: Boolean(model.active || payload.tracker_activity?.mal?.report?.is_active) };
  };
  async function fetchActivity({ page = 1 } = {}) {
    const next = await resource.transport.loadImportActivity({ page });
    if (mounted.current) setData(next);
    return mapPresentation(next);
  }
  async function act(path, values) {
    const result = await resource.transport.actImportActivity({ path, values });
    await fetchActivity();
    return result;
  }
  async function refreshMappings() {
    const path = data.tracker_activity.actions.mal_full_sync_preview;
    let preview = await resource.transport.actImportActivity({ path, values: {} });
    const started = Date.now();
    const token = preview.token;
    while (preview.pending) {
      if (!mounted.current) throw new Error('Activity was closed.');
      if (Date.now() - started > 900000) throw new Error('Preview is taking too long. Check that the background Celery worker is running.');
      await new Promise(resolve => setTimeout(resolve, 1500));
      if (!mounted.current) throw new Error('Activity was closed.');
      preview = await resource.transport.actImportActivity({ path, values: { token } });
    }
    return preview.mapping_issues || [];
  }
  return <>
    <SettingsActivityView trackerActivity={data.tracker_activity}
      onOpenConnections={() => onNavigate?.('Connections')} onOpenReview={() => onNavigate?.('MetadataReview')} onTrackerAction={async (path, values) => {
      const result = await act(path, values); setRefreshKey(value => value + 1); return result;
    }}
      onRefreshMappings={refreshMappings}
      onMappingSearch={q => resource.transport.actImportActivity({ path: data.tracker_activity.actions.mal_mapping_search, values: { q } })}
      onMappingEpisodes={malId => resource.transport.actImportActivity({ path: data.tracker_activity.actions.mal_mapping_episodes, values: { mal_id: malId } })}
      importsContent={<ProviderActivityView key={refreshKey} renderSheet={renderBrowseSheet} initialData={mapPresentation(data)} showSources headingLevel={2}
        onFetch={fetchActivity} onCopy={copyText} onAction={({ action, values }) => act(action, values)}
        palette={activityPalette} />}
      palette={activityPalette} />
  </>;
}

export default function ActivitySettingsSlot({ onNavigate }) {
  const resource = useSettingsResource(transport => transport.loadImportActivity());
  if (resource.state !== 'ready') {
    return <SettingsLoadState state={resource.state} message={resource.message} onRetry={resource.reload} />;
  }
  return <ActivityForm resource={resource} onNavigate={onNavigate} />;
}
