import { uiCount, uiLabels, uiMessage, uiText } from './uiText';
import React, { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { mountRoot } from '../settings/root';
import { Button } from './Button';
import { Dialog } from './controls/Dialog';
import { EditorActions } from './MediaCardFormControls';
import { SelectField } from './SelectField';
import { TextField } from './TextField';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { BulkActionDialog, BulkFieldRow, BulkGameDialog, BulkJobCard, BulkJobMessage, BulkJobProblems, BulkJobProgress, BulkJobSummary, BulkNote } from './BulkActions';
import { BulkJobDock } from './BulkJobDock';
import { TagBulkDialog } from './TagManagement';
import { rootStyle } from './rootStyle.web';
import { usePoller } from './usePoller';

// Mounted once in the base layout. The toolbar (mountBulkToolbar.jsx) opens a
// short dialog with `bulk-actions-open`. Anything slow then runs as a "job" in a
// docked card, so the page stays usable. Add Plays jobs are remembered in
// localStorage and pick up again after a reload or a visit to another page.
const SCOPES = [
  { value: 'aired', label: uiText('All aired episodes') },
  { value: 'watched', label: uiText('Episodes my status says I watched') },
  { value: 'seasons', label: uiText('A range of seasons') },
];
const EXISTING = [
  { value: 'skip', label: uiText('Skip episodes that already have a play') },
  { value: 'add', label: uiText('Add another play anyway') },
];
const DATES = [
  { value: 'air_date', label: uiText('Episode air dates (estimate)') },
  { value: 'one_date', label: uiText('One date for every play') },
  { value: 'range', label: uiText('Spread across a date range') },
];
const SCOPE_HELP = uiLabels({
  aired: 'Every episode that has aired. Specials are left out.',
  watched: 'Completed shows get every aired episode. Other shows get only their completed seasons.',
  seasons: 'Aired episodes in these seasons. Season 0 is specials.',
});
const DATE_HELP = uiLabels({
  air_date: 'Each play is dated when the episode first aired. This is an estimate of when you watched, not a real watch time.',
  one_date: 'Every play lands on one day. Many plays on one day can distort activity, streaks and Statistics.',
  range: 'Plays are spread evenly in order across the dates. Still an estimate.',
});
const STORE = 'floppy-bulk-jobs';

function readPalette() {
  const css = rootStyle();
  const token = (name, fallback) => (css.getPropertyValue(name) || '').trim() || fallback;
  const accent = token('--color-accent', '#6366f1');
  return {
    background: token('--color-page-bg', '#18181b'),
    surface: token('--color-surface', '#27272a'),
    surfaceStrong: token('--color-surface-strong', '#3f3f46'),
    surfaceMuted: token('--color-surface-muted', '#52525b'),
    surfaceBorder: token('--color-surface-border', '#3f3f46'),
    surfaceHover: token('--color-surface-hover', '#52525b'),
    border: token('--color-surface-border', '#3f3f46'),
    link: token('--color-link', '#818cf8'),
    text: token('--color-text', '#fafafa'),
    textSecondary: token('--color-text-secondary', '#d4d4d8'),
    textMuted: token('--color-text-muted', '#a1a1aa'),
    accent,
    accentStrong: accent,
    success: token('--color-success-text', '#10b981'),
    warning: token('--color-warning-text', '#f59e0b'),
    danger: token('--color-error-text', '#ef4444'),
    overlay: 'rgba(0, 0, 0, 0.6)',
    radius: 10,
    focusStyle: {},
  };
}

const playCount = count => uiCount('%(count)s play', '%(count)s plays', count);
const itemCount = count => uiCount('%(count)s item', '%(count)s items', count);
const episodeCount = count => uiCount('%(count)s episode', '%(count)s episodes', count);
const notify = (message, type = 'success') => {
  if (message && typeof window.showTrackToast === 'function') window.showTrackToast({ message, type });
};
const finished = () => window.dispatchEvent(new CustomEvent('bulk-job-finished'));

// ---- job store -------------------------------------------------------------
let jobs = [];
const listeners = new Set();
const remembered = job => job.kind === 'plays' && ['previewing', 'review', 'running'].includes(job.phase);
function setJobs(next) {
  jobs = next;
  try { localStorage.setItem(STORE, JSON.stringify(jobs.filter(remembered))); } catch { /* storage is optional */ }
  listeners.forEach(listener => listener());
}
const patchJob = (id, patch) => setJobs(jobs.map(job => job.id === id ? { ...job, ...patch } : job));
const dropJob = id => setJobs(jobs.filter(job => job.id !== id));
const useJobs = () => useSyncExternalStore(
  listener => { listeners.add(listener); return () => listeners.delete(listener); }, () => jobs);

async function post(url, csrf, body) {
  const response = await fetch(url, { method: 'POST', headers: { 'X-CSRFToken': csrf }, body });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || data.success === false) throw new Error(data.error || uiText('Something went wrong.'));
  return data;
}

