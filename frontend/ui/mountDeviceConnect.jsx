import { uiMessage, uiText } from './uiText';
import React, { useState } from 'react';
import { mountRoot } from '../settings/root';
import { DeviceConnectCard } from './DeviceConnect';
import { copyText } from './clipboard';
import { themePalette } from './themePalette';
import { usePoller } from './usePoller';

const palette = themePalette([
  'surface', 'text', 'textSecondary', 'textMuted', 'border', 'surfaceStrong', 'surfaceHover', 'accent',
  'accentContrast:onAccentStrong', 'success', 'warning', 'danger', 'codeBackground:sidebar',
], {
  radius: 6,
  focusStyle: {},
});

function Adapter({ props }) {
  const [state, setState] = useState('waiting');
  const [error, setError] = useState('');

  // Approval happens in another tab or on a phone, so this one keeps asking.
  usePoller(async ({ isCurrent }) => {
    let response;
    try {
      response = await fetch(props.pollUrl, {
        headers: { Accept: 'text/html' },
        credentials: 'same-origin',
      });
    } catch (pollError) {
      if (isCurrent()) setError(uiText('Could not reach Floppy. Checking again shortly.'));
      return true;
    }
    if (!isCurrent()) return false;
    const redirect = response.headers.get('HX-Redirect');
    if (redirect) {
      window.location.assign(redirect);
      return false;
    }
    setError(response.status !== 204 && !response.ok
      ? uiMessage('Authorization check failed (%(value_1)s).', response.status) : '');
    return true;
  }, {
    enabled: state === 'waiting' && !!props.pollUrl,
    restartKey: props.pollUrl,
    intervalMs: Math.max(1, Number(props.interval) || 5) * 1000,
    background: true,
  });

  return <DeviceConnectCard
    code={props.code}
    title={props.title}
    description={props.description}
    state={state}
    error={error}
    labels={props.labels}
    palette={palette}
    onCopy={copyText}
    onOpen={() => {
      if (props.openUrl) window.open(props.openUrl, '_blank', 'noopener,noreferrer');
    }}
    onCancel={() => {
      if (props.cancelUrl) window.location.assign(props.cancelUrl);
    }}
    onRetry={() => {
      if (props.cancelUrl) window.location.assign(props.cancelUrl);
    }} />;
}

export function mountDeviceConnect(host, props) {
  return mountRoot(host, <Adapter props={props} />);
}
