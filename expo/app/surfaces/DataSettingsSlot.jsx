import React from 'react';
import { ExportsController, loadExports } from '../../../frontend/settings/ExportsController';
import { resolveServerUrl } from '../data/detailTransportCore';
import { copyText, saveTextFile } from '../data/fileFlows';
import SettingsLoadState from './SettingsLoadState';
import { useSettingsPalettes } from './settingsPalettes';
import { useSettingsResource } from './useSettingsResource';

export default function DataSettingsSlot({ page = 'data', onOpenRss }) {
  const { settingsPalette } = useSettingsPalettes();
  const resource = useSettingsResource(loadExports);
  if (resource.state !== 'ready') {
    return <SettingsLoadState state={resource.state} message={resource.message} onRetry={resource.reload} />;
  }
  return <ExportsController transport={resource.transport} data={resource.data} page={page} onOpenRss={onOpenRss}
    palette={settingsPalette} copyText={copyText} saveTextFile={saveTextFile}
    resolveAsset={url => resolveServerUrl(url, resource.transport.serverUrl)} />;
}