function playsBody(job, dryRun) {
  const data = new URLSearchParams({ ...job.form, dry_run: dryRun ? '1' : '0' });
  // One field keeps select-all sizes above Django's field-count limit postable.
  data.set('item_ids', job.itemIds.join(','));
  return data;
}

async function startPlays(config, job, dryRun) {
  try {
    const data = await post(config.playsUrl, config.csrfToken, playsBody(job, dryRun));
    patchJob(job.id, { operation: data.operation_id, phase: dryRun ? 'previewing' : 'running', error: '', progress: null });
  } catch (error) {
    patchJob(job.id, { phase: 'error', error: error.message });
  }
}

async function runStatus(config, job) {
  try {
    const body = new URLSearchParams({ status: job.status });
    body.set('item_ids', job.itemIds.join(','));
    const data = await post(config.statusUrl, config.csrfToken, body);
    patchJob(job.id, { phase: 'done', message: data.message || uiText('Status updated.') });
    notify(data.message || uiText('Status updated.'));
    finished();
  } catch (error) {
    patchJob(job.id, { phase: 'error', error: error.message });
  }
}

function resultNotes(totals) {
  return [
    totals.existing && uiMessage("%(value_1)s skipped (already have a play)", episodeCount(totals.existing)),
    totals.unaired && uiMessage("%(value_1)s skipped (not aired yet)", episodeCount(totals.unaired)),
    totals.no_date && uiMessage("%(value_1)s skipped (no air date)", episodeCount(totals.no_date)),
  ].filter(Boolean);
}

