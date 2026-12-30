import React, { useState } from 'react';
import { AccessController } from '../../../frontend/settings/AccessController';
import { createWatchTogether } from '../../../frontend/ui/watchTogetherApi';
import { getActiveAuthSession } from '../data/authSession';
import { copyText } from '../data/fileFlows';
import SettingsLoadState from './SettingsLoadState';
import { useSettingsPalettes } from './settingsPalettes';
import { useSettingsResource } from './useSettingsResource';

export default function AccessSettingsSlot({ page = 'access', onOpenApplications }) {
  const { settingsPalette } = useSettingsPalettes();
  const resource = useSettingsResource(transport => transport.loadAccess());
  const [together] = useState(() => { const session = getActiveAuthSession(); return session?.request ? createWatchTogether(session.request) : null; });
  if (resource.state !== 'ready') {
    return <SettingsLoadState state={resource.state} message={resource.message} onRetry={resource.reload} />;
  }
  return <AccessController transport={resource.transport} data={resource.data} page={page}
    onOpenApplications={onOpenApplications} palette={settingsPalette} copyText={copyText} together={together} />;
}
