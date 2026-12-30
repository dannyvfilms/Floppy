import { uiText } from '../ui/uiText';
import React, { useEffect, useRef, useState } from 'react';
import { mountRoot } from '../settings/root';
import { ImportPreferencesCard } from './ImportSettings';
import { readThemePalette, saveConnectionChoice, savePreferenceValues } from './transport.web';

const modeOptions = [
  { value: 'history', label: uiText('History') },
  { value: 'watchlist', label: uiText('Watchlist') },
  { value: 'update_collection', label: uiText('Collection') },
];
const overrideOptions = [
  { value: 'new', label: uiText('New Items Only') },
  { value: 'overwrite', label: uiText('Overwrite Existing') },
];
const frequencyOptions = [
  { value: 'once', label: uiText('One Time Import') },
  { value: 'daily', label: uiText('Every Day') },
  { value: '2days', label: uiText('Every 2 Days') },
];

function translatedOptions(options, t) {
  return options.map(option => ({ ...option, label: t(option.label) }));
}

function preferencesModel(initial, t) {
  return {
    title: initial.title || t('Import preferences'),
    profile: initial.profile,
    editable: initial.editable,
    fixed: initial.fixed,
    fixedFrequency: initial.fixedFrequency,
    fixedFrequencyHelp: initial.fixedFrequencyHelp,
    values: initial.values || {},
    statuses: initial.statuses || [],
    tags: initial.tags || [],
    tagNames: initial.tagNames || [],
    modeOptions: initial.modeOptions || translatedOptions(modeOptions, t),
    overrideOptions: initial.overrideOptions || translatedOptions(overrideOptions, t),
    frequencyOptions: initial.frequencyOptions || translatedOptions(frequencyOptions, t),
    hideTime: initial.hideTime,
    note: initial.note,
    labels: initial.labels || {},
  };
}

function ImportPreferencesHost({ host, initial }) {
  const t = text => initial.labels?.[text] ?? text;
  const saveUrl = initial.saveUrl;
  const csrf = initial.csrf;
  const parent = host.closest('[x-data]');
  const initialValues = useRef(initial.values || {});
  const [values, setValues] = useState(initialValues.current);

  function broadcast(next) {
    // A connection's own card (`post`) is not the account-wide import choice.
    if (initial.post) return;
    if (parent) parent.importPreferences = next;
    // Fallback file forms may be siblings of the preferences island and may
    // not have an Alpine ancestor. Always synchronize their posted fields.
    const scope = host.closest('[data-settings-page-content]') || document;
    scope.querySelectorAll('[data-import-preference]').forEach(input => {
      input.value = next?.[input.dataset.importPreference] ?? '';
    });
    host.dispatchEvent(new CustomEvent('import-preferences-changed', { bubbles: true, detail: next }));
  }

  useEffect(() => {
    // Publish the saved values once so sibling file-import forms start in sync.
    broadcast(values);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return <ImportPreferencesCard
    model={preferencesModel(initial, t)}
    palette={readThemePalette()}
    onValuesChange={next => { setValues(next); broadcast(next); }}
    onSave={next => {
      setValues(next);
      broadcast(next);
      return initial.post
        ? saveConnectionChoice({ url: saveUrl, csrf, post: initial.post, values: next })
        : savePreferenceValues({ url: saveUrl, csrf, values: next });
    }}
  />;
}

export function mountImportPreferences(host, initial) {
  return mountRoot(host, <ImportPreferencesHost host={host} initial={initial} />);
}
