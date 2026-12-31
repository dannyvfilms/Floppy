import React from 'react';
import { View } from 'react-native';
import { actionIcons } from './actionIcons';
import { GroupedRow, RowGroup } from './GroupedRows';
import { themePalette } from './themePalette';

const defaultPalette = themePalette([
  'text', 'textSecondary', 'textMuted', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'success',
  'danger', 'badgeBorder', 'badgeBackground', 'badgeText', 'badgeHover',
], {
  background: '#27272a',
  radius: 8,
  focusStyle: {},
});

const defaultCopy = {
  title: 'Static cache',
  note: 'Kept by this browser.',
  unavailable: 'The service worker status could not be read in this browser.',
  unsupportedBrowser: 'This browser does not support service workers.',
  unsupportedNative: 'Not available in the native app. Native builds update through the app distribution channel.',
  refreshLabel: 'Check status',
  labels: {
    registration: 'Service worker',
    active: 'Active worker',
    controlled: 'Page controlled',
    scope: 'Scope',
    caches: 'Static caches',
  },
  values: {
    registered: 'Registered',
    notRegistered: 'Not registered',
    active: 'Running',
    inactive: 'Not running',
    controlled: 'Yes',
    uncontrolled: 'No',
    unsupported: 'Unsupported',
    none: 'None',
  },
};

const rowIcons = {
  registration: actionIcons.sync,
  active: actionIcons.pulse,
  controlled: actionIcons.circleCheck,
  scope: actionIcons.globe,
  caches: actionIcons.database,
};

/** Web-specific service-worker and static-cache information. The browser
 * adapter supplies the state; native callers get the honest not-applicable copy.
 */
export function CacheStatusCard({
  status = {},
  onRefresh,
  busy = false,
  palette = {},
  copy = {},
}) {
  const colors = { ...defaultPalette, ...palette };
  const text = { ...defaultCopy, ...copy, labels: { ...defaultCopy.labels, ...(copy.labels || {}) }, values: { ...defaultCopy.values, ...(copy.values || {}) } };
  const supported = status.supported !== false;
  const unsupportedCopy = status.reason === 'unsupported'
    ? text.unsupportedBrowser
    : status.reason === 'unavailable' ? text.unavailable : text.unsupportedNative;
  const caches = Array.isArray(status.cacheNames) && status.cacheNames.length
    ? status.cacheNames.join(', ')
    : text.values.none;
  const rows = supported ? [
    ['registration', status.registered ? text.values.registered : text.values.notRegistered],
    ['active', status.active ? text.values.active : text.values.inactive],
    ['controlled', status.controlled ? text.values.controlled : text.values.uncontrolled],
    ['scope', status.scope || '-'],
    ['caches', caches],
  ] : [];

  return <View><RowGroup title={text.title} headingLevel={3} palette={colors} note={supported ? text.note : unsupportedCopy}>
    {rows.map(([key, value]) => <GroupedRow key={key} icon={rowIcons[key]} label={text.labels[key]} value={value} palette={colors} />)}
    {supported && onRefresh ? <GroupedRow key="refresh" icon={actionIcons.refresh} label={text.refreshLabel} tone="accent" disabled={busy}
      onPress={onRefresh} palette={colors} /> : null}
  </RowGroup></View>;
}
