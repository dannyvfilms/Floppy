import { uiText } from '../ui/uiText';
import React from 'react';
import { View } from 'react-native';
import { AccessTokenCard, AppTokensCard, AuthorizedApplicationsCard } from '../settings/AccessSettings';
import { GroupedRow, RowGroup } from '../ui/GroupedRows';
import { SettingsPage } from './SettingsView';

export const settingsAccessCopy = { title: uiText('Access'), copy: '' };

// Account token, application tokens and the way to OAuth grants. Minted secrets
// never enter the model; only masked previews, value slots and copy intents.
export function SettingsAccessView({
  applicationsOnly = false,
  onOpenApplications,
  accountToken = {},
  appTokens = {},
  applications = {},
  heading = true,
  palette = {},
  labels = {},
}) {
  const copy = { ...settingsAccessCopy, ...(labels || {}) };
  return <View><SettingsPage title={copy.title} copy={copy.copy} palette={palette} heading={heading && !applicationsOnly}>
    {applicationsOnly ? <AuthorizedApplicationsCard {...applications} palette={palette} /> : <>
      <AccessTokenCard {...accountToken} palette={palette} />
      <AppTokensCard {...appTokens} palette={palette} />
      <RowGroup palette={palette}>
        <GroupedRow label={uiText('Connected applications')} chevron palette={palette} onPress={onOpenApplications} />
      </RowGroup>
    </>}
  </SettingsPage></View>;
}
