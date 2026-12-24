import React, { useEffect, useState } from 'react';
import { mountRoot } from '../settings/root';
import { FilterBar } from './FilterBar';
import { ViewToggle } from './ViewToggle';

const rangeFields = {
  rating: { from: 'rating_min', to: 'rating_max' },
  releaseDate: {
    from: 'release_date_from',
    to: 'release_date_to',
    within: 'release_date_within',
    unit: 'release_date_within_unit',
  },
  dateAdded: {
    from: 'date_added_from',
    to: 'date_added_to',
    within: 'date_added_within',
    unit: 'date_added_within_unit',
  },
  completedDate: {
    from: 'completed_date_from',
    to: 'completed_date_to',
    within: 'completed_date_within',
    unit: 'completed_date_within_unit',
  },
};

// The Search media type menu's tokens, so the dropdowns draw like every other app dropdown.
const menuPalette = {
  background: 'var(--color-page-bg)',
  surface: 'var(--color-surface)',
  surfaceStrong: 'var(--color-surface-strong)',
  surfaceMuted: 'var(--color-surface-muted)',
  surfaceHover: 'var(--color-surface-hover)',
  border: 'var(--color-surface-muted)',
  text: 'var(--color-text)',
  textSecondary: 'var(--color-text-secondary)',
  textMuted: 'var(--color-text-muted)',
  accent: 'var(--color-accent)',
  accentStrong: 'var(--color-accent)',
  accentText: 'var(--color-accent-contrast)',
  // The app's filled buttons (Add New Item, the server toolbar's Done button).
  primary: 'var(--color-indigo-600)',
  primaryText: '#fff',
  danger: 'var(--color-danger)',
  disabled: 'var(--color-text-muted)',
  overlay: 'rgba(0, 0, 0, 0.5)',
};

function rangeState(data, fields) {
  if (!fields) {
    return { from: '', to: '', within: '', unit: 'days' };
  }
  return {
    from: data[fields.from] || '',
    to: data[fields.to] || '',
    within: fields.within ? data[fields.within] || '' : '',
    unit: fields.unit ? data[fields.unit] || 'days' : 'days',
  };
}

function readFilters(host, props) {
  const data = window.Alpine?.$data(host);
  if (!data) {
    return props.filters || {};
  }
  const ranges = {};
  for (const range of props.options?.ranges || []) {
    ranges[range.key] = rangeState(data, rangeFields[range.key]);
  }
  const fields = {};
  const modes = {};
  for (const section of props.options?.sections || []) {
    const value = data[section.state];
    fields[section.key] = section.type === 'multi'
      ? (Array.isArray(value) ? value.map(String) : [])
      : (value === undefined || value === null ? '' : String(value));
    if (section.modeState) {
      modes[section.key] = data[section.modeState] || section.modeValue || '';
    }
  }
  return {
    mediaTypes: [...(data.selectedTypes || [])],
    statuses: [...(data.statuses || [])],
    sort: data.sort || '',
    direction: data.direction || 'asc',
    view: data.layout || 'grid',
    groupBy: data.group_by || 'item',
    groupStyle: data.group_style || 'lanes',
    ranges,
    fields,
    modes,
  };
}

// Only a surface the server marks as orderable reads or writes the page's order-editing state.
function readReorder(host, props) {
  const data = props.options?.reorder ? window.Alpine?.$data(host) : null;
  if (!data) {
    return null;
  }
  const available = Boolean(data.canEdit) && data.sort === 'custom' && data.layout !== 'tiers';
  return { available, editing: available && Boolean(data.isOrderEditing) };
}

function writeIntent(data, intent, props) {
  if (intent.type === 'toggle') {
    if (intent.key === 'mediaTypes') data.toggleMediaType?.(intent.value);
    if (intent.key === 'statuses') data.toggleStatus?.(intent.value);
    return;
  }
  if (intent.type === 'set') {
    if (intent.key === 'statuses') {
      data.statuses = intent.value;
    } else if (intent.key === 'view') {
      data.layout = intent.value;
    } else if (intent.key === 'sort') {
      if (typeof data.setSort === 'function') {
        data.setSort(intent.value);
      } else if (typeof data.toggleSort === 'function') {
        data.toggleSort(intent.value);
      } else {
        data.sort = intent.value;
      }
    } else {
      data[intent.key] = intent.value;
    }
    return;
  }
  if (['field', 'toggleField', 'clearField', 'fieldMode', 'fieldText'].includes(intent.type)) {
    const section = props.options?.sections?.find((item) => item.key === intent.key);
    if (!section) {
      return;
    }
    if (intent.type === 'fieldMode') {
      if (section.modeState) {
        data[section.modeState] = intent.value;
      }
      return;
    }
    if (intent.type === 'fieldText') {
      data[section.state] = intent.value;
      data[section.modeState] = intent.mode;
      return;
    }
    if (intent.type === 'clearField') {
      data[section.state] = section.type === 'multi'
        ? []
        : (section.clearValue === undefined ? '' : section.clearValue);
      return;
    }
    if (intent.type === 'toggleField') {
      const current = Array.isArray(data[section.state]) ? data[section.state] : [];
      data[section.state] = current.some((value) => String(value) === String(intent.value))
        ? current.filter((value) => String(value) !== String(intent.value))
        : [...current, intent.value];
      return;
    }
    data[section.state] = intent.value;
    return;
  }
  if (intent.type === 'range') {
    const fields = rangeFields[intent.key];
    if (!fields) {
      return;
    }
    data[fields.from] = intent.value?.from || '';
    data[fields.to] = intent.value?.to || '';
    if (fields.within) {
      data[fields.within] = intent.value?.within || '';
    }
    if (fields.unit) {
      data[fields.unit] = intent.value?.unit || 'days';
    }
    return;
  }
  if (intent.type === 'clear') {
    data.clearFilters?.();
    data.statuses = [];
    if (typeof data.broadMediaTypes === 'function') {
      data.selectedTypes = [...data.broadMediaTypes()];
    }
    return;
  }
  if (intent.type === 'savedView') {
    const view = props.options?.savedViews?.find((item) => item.id === intent.value);
    if (view?.url) {
      window.location.assign(view.url);
    }
  }
}

