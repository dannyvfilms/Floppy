import { uiLabels, uiText } from './uiText';
import React, { useEffect, useRef, useState } from 'react';
import { SearchResultCard } from './SearchResultCard';
import { Button } from './Button';
import { DropdownItem, DropdownMenu } from './DropdownMenu';
import { HistoryRow } from './HistoryRow';
import { Icon } from './Icon';
import { openModal } from './ModalHost';
import { actionIcons } from './actionIcons';
import { ROW_LOOKAHEAD_SCREENS } from './homeRowLoading.js';
import {
  HistoryFeed as SharedHistoryFeed,
  HistoryActivityDialog,
  HistoryEditDialog,
  HistoryDeleteDialog,
} from './HistoryFeed.jsx';

// Keep Django's responsive grid while the shared feed owns its controls and list rows.
const SQUARE_TYPES = new Set(['music', 'podcast']);
const NON_POSTER_TYPES = new Set(['music', 'podcast', 'video']);

const FALLBACK_LABELS = uiLabels({
  loadMore: 'Load more',
  releases: 'releases',
  releaseOne: 'release',
  items: 'items',
  item: 'item',
  loadDayError: 'This day could not be loaded.',
  retryDay: 'Retry day',
  altTitle: 'Show alternative title',
  nextEpisode: 'Jump to next episode',
  noStatus: 'No Status',
});

function copyLabels(labels) {
  return { ...FALLBACK_LABELS, ...(labels || {}) };
}

function fallbackCard(entry) {
  const lines = [];
  const parts = [];
  if (entry.verb) parts.push({ text: entry.verb, link: true });
  if (entry.when) parts.push({ text: `${parts.length ? ' ' : ''}${entry.when}`, muted: true });
  if (parts.length) lines.push({ join: 'plain', parts });
  return {
    mediaType: entry.mediaType,
    shape: SQUARE_TYPES.has(entry.mediaType) ? 'square' : 'poster',
    video: entry.mediaType === 'video',
    href: entry.href || '',
    image: entry.image || { src: null, fallback: '', source: 'primary' },
    title: entry.title,
    altTitle: entry.altTitle || null,
    statusChip: entry.status
      ? { kind: 'status-native', status: entry.status, label: entry.status }
      : null,
    cornerChips: entry.runtime ? [{ kind: 'runtime-top', text: entry.runtime }] : [],
    titleLinks: [],
    progressBar: null,
    scoreText: entry.score == null ? null : String(entry.score),
    lines,
    actions: null,
  };
}

function HistoryCard({ entry, labels, onOpenActivity }) {
  const model = entry.card?.title ? entry.card : fallbackCard(entry);
  const actions = model.actions && {
    ...model.actions,
    items: model.actions.items?.map(action => action.modal === 'activity'
      ? { ...action, kind: 'modal' } : action),
  };
  return <SearchResultCard
    model={{ ...model, actions, cardKey: entry.key, subtitleAlways: entry.mediaType === 'music' && Boolean(entry.subtitle) }}
    outline={false}
    labels={labels}
    onAction={entry.mediaType === 'music' ? action => {
      if (action.modal === 'activity') onOpenActivity?.(entry);
      else openModal(action);
    } : undefined} />;
}

function DaySummary({ day, mode, labels }) {
  const copy = copyLabels(labels);
  if (mode === 'release') {
    const count = day.releaseCount ?? day.entryCount ?? 0;
    return <p className="text-sm text-[var(--color-text-muted)]">
      {`${count} ${count === 1 ? copy.releaseOne : copy.releases}`}
    </p>;
  }
  const count = day.entryCount ?? day.entries?.length ?? 0;
  const noun = count === 1 ? copy.item : copy.items;
  return <p className="text-sm text-[var(--color-text-muted)]">
    {`${count} ${noun}${day.runtimeLabel ? ` · ${day.runtimeLabel}` : ''}`}
  </p>;
}

function DayGrid({ entries, extraClass, labels, onOpenActivity }) {
  if (!entries.length) return null;
  return <div className={`media-grid${extraClass}`}>
    {entries.map(entry => <HistoryCard key={entry.key} {...{ entry, labels, onOpenActivity }} />)}
  </div>;
}

function useNear(callback, enabled) {
  const ref = useRef(null);
  useEffect(() => {
    const node = ref.current;
    if (!enabled || !node || typeof IntersectionObserver === 'undefined') return undefined;
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) {
        observer.disconnect();
        callback();
      }
    }, { rootMargin: `${Math.round((window.innerHeight || 0) * ROW_LOOKAHEAD_SCREENS) || 200}px 0px` });
    observer.observe(node);
    return () => observer.disconnect();
  }, [enabled, callback]);
  return ref;
}

function LazyDay({ day, labels, onLoadDay, onRetryDay }) {
  const copy = copyLabels(labels);
  const ref = useNear(() => onLoadDay?.(day), !day.loading && !day.error);
  if (day.error) {
    return <div ref={ref} className="flex flex-col items-center gap-2 py-6">
      <p className="text-xs text-[var(--color-danger)]">{copy.loadDayError}</p>
      <Button label={copy.retryDay} tone="surface" size="sm" onPress={() => onRetryDay?.(day)} />
    </div>;
  }
  return <div ref={ref} className="h-40" aria-hidden="true" />;
}

