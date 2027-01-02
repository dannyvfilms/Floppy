import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { mountRoot } from '../settings/root';
import { GroupSurface, GroupHeading } from './GroupedRows';
import { CollectionCopyDialog, CollectionCopyEditor, CollectionEpisodeList, CollectionEpisodeToggle, CollectionShowMore, collectionSeasonEpisodes } from './CollectionCopies';
import { themePalette } from './themePalette';
import { CollectionFieldValueInputs } from './CollectionCustomFields';
import { ManagerAdapter } from './mountCollectionFields';
import { WebCoverDialog } from './mountArtworkPicker';
import { createWebRequest } from './webRequest.web';

// The web theme's CSS variables as a shared-component palette (React Native Web resolves var()).
export const palette = themePalette([
  'text', 'textSecondary', 'textMuted', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'accent',
  'accentStrong', 'accentContrast', 'danger', 'success', 'warning', 'overlay',
], {
  focusStyle: {},
});

function CopyFieldsAdapter({ host, props }) {
  const [values, setValues] = useState(props.values || {});

  useEffect(() => {
    const form = host.closest('form');
    if (!form) return;
    form.querySelectorAll('input[data-collection-copy-hidden]').forEach((input) => input.remove());
    (props.fields || []).forEach((field) => {
      const value = values[field.name];
      if (field.type === 'checkbox') {
        if (!value) return;
      } else if (value === '' || value === null || value === undefined) {
        return;
      }
      const input = document.createElement('input');
      input.type = 'hidden';
      input.name = field.name;
      input.value = value === true ? 'on' : String(value);
      input.setAttribute('data-collection-copy-hidden', '');
      form.appendChild(input);
    });
  }, [host, props.fields, values]);

  return <CollectionCopyEditor
    fields={props.fields || []}
    values={values}
    errors={props.errors || {}}
    palette={palette}
    canMutate
    variant="web"
    title={host.dataset.heading}
    onChange={(name, value) => setValues((current) => ({ ...current, [name]: value }))} />;
}

export function mountCollectionCopyFields(host, props) {
  return mountRoot(host, <CopyFieldsAdapter host={host} props={props} />);
}

const COVER_LABELS = { title: 'Volume cover', remove: 'Use default cover' };

const customEntries = values => Object.entries(values || {}).map(([id, value]) => [`custom_field_${id}`, value]);

