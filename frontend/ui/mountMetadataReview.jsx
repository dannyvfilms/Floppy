import React, { useState } from 'react';
import { mountRoot } from '../settings/root';
import {
  EpisodeOrdering,
  FloppyIdentityControls,
  MetadataMatchResults,
  TvProviderSwitch,
} from './MetadataReview';
import { rootStyle } from './rootStyle.web';
import { copyText } from './clipboard.web';
import { metadataFieldRequest } from './floppyIdentity';
import { linkRequest, readThemePalette, submitNativeForm } from '../providers/transport.web';

function readPalette() {
  const css = rootStyle();
  const token = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  return {
    ...readThemePalette(),
    background: token('--color-page-bg', '#18181b'),
    accentStrong: token('--color-accent-strong', '#4f46e5'),
    success: token('--color-status-clean', '#34d399'),
    successSoft: 'rgba(52, 211, 153, 0.2)',
    warning: token('--color-warning', '#fbbf24'),
    warningSoft: 'rgba(251, 191, 36, 0.2)',
    accentSoft: 'rgba(99, 102, 241, 0.2)',
    danger: token('--color-danger', '#f87171'),
    dangerSoft: 'rgba(248, 113, 113, 0.2)',
    radius: 8,
  };
}

function submitForm(action, csrf, fields) {
  return submitNativeForm({ action, csrf, values: fields });
}

function navigate(url) {
  if (url) window.location.assign(url);
}

function EpisodeOrderingAdapter({ props }) {
  const [palette] = useState(readPalette);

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
    const fields = { action: 'apply', order_id: orderId, token };
    rows.forEach(row => {
      fields[`episodes_${row.id}`] = row.selected;
      fields[`combine_${row.id}`] = row.combine;
      if (row.archive) fields[`archive_${row.id}`] = 'on';
    });
    submitForm(props.actions.apply, props.csrf, fields);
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
  return <TvProviderSwitch
    model={props.model}
    labels={props.labels}
    palette={{
      text: 'var(--color-text)', textMuted: 'var(--color-text-muted)', border: 'var(--color-text)',
      warningBorder: 'rgba(254, 154, 0, 0.4)', warningSoft: 'rgba(254, 154, 0, 0.1)',
      radius: 'var(--theme-radius)', fontFamily: 'inherit',
      focusStyle: { outlineStyle: 'solid', outlineWidth: 2, outlineColor: 'var(--color-accent)' },
    }}
    onMove={() => submitForm(props.actions.move, props.csrf, {
      switch_revision: props.model.switchRevision,
    })}
    linkProps={href => ({ href })} />;
}

function MetadataMatchResultsAdapter({ host, props }) {
  const [palette] = useState(readPalette);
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

export function mountFloppyIdentity(host, props) {
  const model = { ...props.model };
  if (model.canonical_url) model.canonical_url = new URL(model.canonical_url, window.location.origin).href;
  return mountRoot(host, <FloppyIdentityControls model={model} palette={readPalette()} onCopy={copyText}
    linkProps={url => ({ href: url })} onOpen={navigate}
    onSaveField={async (field, value) => {
      const req = metadataFieldRequest(model.metadata_field_url_template, field, value);
      if (!req) throw new Error('Invalid metadata field action.');
      await linkRequest({ url: req.path, method: req.method, csrf: props.csrf, values: req.body });
      window.location.reload();
    }}
    onAction={(command, payload) => submitForm(props.action, props.csrf, { ...payload, action: command, intent: props.token })} />);
}

export function mountTvProviderSwitch(host, props) {
  return mountRoot(host, <TvProviderSwitchAdapter props={props} />);
}

export function mountMetadataMatchResults(host, props) {
  return mountRoot(host, <MetadataMatchResultsAdapter host={host} props={props} />);
}

