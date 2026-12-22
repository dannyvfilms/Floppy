import React, { useMemo } from 'react';
import { Text } from 'react-native';
import { mountRoot } from '../settings/root';
import { createRemoteSearchActions } from '../ui/searchTransportCore';
import { Button } from '../ui/Button';
import { usePalette } from '../ui/ParentPicker.web';
import { createWebRequest } from '../ui/webRequest.web';
import { ManualEntryView } from './ManualEntryView';
import { useManualEntryForm } from './useManualEntryForm';

// Web adapter for the Custom Entry page: the signed-in cookie session and CSRF token reach the
// same API the native app uses. Only the transport differs; the form is the shared view.
function ManualEntryPage({ props }) {
  const palette = usePalette();
  const transport = useMemo(() => createRemoteSearchActions(createWebRequest({ csrfToken: props.csrfToken })), [props.csrfToken]);
  const form = useManualEntryForm(transport);
  if (!form.options) return <>
    <Text style={{ color: palette.textMuted }}>{form.error || props.loading}</Text>
    {form.error ? <Button label={props.retry} palette={palette} onPress={form.retry} /> : null}
  </>;
  return <ManualEntryView palette={palette} {...form.viewProps} />;
}

export function mountManualEntry(host, props) {
  return mountRoot(host, <ManualEntryPage props={props} />);
}