function DialogAdapter({ host, props }) {
  const request = useMemo(() => createWebRequest({ csrfToken: props.csrfToken }), [props.csrfToken]);
  const focused = props.copies.find(copy => copy.id === props.focusId);
  const [editingId, setEditingId] = useState(focused?.id ?? null);
  const [values, setValues] = useState(focused?.values ?? props.add.values);
  const [custom, setCustom] = useState(focused ? focused.customValues || {} : props.add.manager?.values || {});
  const [context, setContext] = useState(null);
  const [wanted, setWanted] = useState([]);
  const [coverPath, setCoverPath] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const loadWanted = useCallback(() => (props.wantedUrl
    ? request(props.wantedUrl).then(payload => setWanted(payload.wanted || []))
    : Promise.resolve()), [request, props.wantedUrl]);
  useEffect(() => {
    if (!props.contextUrl) return;
    request(props.contextUrl).then(payload => setContext({
      stats: payload.stats, copies: payload.context_copies || [],
      resolutionCounts: payload.resolution_counts, audit: payload.audit_entries || [],
    })).catch(() => setContext({ error: true }));
    loadWanted().catch(() => setWanted([]));
  }, [request, props.contextUrl, loadWanted]);

  const copies = useMemo(() => props.copies.map(copy => {
    if (copy.seasonNumber == null) return copy;
    const row = (context?.audit || []).find(entry => entry.season_number === copy.seasonNumber);
    return { ...copy, episodes: collectionSeasonEpisodes(row?.episodes || []) };
  }), [props.copies, context]);
  const editing = copies.find(copy => copy.id === editingId);

  const open = copy => {
    setEditingId(copy.id);
    setValues(copy.values);
    setCustom(copy.customValues || {});
  };
  const back = () => {
    setEditingId(null);
    setValues(props.add.values);
    setCustom(props.add.manager?.values || {});
  };
  const run = async work => {
    setBusy(true);
    setError('');
    try {
      await work();
    } catch (cause) {
      setError(cause?.detail || 'That did not work. Try again.');
    } finally {
      setBusy(false);
    }
  };
  // The Django add and edit views take the same fields their forms sent. The redirect is not
  // followed, so its message is still waiting for the page load, and a failure keeps the draft.
  const save = () => run(async () => {
    const body = new window.FormData();
    [
      ['item', editing ? editing.itemId : props.add.itemId],
      ...(editing ? [] : [['item_id', props.add.itemId]]),
      ...(editing ? editing.fields : props.add.fields).map(field => [field.name, values[field.name]]),
      ...customEntries(custom),
    ].forEach(([name, value]) => {
      if (value === '' || value === null || value === undefined || value === false) return;
      body.append(name, value === true ? 'on' : String(value));
    });
    const url = editing ? editing.updateUrl : props.add.url;
    const response = await window.fetch(props.returnUrl ? `${url}?next=${encodeURIComponent(props.returnUrl)}` : url, {
      method: 'POST', credentials: 'same-origin', redirect: 'manual',
      headers: { 'X-CSRFToken': props.csrfToken }, body,
    });
    if (response.type !== 'opaqueredirect' && !response.ok) throw new Error('Save failed');
    if (props.returnUrl) window.location.assign(props.returnUrl);
    else window.location.reload();
  });
  // The owned list comes from the server page, so a change to it reloads.
  const remove = copy => (copy.removeUrl
    ? run(async () => {
      const response = await window.fetch(copy.removeUrl, {
        method: 'POST', credentials: 'same-origin',
        headers: { 'X-CSRFToken': props.csrfToken, 'HX-Request': 'true' },
      });
      if (!response.ok) throw new Error('Remove failed');
      window.location.reload();
    })
    : run(async () => {
      await request(`/api/v1/collection/wanted/${copy.id}/`, { method: 'DELETE' });
      await loadWanted();
    }));

  const groups = editing ? editing.customGroups || [] : [];
  return <>
    <CollectionCopyDialog
      visible
      embedded
      showHeader={host.dataset.showHeader === 'true'}
      item={{ id: props.add.itemId, title: props.title }}
      context={context}
      loading={false}
      copies={copies}
      wanted={wanted}
      fields={editing ? editing.fields : props.add.fields}
      values={values}
      errors={error ? { form: error } : {}}
      palette={palette}
      canMutate
      busy={busy}
      editingId={editingId}
      onPageChange={page => host.dispatchEvent(new CustomEvent('collection-page', { bubbles: true, detail: { page } }))}
      onClose={() => host.dispatchEvent(new CustomEvent('collection-close', { bubbles: true }))}
      onBack={back}
      onEdit={open}
      onRemove={remove}
      onRemoveWanted={remove}
      onAcquireWanted={copy => run(async () => {
        await request(`/api/v1/collection/wanted/${copy.id}/acquire/`, { method: 'POST' });
        window.location.reload();
      })}
      onCover={copy => setCoverPath(copy.coverPath)}
      onCoverWanted={copy => setCoverPath(`/api/v1/collection/wanted/${copy.id}/cover/`)}
      onChange={(name, value) => setValues(current => ({ ...current, [name]: value }))}
      onSave={save}>
      {editing && groups.length ? <CollectionFieldValueInputs groups={groups} values={custom} palette={palette} canEdit
        onChange={(key, value) => setCustom(current => ({ ...current, [key]: value }))} /> : null}
      {!editing && props.add.manager ? <ManagerAdapter props={{ ...props.add.manager, values: custom }} onValues={setCustom} /> : null}
    </CollectionCopyDialog>
    {coverPath ? <WebCoverDialog url={coverPath} csrfToken={props.csrfToken} labels={COVER_LABELS} palette={palette}
      onSaved={() => window.location.reload()} onClose={() => setCoverPath(null)} /> : null}
  </>;
}

