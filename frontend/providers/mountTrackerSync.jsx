import React from 'react';
import { mountRoot } from '../settings/root';
import { ProviderSettingsFormView } from './ProviderSettingsFormView';
import { TrackerSyncView } from './TrackerSyncView';
import { confirmAction, openExternal, readThemePalette, submitNativeForm, trackerRequest } from './transport.web';

export function mountTrackerSync(host, model) {
  const palette = readThemePalette();
  return mountRoot(host, <TrackerSyncView
    model={model}
    palette={palette}
    request={(step, payload) => trackerRequest(model, step, payload)}
    onConnect={() => window.location.assign(model.urls.connection)}
    onOpenTitle={openExternal}
    settings={Object.entries(model.forms || {}).map(([key, form]) => <ProviderSettingsFormView key={key} form={form}
      palette={palette} onSubmit={submitNativeForm} onConfirm={confirmAction}
      onSubmitError={error => window.alert(error?.message || model.labels.failedRequest)} />)}
  />);
}
