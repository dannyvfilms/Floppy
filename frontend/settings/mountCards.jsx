import React, { useEffect, useRef, useState } from 'react';
import { mountRoot } from './root';
import { SettingsCardsView } from '../pages/SettingsCardsView';
import { MediaCard } from '../ui/MediaCard';
import { themePalette } from '../ui/themePalette';

// Browser adapter for the shared Media Cards editor: theme colours, one address per media type, the
// preview request and the Django form post that has always saved this page.
const palette = themePalette([
  'background', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted',
  'accent', 'accentStrong', 'accentText', 'accentContrast:onAccentStrong', 'success', 'warning', 'danger',
]);

function Preview({ url, form, type, saved }) {
  const [state, setState] = useState({ card: null, failed: false });
  const draft = JSON.stringify(saved[type] || {});
  useEffect(() => {
    const request = new AbortController();
    const timer = setTimeout(() => {
      fetch(url, {
        method: 'POST',
        credentials: 'same-origin',
        signal: request.signal,
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': form.elements.csrfmiddlewaretoken.value },
        body: JSON.stringify({ type, draft: { types: { [type]: JSON.parse(draft) } } }),
      })
        .then(response => { if (!response.ok) throw new Error(response.statusText); return response.json(); })
        .then(({ card }) => setState({ card, failed: false }))
        .catch(error => { if (error.name !== 'AbortError') setState({ card: null, failed: true }); });
    }, 200);
    return () => { clearTimeout(timer); request.abort(); };
  }, [url, form, type, draft]);
  if (state.failed) return <p role="alert" className="text-sm text-[var(--color-text-muted)]">Preview unavailable</p>;
  // The empty box keeps the rows still while the first card loads.
  if (!state.card) return <div aria-busy="true" style={{ aspectRatio: '2 / 3' }} />;
  return <MediaCard variant="grid" model={state.card} readOnly />;
}

function Cards({ form, previewUrl, preferencesUrl, catalog, saved, touchActions, active, labels }) {
  const initial = useRef({ saved, touchActions });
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
    form.submit();
    // The page is navigating away; keep Save busy until it does.
    return new Promise(() => {});
  }

  return <SettingsCardsView catalog={catalog} active={type} onTypeChange={changeType}
    saved={values.saved} touchActions={values.touchActions}
    initialSaved={initial.current.saved} initialTouchActions={initial.current.touchActions}
    onChange={setValues} onSave={save} labels={labels} palette={palette}
    preferencesLink={{ linkProps: { href: preferencesUrl } }}
    renderPreview={props => <Preview {...props} url={previewUrl} form={form} />} />;
}

export function mountCards(host, props) {
  const form = host.parentElement.querySelector('[data-cards-settings-form]');
  return mountRoot(host, <Cards form={form} {...props} />);
}