function csrfToken() {
  const field = document.querySelector('[name="csrfmiddlewaretoken"]');
  if (field?.value) return field.value;
  const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]*)/);
  return match ? decodeURIComponent(match[1]) : '';
}

function Adapter({ host, props }) {
  const [filters, setFilters] = useState(() => readFilters(host, props));
  const [reorder, setReorder] = useState(() => readReorder(host, props));
  // The server-rendered saved-sort state, refreshed in place after a save so
  // the Sort menu keeps telling the truth without a page reload (#1761).
  const [sortDefault, setSortDefault] = useState(() => props.options?.sortDefault || null);

  useEffect(() => {
    let runner = null;
    const bind = () => {
      if (!window.Alpine || runner) {
        return;
      }
      runner = window.Alpine.effect(() => {
        setFilters(readFilters(host, props));
        setReorder(readReorder(host, props));
      });
    };
    if (!window.Alpine) {
      document.addEventListener('alpine:initialized', bind);
      return () => {
        document.removeEventListener('alpine:initialized', bind);
        if (runner) {
          window.Alpine?.release(runner);
        }
      };
    }
    bind();
    return () => {
      if (runner) {
        window.Alpine?.release(runner);
      }
    };
  }, [host, props]);

  function commit(intent) {
    // Saving a default sort is not a filter change: persist it and update
    // the menu state, but never refetch the items already on screen.
    if (intent.type === 'sortDefault') {
      const saveUrl = props.options?.sortDefault?.saveUrl;
      if (!saveUrl) return;
      fetch(saveUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        body: JSON.stringify({ scope: intent.scope, sort: intent.sort, direction: intent.direction }),
      }).then(async (response) => {
        if (!response.ok) throw new Error(`Sort default save failed (${response.status})`);
        const data = await response.json();
        setSortDefault({
          saveUrl,
          saved: data.effective,
          source: data.source,
          global: data.global,
          override: data.override,
          smartRule: data.smart_rule,
        });
      }).catch((error) => {
        console.error('Could not save the default sort.', error);
      });
      return;
    }
    if (intent.type === 'savedView') {
      writeIntent(null, intent, props);
      return;
    }
    const data = window.Alpine?.$data(host);
    if (!data) {
      return;
    }
    // A grouping change redraws the whole library, so it navigates instead of swapping in results.
    if (intent.type === 'groupBy') {
      data.setGroupBy?.(intent.value);
      return;
    }
    if (intent.type === 'groupStyle') {
      data.setGroupStyle?.(intent.value);
      return;
    }
    // Entering or leaving order editing is not a filter change: nothing to refetch.
    if (intent.type === 'reorder') {
      data.isOrderEditing = intent.value;
      return;
    }
    writeIntent(data, intent, props);
    // A smart list in rule editing autosaves each change; its setSort already does so for the sort.
    if (intent.key !== 'view' && intent.key !== 'sort') {
      data.onRuleChange?.();
    }
    if (props.options?.sections?.some(section => section.key === 'title') &&
        (intent.type === 'fieldText' || intent.key === 'author' || intent.type === 'clear')) {
      window.dispatchEvent(new CustomEvent('bulk-actions-clear'));
    }
    if (intent.type === 'set' && intent.key === 'view' && typeof data.layoutHref === 'function') {
      window.location.assign(data.layoutHref(intent.value));
      return;
    }
    // Alpine owns the hidden filter form; wait for its flush before htmx reads it.
    window.setTimeout(() => {
      window.applyFilterChange?.(props.endpoint, props.target, props.formId || 'filter-form');
    }, 0);
  }

  return <FilterBar variant="toolbar" showClear={false} filters={filters} options={{ ...props.options, sortDefault }} labels={props.labels}
    palette={props.palette || menuPalette} busy={props.busy} disabled={props.disabled}
    resultCount={props.resultCount} reorder={reorder} onChange={commit} />;
}

// The layout switch at the end of the row. It is its own root because a page may put a column menu between them.
function ViewAdapter({ host, props }) {
  const read = () => window.Alpine?.$data(host)?.layout || props.value;
  const [value, setValue] = useState(read);
  useEffect(() => {
    let runner = null;
    const bind = () => { runner ??= window.Alpine.effect(() => setValue(read())); };
    if (window.Alpine) bind();
    else document.addEventListener('alpine:initialized', bind);
    return () => {
      document.removeEventListener('alpine:initialized', bind);
      if (runner) window.Alpine?.release(runner);
    };
  }, [host, props]);
  function choose(layout) {
    const data = window.Alpine?.$data(host);
    if (!data) return;
    data.layout = layout;
    if (layout === 'tiers') data.isOrderEditing = false;
    // Alpine owns the hidden filter form; wait for its flush before htmx reads it.
    window.setTimeout(() => {
      const form = document.getElementById(props.formId);
      window.htmx?.ajax('GET', props.endpoint, { source: form, target: props.target, swap: 'innerHTML',
        values: window.htmx.values(form), indicator: props.indicator });
    }, 0);
  }
  return <ViewToggle options={props.views} value={value} label={props.label} closeLabel={props.closeLabel}
    palette={menuPalette} onChange={choose} />;
}

export function mountFilterBar(host, props) {
  return mountRoot(host, props.views ? <ViewAdapter host={host} props={props} /> : <Adapter host={host} props={props} />);
}
