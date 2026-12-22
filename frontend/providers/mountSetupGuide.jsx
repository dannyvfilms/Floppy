import React from 'react';
import { mountRoot } from '../settings/root';
import { setupGuideProps } from './ProviderSettingsView';
import { SetupGuide } from '../ui/SetupGuide';
import { copyText, readThemePalette } from './transport.web';

export function mountSetupGuide(host, guide) {
  // Mounting replaces the fallback, so keep the action forms beside the island.
  host.querySelectorAll('form[data-guide-action]').forEach(form => { form.hidden = true; host.before(form); });
  const copy = Object.fromEntries(
    [...host.querySelectorAll('input[data-copy-id]')].map(input => [input.dataset.copyId, input.value]),
  );
  return mountRoot(host, <SetupGuide grouped
    {...setupGuideProps(guide, copy, guide.labels)}
    palette={readThemePalette()}
    onCopy={copyText}
    // An action is a plain server form kept in the fallback, with its CSRF token.
    onAction={key => host.parentElement?.querySelector(`form[data-guide-action="${key}"]`)?.requestSubmit()}
    onOpenLink={(url, label) => { if (url) window.open(url, '_blank', 'noopener'); void label; }}
  />);
}