function DayOverflow({ day, labels, onLoadMore }) {
  const ref = useNear(() => onLoadMore?.(day), !day.loadingMore && !day.error);
  const copy = copyLabels(labels);
  return <div ref={ref} className="flex justify-center pt-2">
    <Button label={day.error ? copy.retryDay : copy.loadMore} tone="surface" size="sm"
      busy={day.loadingMore} onPress={() => onLoadMore?.(day)} />
  </div>;
}

function ListEntry({ entry, palette, labels, onOpenEntry, onEditEntry, onAddToList, onOpenActivity }) {
  const [open, setOpen] = useState(false);
  const actions = [
    entry.canEdit && { label: labels?.editTracking || uiText('Edit tracking'), onPress: onEditEntry },
    entry.listAction && { label: labels?.addToLists || uiText('Add to custom lists'), onPress: onAddToList },
    entry.canViewActivity && { label: labels?.viewYourActivity || uiText('View your activity history'), onPress: onOpenActivity },
  ].filter(Boolean);
  return <div className="flex items-center gap-2">
    <div className="min-w-0 flex-1">
      <HistoryRow entry={{ ...entry, title: entry.listTitle || entry.title }} dateLabel={entry.dateLine}
        palette={palette} onOpen={onOpenEntry} />
    </div>
    {actions.length ? <button type="button" className="p-2 rounded-md"
      aria-label={`${entry.title} · ${labels?.entryActions || 'Actions'}`} aria-haspopup="menu" aria-expanded={open}
      onClick={() => setOpen(true)}>
      <Icon spec={actionIcons.ellipsis} color={palette.textMuted} size={20} />
    </button> : null}
    {open ? <DropdownMenu open closeLabel={labels?.close || 'Close'} palette={palette} onClose={() => setOpen(false)}>
      {actions.map(action => <DropdownItem key={action.label} label={action.label} palette={palette}
        onPress={() => { setOpen(false); action.onPress?.(entry); }} />)}
    </DropdownMenu> : null}
  </div>;
}

function HistoryDay({ day, mode, display, labels, onLoadMore, onLoadDay, onRetryDay, onOpenActivity, ...rowProps }) {
  const copy = copyLabels(labels);
  const entries = day.entries || [];
  if (display === 'list') {
    return <div id={`history-day-${day.key}`} className="history-day">
      {day.lazy ? <LazyDay {...{ day, labels, onLoadDay, onRetryDay }} /> : <>
        {entries.map(entry => <ListEntry key={entry.key} entry={entry} labels={labels}
          onOpenActivity={onOpenActivity} {...rowProps} />)}
        {day.hasMore ? <DayOverflow {...{ day, labels, onLoadMore }} /> : null}
      </>}
    </div>;
  }
  const standard = entries.filter(entry => !NON_POSTER_TYPES.has(entry.mediaType));
  const square = entries.filter(entry => SQUARE_TYPES.has(entry.mediaType));
  const video = entries.filter(entry => entry.mediaType === 'video');

  return <div id={`history-day-${day.key}`} className="history-day space-y-4">
    <div className="flex items-center justify-between gap-4 pb-3 border-b border-[var(--color-border)]">
      <div className="history-date-row">
        {day.weekday ? <span className="text-xl font-semibold text-[var(--color-text)]">{day.weekday}</span> : null}
        <span className={`text-xl text-[var(--color-text)]${day.weekday ? '' : ' font-semibold'}`}>
          {day.weekday ? ` ${day.dateLabel}` : day.dateLabel}
        </span>
      </div>
      <div className="text-right">
        <DaySummary day={day} mode={mode} labels={copy} />
      </div>
    </div>

    {day.lazy
      ? <LazyDay day={day} labels={copy} onLoadDay={onLoadDay} onRetryDay={onRetryDay} />
      : <>
        <DayGrid entries={standard} extraClass="" labels={copy} onOpenActivity={onOpenActivity} />
        <DayGrid entries={square} extraClass=" mt-4" labels={copy} onOpenActivity={onOpenActivity} />
        <DayGrid entries={video} extraClass=" mt-4 media-grid-video" labels={copy} onOpenActivity={onOpenActivity} />
        {day.hasMore ? <DayOverflow {...{ day, labels, onLoadMore }} /> : null}
      </>}
  </div>;
}

export function HistoryFeed(props) {
  return <SharedHistoryFeed {...props} renderDays={({ days, mode, display, palette }) => (
    <div className={display === 'list' ? '' : 'space-y-10'}>
      {days.map(day => <HistoryDay key={day.key} {...props} {...{ day, mode, display, palette }} />)}
    </div>
  )} />;
}

export {
  HistoryActivityDialog,
  HistoryEditDialog,
  HistoryDeleteDialog,
};