// ---- docked job card -------------------------------------------------------
function JobCard({ config, job, palette }) {
  const polling = job.kind === 'plays' && ['previewing', 'running'].includes(job.phase) && job.operation;
  usePoller(async ({ isCurrent }) => {
    try {
      const response = await fetch(config.playsStatusUrl.replace('OPERATION', job.operation));
      const data = await response.json();
      if (!isCurrent()) return false;
      if (!response.ok) throw new Error(data.error || uiText('Progress is unavailable.'));
      if (data.state === 'running') { patchJob(job.id, { progress: data }); return true; }
      if (data.state === 'error') { patchJob(job.id, { phase: 'error', error: uiText('The job stopped unexpectedly.') }); return false; }
      if (job.phase === 'previewing') { patchJob(job.id, { phase: 'review', result: data, progress: null }); return false; }
      patchJob(job.id, { phase: 'done', result: data, progress: null });
      notify(uiMessage('%(value_1)s added.', playCount(data.totals.plays)));
      finished();
    } catch (error) {
      if (isCurrent()) patchJob(job.id, { phase: 'error', error: error.message });
    }
    return false;
  }, { enabled: !!polling, restartKey: `${job.operation}|${job.phase}`, intervalMs: 1500, firstDelayMs: 400 });

  const title = job.kind === 'status' ? uiText('Update Status') : uiText('Add Plays to History');
  const result = job.result;
  const progress = job.progress || { done: 0, total: job.itemIds.length };
  const review = job.phase === 'review' && result;
  const discard = () => dropJob(job.id);
  const footer = review && (result.totals.plays > 0
    ? <EditorActions label={uiMessage("Add %(value_1)s", playCount(result.totals.plays))} cancelLabel={uiText("Discard")}
        onSubmit={() => { patchJob(job.id, { phase: 'starting' }); startPlays(config, job, false); }}
        onCancel={discard} palette={palette} />
    : <Button label={uiText("Discard")} tone="surface" onPress={discard} />);
  return <BulkJobCard title={title} palette={palette} onHide={discard} footer={footer}>
    {job.phase === 'working' && <BulkJobProgress label={uiMessage("Setting status to %(value_2)s for %(value_1)s", itemCount(job.itemIds.length), job.statusLabel)} palette={palette} />}
    {job.phase === 'starting' && <BulkJobProgress label={uiText("Starting")} palette={palette} />}
    {job.phase === 'previewing' && <BulkJobProgress done={progress.done} total={progress.total} label={uiText("Checking")} palette={palette} />}
    {job.phase === 'running' && <BulkJobProgress done={progress.done} total={progress.total} label={uiText("Adding plays")} palette={palette} />}
    {review && <>
      <BulkJobSummary totals={result.totals} samples={result.samples} notes={resultNotes(result.totals)} palette={palette} />
      <BulkJobProblems count={result.problem_count} problems={result.problems} palette={palette} />
      {result.totals.plays === 0 && <BulkJobMessage palette={palette}>{uiText("Nothing to add with these choices.")}</BulkJobMessage>}
    </>}
    {job.phase === 'done' && job.kind === 'status' && <BulkJobMessage palette={palette}>{job.message}</BulkJobMessage>}
    {job.phase === 'done' && job.kind === 'plays' && result && <>
      <BulkJobMessage palette={palette}>
        {uiMessage("Plays added: %(value_1)s. Shows: %(value_2)s.", result.totals.plays, result.totals.shows)}
      </BulkJobMessage>
      <BulkJobProblems count={result.problem_count} problems={result.problems} palette={palette} />
    </>}
    {job.phase === 'error' && <BulkJobMessage tone="danger" palette={palette}>{job.error}</BulkJobMessage>}
  </BulkJobCard>;
}

// ---- dialogs that start a job ---------------------------------------------
function StatusDialog({ request, close, start, palette }) {
  const count = request.itemIds.length;
  const description = request.status === 'no_status'
    ? uiMessage("Clear the status for %(value_1)s? They become Not set, leave the normal library view, and can be found again with the No Status filter. Nothing is removed from History or Statistics.", itemCount(count))
    : [uiMessage("Set %(value_1)s to %(value_2)s?", itemCount(count), request.statusLabel), request.status === 'Completed'
      ? uiText('Completed also adds a play for every episode not yet played, dated today. To choose the dates, use Add Plays to History first.')
      : uiText('This changes status only. Nothing is added to History, Statistics or streaks. To record viewing activity, use Add Plays to History.')].join(' ');
  return <BulkActionDialog open title={uiText("Update Status")} description={description}
    confirmLabel={uiText("Update status")} cancelLabel={uiText("Cancel")} palette={palette}
    onConfirm={start} onClose={close} />;
}

