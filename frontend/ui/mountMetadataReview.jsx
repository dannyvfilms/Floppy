import { uiText } from './uiText';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { View } from 'react-native';
import { mountRoot } from '../settings/root';
import {
  EpisodeOrdering,
  FloppyIdentityControls,
  MetadataMatchResults,
  TvProviderSwitch,
} from './MetadataReview';
import { MetadataSection } from './MetadataPanel';
import { lockedInput, useFieldLocks } from './fieldLocks';
import { rootStyle } from './rootStyle.web';
import { copyText } from './clipboard.web';
import { metadataFieldRequest } from './floppyIdentity';
import { linkRequest, readThemePalette, submitNativeForm } from '../providers/transport.web';
import { personalMediaRequest } from './detailSecondaryModel';
import { createWebRequest } from './webRequest.web';

function readPalette() {
  const css = rootStyle();
  const token = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  return {
    ...readThemePalette(),
    background: token('--color-page-bg', '#18181b'),
    successSoft: 'rgba(52, 211, 153, 0.2)',
    warningSoft: 'rgba(251, 191, 36, 0.2)',
    accentSoft: 'rgba(99, 102, 241, 0.2)',
    dangerSoft: 'rgba(248, 113, 113, 0.2)',
    radius: 8,
  };
}

function useLivePalette() {
  const [palette, setPalette] = useState(readPalette);
  useEffect(() => {
    if (typeof MutationObserver === 'undefined' || typeof document === 'undefined') return undefined;
    const observer = new MutationObserver(() => setPalette(readPalette()));
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['class', 'style', 'data-theme'],
    });
    return () => observer.disconnect();
  }, []);
  return palette;
}

function submitForm(action, csrf, fields) {
  return submitNativeForm({ action, csrf, values: fields });
}

function navigate(url) {
  if (url) window.location.assign(url);
}

function EpisodeOrderingAdapter({ props }) {
  const palette = useLivePalette();

  function review(choice) {
    submitForm(props.actions.review, props.csrf, {
      provider: choice.provider,
      key: choice.key,
    });
  }

  function revert() {
    submitForm(props.actions.revert, props.csrf, { action: 'revert' });
  }

  function apply({ orderId, token, rows }) {
    // One JSON field: per-viewing fields put a long series over Django's field limit.
    submitForm(props.actions.apply, props.csrf, {
      action: 'apply', order_id: orderId, token, rows: JSON.stringify(rows),
    });
  }

  return <EpisodeOrdering
    model={props.model}
    labels={props.labels}
    palette={palette}
    onOpenItem={() => navigate(props.model?.itemUrl)}
    onReview={review}
    onRevert={revert}
    onApply={apply}
    onCancel={() => navigate(props.model?.cancelUrl)} />;
}

function TvProviderSwitchAdapter({ props }) {
  const palette = useLivePalette();
  return <TvProviderSwitch
    model={props.model}
    labels={props.labels}
    palette={palette}
    onMove={() => submitForm(props.actions.move, props.csrf, {
      switch_revision: props.model.switchRevision,
    })}
    onCancel={() => navigate(props.model?.cancelUrl)}
    onBack={() => navigate(props.model?.backUrl)} />;
}

function MetadataMatchResultsAdapter({ host, props }) {
  const palette = useLivePalette();
  const [busyId, setBusyId] = useState(null);
  const [error, setError] = useState('');

  function choose(result) {
    if (busyId) return;
    setBusyId(result.id);
    setError('');
    if (props.model?.variant === 'libraryMove') {
      const values = {
        target_media_type: props.model.targetMediaType,
        target_source: props.model.targetSource,
        target_media_id: result.id,
        return_url: props.model.returnUrl || '',
      };
      if (window.htmx?.ajax) {
        window.htmx.ajax('POST', props.actions.choose, {
          target: props.model.target || host.parentElement,
          swap: 'innerHTML',
          values,
          headers: { 'X-CSRFToken': props.csrf || '' },
        });
        return;
      }
      submitForm(props.actions.choose, props.csrf, values);
      return;
    }
    submitForm(props.actions.choose, props.csrf, {
      provider: props.model?.provider,
      provider_media_id: result.id,
      return_url: props.model?.returnUrl || '',
    });
  }

  return <MetadataMatchResults
    model={props.model}
    labels={props.labels}
    palette={palette}
    busyId={busyId}
    error={error}
    onChoose={choose} />;
}

