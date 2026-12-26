import React from 'react';
import { mountRoot } from '../settings/root';
import { StremioAddonConfigurator } from './StremioConfigurator';
import { copyText } from './clipboard';
import { themePalette } from './themePalette';

const palette = themePalette([
  'panel', 'surfaceDim', 'surfaceStrong', 'surfaceHover', 'text', 'textSecondary', 'textMuted', 'accent',
  'warning', 'accentContrast:background',
], {
  border: 'var(--color-border)',
  radius: 6,
  focusStyle: {},
});

function addonBaseUrl() {
  const path = window.location.pathname
    .replace(/\/configure\/?$/, '')
    .replace(/\/c\/[^/]*$/, '');
  return window.location.origin + path;
}

function Adapter({ props }) {
  return <StremioAddonConfigurator
    options={props.options || []}
    selectedIds={props.selectedIds || []}
    baseUrl={addonBaseUrl()}
    labels={props.labels}
    palette={palette}
    onCopy={copyText}
    onInstall={url => {
      window.location.assign(url.replace(/^https?:/, 'stremio:'));
    }} />;
}

export function mountStremioConfig(host, props) {
  return mountRoot(host, <Adapter props={props} />);
}