function PlaysDialog({ request, close, start, palette }) {
  const [form, setForm] = useState({ scope: 'aired', season_from: '1', season_to: '1', existing: 'skip',
    date_mode: 'air_date', date: '', start_date: '', end_date: '' });
  const today = new Date().toISOString().slice(0, 10);
  const set = event => setForm(prev => ({ ...prev, [event.target.name]: event.target.value }));
  return <Dialog open title={uiText("Add Plays to History")} closeLabel={uiText("Close")} onClose={close} palette={palette}>
    <BulkNote>{uiMessage("Adds viewing records for %(value_1)s. They show in History and count in activity, Statistics and streaks.",
      uiCount('%(count)s selected item', '%(count)s selected items', request.itemIds.length))}</BulkNote>
    <SelectField id="bulk-plays-scope" name="scope" label={uiText("Which episodes")} value={form.scope} options={SCOPES} onChange={set} palette={palette} />
    <BulkNote>{SCOPE_HELP[form.scope]}</BulkNote>
    {form.scope === 'seasons' && <BulkFieldRow>
      <TextField id="bulk-plays-from" name="season_from" type="number" min="0" label={uiText("First season")} value={form.season_from} onChange={set} palette={palette} />
      <TextField id="bulk-plays-to" name="season_to" type="number" min="0" label={uiText("Last season")} value={form.season_to} onChange={set} palette={palette} /></BulkFieldRow>}
    <SelectField id="bulk-plays-existing" name="existing" label={uiText("Episodes already played")} value={form.existing} options={EXISTING} onChange={set} palette={palette} />
    <SelectField id="bulk-plays-dates" name="date_mode" label={uiText("Play dates")} value={form.date_mode} options={DATES} onChange={set} palette={palette} />
    <BulkNote>{DATE_HELP[form.date_mode]}</BulkNote>
    {form.date_mode === 'one_date' && <TextField id="bulk-plays-date" name="date" type="date" max={today} label={uiText("Date")} value={form.date} onChange={set} palette={palette} />}
    {form.date_mode === 'range' && <BulkFieldRow>
      <TextField id="bulk-plays-start" name="start_date" type="date" max={today} label={uiText("From")} value={form.start_date} onChange={set} palette={palette} />
      <TextField id="bulk-plays-end" name="end_date" type="date" max={today} label={uiText("To")} value={form.end_date} onChange={set} palette={palette} /></BulkFieldRow>}
    <BulkNote>{uiText("Review checks every show in the background and shows the counts. Nothing is added until you confirm, and you can keep browsing meanwhile.")}</BulkNote>
    <EditorActions label={uiText("Review")} cancelLabel={uiText("Cancel")}
      onSubmit={() => start(form)} onCancel={close} palette={palette} />
  </Dialog>;
}

function TagDialog({ request, close, palette }) {
  const [selectedTag, setSelectedTag] = useState('');
  const [action, setAction] = useState('add');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function apply() {
    if (!selectedTag || busy) return;
    setBusy(true);
    setError('');
    try {
      const data = new URLSearchParams({ tag_name: selectedTag, action });
      data.set('item_ids', request.itemIds.join(','));
      await post(request.tagUrl, request.csrfToken, data);
      notify(action === 'add'
        ? uiMessage('Added tag "%(value_1)s" to %(value_2)s.', selectedTag, itemCount(request.itemIds.length))
        : uiMessage('Removed tag "%(value_1)s" from %(value_2)s.', selectedTag, itemCount(request.itemIds.length)));
      finished();
      close();
    } catch (failure) {
      setError(failure.message || uiText('The bulk tag action failed.'));
    } finally {
      setBusy(false);
    }
  }

  return <TagBulkDialog
    open
    itemCount={request.itemIds.length}
    tags={request.tags || []}
    selectedTag={selectedTag}
    action={action}
    busy={busy}
    error={error}
    palette={palette}
    onSelectTag={setSelectedTag}
    onActionChange={setAction}
    onApply={apply}
    onClose={close} />;
}

// Removing from a list keeps the library entry; deleting from the library does
// not. Both confirm first and keep the selection if the request fails.
const CONFIRMATIONS = uiLabels({
  delete: {
    url: request => request.deleteUrl,
    title: 'Delete selected items',
    message: count => uiMessage('Delete %(value_1)s from your library? Their tracking, ratings, notes and play history will be permanently removed. This cannot be undone.', itemCount(count)),
    confirmLabel: 'Delete selected',
    done: 'Items deleted.',
    failed: 'The selected items could not be deleted.',
  },
  remove: {
    url: request => request.removeUrl,
    title: 'Remove from list',
    message: count => uiMessage('Remove %(value_1)s from this list? Your library and history stay as they are.', itemCount(count)),
    confirmLabel: 'Remove',
    done: 'Items removed.',
    failed: 'The selected items could not be removed.',
  },
});

