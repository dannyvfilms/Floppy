import React, { useEffect, useRef, useState } from 'react';
import { mountRoot } from './root';
import { SettingsCardsView } from '../pages/SettingsCardsView';
import { CardPreview } from './CardPreview';
import { themePalette } from '../ui/themePalette';

// Browser adapter for the shared Media Cards editor: theme colours, one address per media type, the
// preview request and the Django form post that has always saved this page.
const palette = themePalette([
  'background', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted',
  'accent', 'accentStrong', 'accentText', 'accentContrast:onAccentStrong', 'success', 'warning', 'danger',
]);

function Cards({ form, previewUrl, preferencesUrl, catalog, saved, touchActions, availability, availabilityProviders, active, labels }) {
  const initial = useRef({ saved, touchActions, availability });
  const [values, setValues] = useState(initial.current);
  const [type, setType] = useState(active);

  useEffect(() => {
    const follow = () => {
      const entry = catalog.find(({ href }) => new URL(href, window.location.origin).pathname === window.location.pathname);
      if (entry) setType(entry.id);
    };
    window.addEventListener('popstate', follow);
    return () => window.removeEventListener('popstate', follow);
  }, [catalog]);

  function changeType(next) {
    setType(next);
    window.history.pushState({}, '', catalog.find(entry => entry.id === next).href);
  }

  function save({ payload, values: submitted }) {
    form.action = catalog.find(entry => entry.id === type).href;
    form.elements.card_metadata.value = JSON.stringify(payload);
    form.elements.clickable_media_cards.value = submitted.touchActions ? 'on' : 'off';
    form.elements.availability_providers.value = submitted.availability.join(',');
    form.submit();
    // The page is navigating away; keep Save busy until it does.
    return new Promise(() => {});
  }

  async function loadCard(cardType, profile, signal) {
    const response = await fetch(previewUrl, {
      method: 'POST',
      credentials: 'same-origin',
      signal,
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': form.elements.csrfmiddlewaretoken.value },
      body: JSON.stringify({ type: cardType, draft: { types: { [cardType]: profile } } }),
    });
    if (!response.ok) throw new Error(response.statusText);
    return (await response.json()).card;
  }

  return <SettingsCardsView catalog={catalog} active={type} onTypeChange={changeType}
    saved={values.saved} touchActions={values.touchActions}
    availabilityProviders={availabilityProviders} availability={values.availability}
    initialAvailability={initial.current.availability}
    initialSaved={initial.current.saved} initialTouchActions={initial.current.touchActions}
    onChange={setValues} onSave={save} labels={labels} palette={palette}
    preferencesLink={{ linkProps: { href: preferencesUrl } }}
    renderPreview={props => <CardPreview {...props} loadCard={loadCard} cardProps={{ variant: 'grid' }} />} />;
}

export function mountCards(host, props) {
  const form = host.parentElement.querySelector('[data-cards-settings-form]');
  return mountRoot(host, <Cards form={form} {...props} />);
}
