import React from 'react';
import { mountRoot } from '../settings/root';
import { DeviceApprovalCard } from './DeviceApproval';
import { themePalette } from './themePalette';

const palette = themePalette([
  'surface', 'surfaceStrong', 'surfaceMuted', 'text', 'textSecondary', 'textMuted',
  'accentContrast:onAccentStrong',
], {
  border: 'var(--color-border)',
  accent: 'var(--color-indigo-600, #4f46e5)',
  mono: 'ui-monospace, SFMono-Regular, Menlo, monospace',
});

function submit(method, fields, csrfToken) {
  const form = document.createElement('form');
  form.method = method;
  form.action = window.location.pathname;
  const all = method === 'post' ? { csrfmiddlewaretoken: csrfToken, ...fields } : fields;
  Object.entries(all).forEach(([name, value]) => {
    const input = document.createElement('input');
    input.type = 'hidden';
    input.name = name;
    input.value = value;
    form.appendChild(input);
  });
  document.body.appendChild(form);
  form.submit();
}

export function mountDeviceApproval(host, props) {
  return mountRoot(host, <DeviceApprovalCard
    userCode={props.userCode}
    error={props.error}
    success={props.success}
    authorization={props.authorization}
    palette={palette}
    onContinue={code => submit('get', { user_code: code })}
    onDecide={action => submit('post', { user_code: props.userCode, action }, props.csrfToken)} />);
}
