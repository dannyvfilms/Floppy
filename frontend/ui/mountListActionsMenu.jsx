import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { View } from 'react-native';
import { mountRoot } from '../settings/root';
// The extension keeps the browser build from resolving this to its form adapter, ArtworkPicker.web.jsx.
import { CoverEditor } from './ArtworkPicker.jsx';
import { FilePicker } from './controls/FilePicker';
import { DropdownItem } from './DropdownMenu';
import { ListForm } from './ListFormView';
import { createWebRequest } from './webRequest.web';
import { webTokens } from './webTokens.web';

// The web list page's "More list actions" rows. The server draws the dropdown and its links; these rows
// replace the links once the bundle loads, so without it the list can still be edited and exported.
const palette = {
  textSecondary: 'var(--color-text-secondary)', textMuted: 'var(--color-text-muted)',
  surfaceMuted: 'var(--color-surface-hover)', accent: 'var(--color-accent)', danger: 'var(--color-danger)',
};

// The pin is owned by savedViews.js, which wraps this menu in its `sidebarListPin` Alpine component.
const pinOf = host => window.Alpine?.$data(host.closest('[data-list-pin]') || host);

// The answer is a redirect whose message shows on the next page load, so load this page again.
async function post(url, csrfToken) {
  await fetch(url, { method: 'POST', credentials: 'same-origin', redirect: 'manual', headers: { 'X-CSRFToken': csrfToken } });
  window.location.reload();
}

function Menu({ host, props }) {
  const [pinned, setPinned] = useState(() => Boolean(pinOf(host)?.pinned));
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const update = () => { const pin = pinOf(host); pin?.refresh?.(); setPinned(Boolean(pin?.pinned)); };
    update();
    window.addEventListener('sidebar-pins-changed', update);
    return () => window.removeEventListener('sidebar-pins-changed', update);
  }, [host]);
  const close = () => host.dispatchEvent(new CustomEvent('list-menu-close', { bubbles: true }));
  const actions = {
    cover: () => { close(); window.dispatchEvent(new CustomEvent('open-list-cover-modal')); },
    edit: () => { close(); window.dispatchEvent(new CustomEvent('open-list-edit-modal')); },
    pin: () => { pinOf(host)?.toggle?.(); close(); },
    sync: entry => { setBusy(true); post(entry.url, props.csrfToken).catch(() => setBusy(false)); },
  };
  return <>{props.entries.map(entry => <DropdownItem key={entry.key} palette={palette} linkProps={entry.href ? { href: entry.href } : undefined}
    label={entry.key === 'pin' && pinned ? props.unpinLabel : entry.label} disabled={entry.key === 'sync' && busy}
    onPress={entry.href ? close : () => actions[entry.key](entry)} />)}</>;
}

export function mountListActionsMenu(host, props) {
  return mountRoot(host, <Menu host={host} props={props} />);
}

// The web's list windows: settings (new or existing) and cover, drawn by the components the apps use.
// Settings post to the page's own save routes, which record the list's activity and convert smart lists.
function formBody(values, props) {
  const body = new URLSearchParams({
    format: 'json', name: values.name.trim(), description: values.description, visibility: values.visibility,
    public_slug: values.publicSlug,
  });
  if (props.list.id) body.set('list_id', props.list.id);
  if (values.includeNotes) body.set('include_notes', 'on');
  if (values.allowRecommendations) body.set('allow_recommendations', 'on');
  if (values.isSmart) body.set('is_smart', 'on');
  values.tags.forEach(tag => body.append('tags', tag));
  values.members.forEach(member => {
    if (member.role !== 'owner') body.append(member.role === 'viewer' ? 'viewers' : 'collaborators', member.name);
  });
  return body;
}