export function mountCollectionDialog(host, props) {
  return mountRoot(host, <DialogAdapter host={host} props={props} />);
}

function WebSeasonDisclosure({ episodes, toggleHost }) {
  const [expanded, setExpanded] = useState(false);
  if (!episodes.length || !toggleHost) return null;
  return <>
    {createPortal(<CollectionEpisodeToggle expanded={expanded} onPress={() => setExpanded(value => !value)} palette={palette} />, toggleHost)}
    {expanded ? <CollectionEpisodeList episodes={episodes} palette={palette} variant="web" /> : null}
  </>;
}

// Retain the original HTMX/Alpine form nodes and their handlers inside the
// shared card; the server remains responsible for edit and delete operations.
function EntryGroupAdapter({ nodes, props }) {
  const slot = useRef(null);
  const [showAll, setShowAll] = useState(false);
  const entries = nodes.filter(node => node.nodeType === Node.ELEMENT_NODE);
  const limit = 5;
  useLayoutEffect(() => { slot.current.append(...nodes); }, [nodes]);
  useLayoutEffect(() => {
    entries.forEach((entry, index) => {
      entry.style.display = !showAll && index >= limit ? 'none' : '';
      entry.style.borderBottomWidth = !showAll && index === limit - 1 ? '0' : '';
    });
    return () => entries.forEach(entry => { entry.style.display = ''; entry.style.borderBottomWidth = ''; });
  }, [nodes, showAll]);
  useEffect(() => {
    const placeholders = [...slot.current.querySelectorAll('[data-collection-season-disclosure]')];
    if (!placeholders.length || !props.url) return undefined;
    const controller = new AbortController();
    const dispose = [];
    fetch(props.url, { credentials: 'same-origin', signal: controller.signal })
      .then(response => { if (!response.ok) throw new Error('Collection unavailable'); return response.json(); })
      .then(payload => placeholders.forEach(host => {
        const season = Number(host.dataset.collectionSeasonDisclosure);
        const row = (payload.audit_entries || []).find(entry => entry.season_number === season);
        const episodes = collectionSeasonEpisodes(row?.episodes || []);
        const toggleHost = host.parentElement?.querySelector('[data-collection-season-toggle]');
        dispose.push(mountRoot(host, <WebSeasonDisclosure episodes={episodes} toggleHost={toggleHost} />));
      }))
      .catch(error => { if (error.name !== 'AbortError') console.error('Collection episode details could not load', error); });
    return () => { controller.abort(); dispose.forEach(unmount => unmount()); };
  }, [props.url]);
  return <GroupSurface palette={palette} variant="web" contentRef={slot}
    footer={entries.length > limit ? <CollectionShowMore expanded={showAll} onPress={() => setShowAll(value => !value)}
      remaining={entries.length - limit} palette={palette} variant="web" /> : null} />;
}

export function mountCollectionEntryGroup(host, props) {
  const nodes = [...host.childNodes];
  const fallbackClass = host.className;
  const heading = host.parentElement?.parentElement?.querySelector('[data-collection-section-heading]');
  const headingTitle = heading?.textContent.trim();
  const unmountHeading = heading && headingTitle
    ? mountRoot(heading, <GroupHeading title={headingTitle} palette={palette} variant="web" />) : null;
  const fragment = document.createDocumentFragment();
  fragment.append(...nodes);
  const dispose = mountRoot(host, <EntryGroupAdapter nodes={nodes} props={props} />);
  host.className = '';
  return () => { dispose(); unmountHeading?.(); host.className = fallbackClass; host.append(...nodes); };
}