function ConfirmBulkDialog({ request, close, palette }) {
  const copy = CONFIRMATIONS[request.kind];
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function apply() {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const body = new URLSearchParams();
      // One field keeps select-all sizes above Django's field-count limit postable.
      body.set('item_ids', request.itemIds.join(','));
      if (request.listId) body.set('custom_list_id', request.listId);
      const data = await post(copy.url(request), request.csrfToken, body);
      notify(data.message || copy.done);
      close();
      // The page listens for this to leave select mode and refresh in place,
      // keeping the active filters.
      window.dispatchEvent(new CustomEvent('bulk-actions-done'));
    } catch (failure) {
      setError(failure.message || copy.failed);
    } finally {
      setBusy(false);
    }
  }

  return <ConfirmDialog
    visible
    title={copy.title}
    message={copy.message(request.itemIds.length)}
    confirmLabel={copy.confirmLabel}
    cancelLabel={uiText("Cancel")}
    busy={busy}
    error={error || undefined}
    palette={palette}
    onCancel={close}
    onConfirm={apply} />;
}

function Adapter({ config }) {
  const [request, setRequest] = useState(null);
  const [palette] = useState(readPalette);
  const all = useJobs();
  const seq = useRef(0);
  const searchForGame = useCallback(async query => {
    const response = await fetch(`${request.url}?q=${encodeURIComponent(query)}`);
    if (!response.ok) throw new Error(uiText('Could not search for games.'));
    return response.json();
  }, [request]);
  async function assignGame(gameId) {
    const response = await fetch(request.url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': request.csrfToken },
      body: JSON.stringify({ item_ids: request.itemIds.map(Number), game_id: gameId }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || data.item_ids?.[0] || uiText('Could not assign the game.'));
    notify(uiMessage("Videos assigned to this game: %(value_1)s.", data.updated));
    setRequest(null);
    window.dispatchEvent(new CustomEvent('bulk-actions-done'));
    finished();
  }
  useEffect(() => {
    const open = event => setRequest(event.detail);
    window.addEventListener('bulk-actions-open', open);
    return () => window.removeEventListener('bulk-actions-open', open);
  }, []);
  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(STORE) || '[]');
      if (Array.isArray(saved) && saved.length && !jobs.length) setJobs(saved);
    } catch { /* ignore unreadable storage */ }
  }, []);

  const newJob = fields => {
    seq.current += 1;
    const job = { id: `${Date.now()}-${seq.current}`, itemIds: request.itemIds, ...fields };
    setJobs([...jobs, job]);
    setRequest(null);
    window.dispatchEvent(new CustomEvent('bulk-actions-done'));
    return job;
  };
  return <>
    {request?.kind === 'status' && <StatusDialog request={request} palette={palette} close={() => setRequest(null)}
      start={() => runStatus(config, newJob({ kind: 'status', phase: 'working', status: request.status, statusLabel: request.statusLabel }))} />}
    {request?.kind === 'tag' && <TagDialog request={request} palette={palette}
      close={() => setRequest(null)} />}
    {request?.kind === 'plays' && <PlaysDialog request={request} close={() => setRequest(null)} palette={palette}
      start={form => startPlays(config, newJob({ kind: 'plays', phase: 'starting', form }), true)} />}
    {CONFIRMATIONS[request?.kind] && <ConfirmBulkDialog request={request} palette={palette}
      close={() => setRequest(null)} />}
    {request?.kind === 'game' && <BulkGameDialog count={request.itemIds.length} palette={palette}
      onSearch={searchForGame} onAssign={assignGame} onClose={() => setRequest(null)} />}
    {all.length > 0 && <BulkJobDock label={uiText("Bulk jobs")}>{all.map(job => <JobCard key={job.id} config={config} job={job} palette={palette} />)}</BulkJobDock>}
  </>;
}

export function mountBulkActions(host, props) {
  return mountRoot(host, <Adapter config={props} />);
}