function Settings({ props, smart, onClose }) {
  const [pending, setPending] = useState(null);
  const [errors, setErrors] = useState({});
  async function submit(values) {
    if (!values.name.trim()) { setErrors({ name: props.labels.nameRequired }); return; }
    setPending('save'); setErrors({});
    try {
      const response = await fetch(props.saveUrl, { method: 'POST', credentials: 'same-origin',
        headers: { 'X-CSRFToken': props.csrfToken }, body: formBody(values, props) });
      const saved = await response.json().catch(() => ({}));
      if (!response.ok || !saved.success) {
        setErrors({ [saved.field === 'public_slug' ? 'publicSlug' : saved.field === 'name' ? 'name' : 'form']: saved.error || props.labels.saveError });
        setPending(null);
        return;
      }
      if (smart && values.isSmart) window.location.assign(`${saved.url}?edit_smart_rules=1`);
      // Its address may just have changed, so an open list page goes to the new one.
      else if (props.detailUrl && window.location.pathname === props.detailUrl && saved.url !== props.detailUrl) window.location.assign(saved.url);
      else window.location.reload();
    } catch {
      setErrors({ form: props.labels.saveError });
      setPending(null);
    }
  }
  async function remove() {
    setPending('delete');
    try {
      await createWebRequest({ csrfToken: props.csrfToken })(`/api/v1/lists/${props.list.id}/`, { method: 'DELETE' });
      window.location.assign(props.listsUrl);
    } catch (cause) {
      setErrors({ form: cause.detail || props.labels.deleteError });
      setPending(null);
    }
  }
  return <ListForm mode={props.list.id ? 'edit' : 'create'} list={{ ...props.list, ...(smart ? { isSmart: true } : null) }}
    labels={props.labels} palette={webTokens} tagSuggestions={props.tagSuggestions} errors={errors} pendingAction={pending}
    collaboratorSuggestions={props.collaboratorSuggestions} canDelete={props.canDelete}
    onSubmit={submit} onDelete={remove} onClose={onClose} />;
}

function readImage(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ uri: reader.result, base64: reader.result });
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

function Cover({ props, onClose }) {
  const request = useMemo(() => createWebRequest({ csrfToken: props.csrfToken }), [props.csrfToken]);
  const url = `/api/v1/lists/${props.list.id}/cover/`;
  const [custom, setCustom] = useState(false);
  const [dropped, setDropped] = useState(null);
  const [dragActive, setDragActive] = useState(false);
  const load = useCallback(async () => {
    const answer = await request(url);
    setCustom(Boolean(answer.custom));
    return {
      current: answer.current || '',
      candidates: (answer.candidates || []).map((row, index) => ({ ...row, id: row.id ?? `${index}-${row.image}`, uri: row.image })),
    };
  }, [request, url]);
  useEffect(() => {
    const over = event => { event.preventDefault(); setDragActive(true); };
    const leave = event => { if (!event.relatedTarget) setDragActive(false); };
    const drop = event => {
      event.preventDefault();
      setDragActive(false);
      const file = event.dataTransfer?.files?.[0];
      if (file) readImage(file).then(setDropped, () => {});
    };
    document.addEventListener('dragover', over);
    document.addEventListener('dragleave', leave);
    document.addEventListener('drop', drop);
    return () => {
      document.removeEventListener('dragover', over);
      document.removeEventListener('dragleave', leave);
      document.removeEventListener('drop', drop);
    };
  }, []);
  // The editor asks for a picture as a promise; the shared file picker answers it. Cancelling answers nothing.
  const files = useRef(null);
  const waiting = useRef(null);
  const chooseImage = () => new Promise((resolve, reject) => {
    waiting.current = { resolve, reject };
    files.current.querySelector('input[type="file"]').click();
  });
  const picked = event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (file) readImage(file).then(waiting.current?.resolve, waiting.current?.reject);
  };
  return <><View ref={files} style={{ display: 'none' }}>
    <FilePicker label={props.coverLabels.choose} accept="image/jpeg,image/png,image/webp" onChange={picked} />
  </View><CoverEditor open palette={webTokens} labels={props.coverLabels} supportsDrag dragActive={dragActive} dropped={dropped}
    load={load} chooseImage={chooseImage}
    save={cover => request(url, { method: 'POST', body: cover.base64 ? { cover_base64: cover.base64 } : { cover_url: cover.url } })}
    remove={custom ? () => request(url, { method: 'DELETE' }) : undefined}
    onSaved={() => { onClose(); window.showTrackToast?.({ message: props.coverLabels.updated, type: 'success' }); }}
    onClose={onClose} /></>;
}

function ListEditor({ host, props }) {
  const [view, setView] = useState(props.open ? 'settings' : '');
  useEffect(() => {
    const open = next => () => setView(next);
    const events = {
      'open-list-edit-modal': open('settings'),
      'open-smart-list-create': open('smart'),
      ...(props.list.id ? { 'open-list-cover-modal': open('cover') } : null),
    };
    Object.entries(events).forEach(([name, handler]) => window.addEventListener(name, handler));
    return () => Object.entries(events).forEach(([name, handler]) => window.removeEventListener(name, handler));
  }, [props.list.id]);
  function close() {
    setView('');
    // A card's Settings button opened this through the page's popup host, which waits for this value.
    if (props.open) { const popup = window.Alpine?.$data(host); if (popup) popup.showModal = false; }
  }
  if (view === 'cover') return <Cover props={props} onClose={close} />;
  return view ? <Settings props={props} smart={view === 'smart'} onClose={close} /> : null;
}

export function mountListEditor(host, props) {
  return mountRoot(host, <ListEditor host={host} props={props} />);
}