export function mountEpisodeOrdering(host, props) {
  return mountRoot(host, <EpisodeOrderingAdapter props={props} />);
}

function FloppyIdentityAdapter({ model, props }) {
  const palette = useLivePalette();
  return <FloppyIdentityControls model={model} palette={palette} variant="web" onCopy={copyText}
    linkProps={url => ({ href: url })} onOpen={navigate}
    onSaveField={async (field, value) => {
      const req = metadataFieldRequest(model.metadata_field_url_template, field, value);
      if (!req) throw new Error(uiText('Invalid metadata field action.'));
      await linkRequest({ url: req.path, method: req.method, csrf: props.csrf, values: req.body });
      window.location.reload();
    }}
    onAction={(command, payload) => submitForm(props.action, props.csrf, { ...payload, action: command, intent: props.token })} />;
}

export function mountFloppyIdentity(host, props) {
  const model = { ...props.model };
  if (model.canonical_url) model.canonical_url = new URL(model.canonical_url, window.location.origin).href;
  return mountRoot(host, <FloppyIdentityAdapter model={model} props={props} />);
}

export function mountTvProviderSwitch(host, props) {
  return mountRoot(host, <TvProviderSwitchAdapter props={props} />);
}

export function mountMetadataMatchResults(host, props) {
  return mountRoot(host, <MetadataMatchResultsAdapter host={host} props={props} />);
}

function MetadataSectionAdapter({ host, props }) {
  const palette = useLivePalette();
  const { model } = props;
  const personalAction = useCallback((action, source, data) => {
    const { path, options } = personalMediaRequest(action, source, data);
    return createWebRequest({ csrfToken: props.csrf })(path, options);
  }, [props.csrf]);
  const fields = useMemo(() => (model.rows || []).filter(row => row.name), [model.rows]);
  const { values, locked, change, toggle } = useFieldLocks(fields);
  const [query, setQuery] = useState('');
  const [busy, setBusy] = useState(false);
  const results = useRef(null);
  const timer = useRef(null);

  // With no Save button of its own, the value travels with the General tab's form.
  useEffect(() => {
    if (!model.formId) return undefined;
    const inputs = Object.entries(values).map(([name, value]) => {
      const input = Object.assign(document.createElement('input'), { type: 'hidden', name, value });
      input.setAttribute('form', model.formId);
      host.after(input);
      return input;
    });
    return () => inputs.forEach(input => input.remove());
  }, [host, model.formId, values]);

  function search(text) {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      if (!results.current) return;
      const url = new URL(model.search.url, window.location.origin);
      url.searchParams.set('q', text);
      window.htmx?.ajax('GET', url.pathname + url.search, { target: results.current, swap: 'innerHTML' });
    }, 400);
  }
  useEffect(() => () => clearTimeout(timer.current), []);

  return <MetadataSection model={model} palette={palette} variant="web" values={values} busy={busy} onPersonalAction={personalAction}
    onRemoveAssociation={spec => submitForm(spec.removeAction, props.csrf, { return_url: spec.returnUrl || '' })}
    onChange={change} locked={locked} onToggleLock={toggle}
    onSubmit={() => {
      setBusy(true);
      submitForm(model.submit.action, props.csrf, { ...model.submit.values, ...values,
        ...(model.lockInput ? { [model.lockInput]: lockedInput(locked) } : {}) });
    }}
    linkProps={href => ({ href })} query={query}
    onQuery={text => { setQuery(text); search(text); }}
    onSearchFocus={model.search?.onFocus ? () => search(query) : undefined}
    results={model.search ? <View ref={results} nativeID={model.search.resultsId} /> : null} />;
}

export function mountMetadataSection(host, props) {
  return mountRoot(host, <MetadataSectionAdapter host={host} props={props} />);
}
