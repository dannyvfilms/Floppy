import React, { useRef, useState } from 'react';
import { mountRoot } from './root';
import { HomeScreenEditor } from './HomeScreenEditor';

// Browser adapter for the shared Home screen editor: theme colours, the list and
// filter-field requests, and the Django form post
// that has always saved this page.
const palette = {
  surface: 'var(--color-surface)',
  surfaceStrong: 'var(--color-surface-strong)',
  surfaceMuted: 'var(--color-surface-muted)',
  surfaceHover: 'var(--color-surface-hover)',
  panel: 'var(--color-panel)',
  rowBackground: 'var(--color-hover-dim)',
  pageBackground: 'var(--color-page-bg)',
  editorBackground: 'var(--color-sidebar)',
  border: 'var(--color-surface-border)',
  strongBorder: 'var(--color-gray-600)',
  switchOff: 'var(--color-gray-600)',
  text: 'var(--color-text)',
  textSecondary: 'var(--color-text-secondary)',
  textMuted: 'var(--color-text-muted)',
  accent: 'var(--color-link)',
  sectionIcon: 'var(--color-slate-300)',
  trashIcon: 'var(--color-gray-400)',
  radius: 'var(--theme-radius)',
};

async function getJson(url, params) {
  const response = await fetch(`${url}?${new URLSearchParams(params)}`, { credentials: 'same-origin' });
  if (!response.ok) throw new Error(response.statusText);
  return response.json();
}

function HomeScreen({ form, ...props }) {
  const [values, setValues] = useState(() => ({
    rows: props.rows,
    mediaTypes: props.mediaTypes,
    showMediaTypeHeaders: props.showMediaTypeHeaders,
    mediaTypeChipsEnabled: props.mediaTypeChipsEnabled,
    mediaTypeChipStyle: props.mediaTypeChipStyle,
  }));
  const requested = useRef(new Set());

  async function loadFilterFields(mediaType) {
    if (requested.current.has(mediaType)) return;
    requested.current.add(mediaType);
    try {
      const { filter_fields: fields = [] } = await getJson(props.filterFieldsUrl, { media_type: mediaType });
      setValues(current => ({
        ...current,
        mediaTypes: (current.mediaTypes || []).map(entry => (entry.media_type === mediaType ? { ...entry, filter_fields: fields } : entry)),
      }));
    } catch {
      requested.current.delete(mediaType);
    }
  }

  function save({ payload, values: submitted }) {
    const field = (name, value) => {
      const input = document.createElement('input');
      input.type = 'hidden';
      input.name = name;
      input.value = value;
      form.appendChild(input);
    };
    form.querySelectorAll('input:not([name="csrfmiddlewaretoken"])').forEach(input => input.remove());
    field('home_screen_sections', JSON.stringify({ rows: payload }));
    field('show_media_type_headers', submitted.showMediaTypeHeaders ? '1' : '0');
    field('home_media_type_chips_present', '1');
    field('home_media_type_chips_enabled', submitted.mediaTypeChipsEnabled ? '1' : '0');
    field('home_media_type_chip_style', submitted.mediaTypeChipStyle);
    (submitted.mediaTypes || []).forEach(entry => {
      if (entry.media_type_chip_color) field(`home_media_type_chip_color_${entry.media_type}`, entry.media_type_chip_color);
    });
    form.submit();
    // The page is navigating away; keep Save busy until it does.
    return new Promise(() => {});
  }

  return <HomeScreenEditor {...values} mediaTypeChipStyles={props.mediaTypeChipStyles} labels={props.labels}
    palette={palette} onChange={setValues} onSave={save} onExpandSection={loadFilterFields}
    searchLists={async (mediaType, query) => (await getJson(props.listSearchUrl, { media_type: mediaType, q: query })).results || []} />;
}

export function mountHomeScreen(host, props) {
  const form = host.parentElement.querySelector('[data-home-screen-form]');
  return mountRoot(host, <HomeScreen form={form} {...props} />);
}
