import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ActivityIndicator, Alert, AppState, Platform, Pressable, ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { Button } from '../../../frontend/ui/Button';
import { ActivityTimeline } from '../../../frontend/ui/ActivityTimeline';
import { HistoryActivityCalendar } from '../../../frontend/ui/HistoryFeed';
import { MediaCard } from '../../../frontend/ui/MediaCard';
import WindowedRail from './WindowedRail';
import { Icon } from '../../../frontend/ui/Icon';
import { actionIcons } from '../../../frontend/ui/actionIcons';
import { ProgressCard } from '../../../frontend/ui/ProgressCard.native';
import { ProgressDialog } from '../../../frontend/ui/ProgressDialog';
import { CollectionCopyDialog, collectionSeasonEpisodes } from '../../../frontend/ui/CollectionCopies';
import { renderSelectRowPicker } from './SelectRowPicker';
import { brightAccent } from './brightAccent';
import { renderMonthYearWheels, renderNumberWheel, renderTimeWheels } from './TrackDatePanels';
import { ListsForm } from '../../../frontend/ui/ListsFormView';
import { getActiveAuthSession } from '../data/authSession';
import { subscribePlaybackChanges } from '../data/playbackTransport';
import { SheetBodyScrollView } from '../components/SheetHost';
import { AdaptivePresentationSheet, renderBrowseSheet } from '../components/AdaptivePresentationSheet';
import { TrackPresentation } from './TrackPresentation';
import { withIdentityFooter } from './TrackIdentityFooter';
import { RatingStarIcon } from '../../../frontend/ui/RatingStarIcon.native';
import { RatingChip } from '../../../frontend/ui/RatingChip';
import { RatingCriteriaSheet } from '../../../frontend/ui/RatingCriteriaSheet';
import { criteriaBody, overallSummary, ratingFormValues } from '../../../frontend/ui/ratingScaleModel';
import { RatingStars } from '../../../frontend/ui/RatingStars';
import { MarkdownNotes } from '../../../frontend/ui/MarkdownNotes';
import { ConfirmDialog } from '../../../frontend/settings/ConfirmDialog';
import { ReviewShareFields } from '../../../frontend/ui/ReviewShareFields';
import { shareLink } from '../../../frontend/ui/shareLink';
import { reviewLink } from './mediaCardTransport';
import { TagAssignmentDialog } from '../../../frontend/ui/TagManagement';
import { itemTypeKey } from '../../../frontend/ui/tagTypes';
import { TrackDialog } from '../../../frontend/ui/TrackDialog';
import { RequestPanel } from '../../../frontend/ui/IntegrationPanels';
import {
  applyListToggle,
  initialTrackValues,
  listsMembership,
  normalizeListsModel,
  normalizeTrackForm,
} from '../../../frontend/ui/mediaCardForms';
import { favoriteAction, favoriteColor } from '../../../frontend/ui/FavoriteButton';
import {
  DetailActionBar,
  DetailBlock,
  DetailCollectionBlock,
  DetailEmpty,
  DetailEpisodeCards,
  DetailIssueCards,
  DetailLoading,
  DetailNotesBlock,
  DetailScoreRow,
} from '../../../frontend/ui/DetailPage';
import { DetailTrackingHistory } from '../../../frontend/ui/DetailSecondary';
import { DetailEpisodeHeader } from '../../../frontend/ui/DetailEpisode';
// Named with its extension: a bare name picks the server page's .web.jsx adapter on web.
import { EditionPicker } from '../../../frontend/ui/ArtworkPicker.jsx';
import { createListTransport } from '../data/listTransport';
import { CoverDialog } from './CoverDialog';
import { formatUserDate } from '../data/userDate';
import { floppyEditionOptions } from '../../../frontend/ui/floppyIdentity';
import { listLabels } from './MediaCardSlot';
import {
  identityKey as detailIdentityKey,
  mediaPath,
  mergeScoreChips,
  normalizeApiIdentity,
  selectedDetailField,
  visibleProviderChips,
} from '../data/detailTransportCore';
import {
  collectionAddressFor,
  BARCODE_FIELD,
  copyFieldsFor,
  copyValuesFromCopy,
  createCollectionTransport,
  emptyCopyValues,
  gamePlatformOptionsFromPayload,
} from '../data/collectionTransport';
import {
  cancelRewatch,
  deleteHistoryEntry,
  loadActivityTimeline,
  loadActivitySessions,
  loadAnimeEpisodes,
  loadCheckIn,
  loadCollectionEntries,
  acquireWantedCopy,
  loadCopyCover,
  loadCoverCandidates,
  removeCopyCover,
  removeWantedCopy,
  saveCopyCover,
  loadDetailTracking,
  loadEditions,
  loadIssues,
  loadProgressCard,
  loadScores,
  loadSeasonEpisodes,
  loadPlexWatchlist,
  loadSeerr,
  requestSeerr,
  togglePlexWatchlist,
  runCheckIn,
  saveCover,
  saveEdition,
  saveEntryNotes,
  syncMetadata,
  watchEpisode,
} from '../data/detailTransport';
import {
  createTag,
  deleteTrack,
  loadLists,
  loadTags,
  loadTrack,
  loadEpisodeRuntime,
  loadTrackTabs,
  saveArtwork,
  saveItemMetadata,
  saveCriteria,
  saveFavorite,
  saveScore,
  saveTrack, searchPeople,
  setDiscoverHidden,
  setTags,
  toggleList,
  unwatchEpisode,
} from './mediaCardTransport';
import { badgePalette, mediaCardPalette, palette as themePalette, progressDetailPalette, ratingPalette, spacing } from '../theme';
import { episodeTrackingForDetail, loadDetailHeader } from '../data/loadDetailHeader.mjs';
import {
  RELOAD_SCOPES,
  applyEpisodeScore,
  applyEpisodeWatched,
  applyTrackingStatus,
  applyViewerFavorite,
  applyViewerRating,
  createLatestGate,
  storedScore,
} from './detailActions.mjs';
import { useLibraryChanges } from '../data/libraryChanges';

// The detail page's own controls on top of the server page payload: the track
// dialog and check-in, tags, notes, lists, activity history, the progress card,
// collection copies, cover and edition pickers, provider scores with their
// series graphs, comic issues, anime episodes, requests and metadata sync. The
// screen owns the page model; this hook owns only what those controls read and
// write, and hands the screen the pieces to place in the shared detail view.

const accentContrast = badgePalette.indigo.color;

// One palette for the shared detail controls. Each colour comes from the theme
// tokens, so the iOS appearance and the web theme states still apply.
export const detailPagePalette = {
  ...themePalette,
  accentContrast,
  heroText: accentContrast,
  // The web score cards tint their fill and border with one accent per source.
  scoreAccents: {
    provider: { fill: 'rgba(34, 211, 238, 0.10)', border: 'rgba(34, 211, 238, 0.26)' },
    trakt: { fill: 'rgba(251, 113, 133, 0.10)', border: 'rgba(251, 113, 133, 0.26)' },
    imdb: { fill: 'rgba(251, 191, 36, 0.10)', border: 'rgba(251, 191, 36, 0.26)' },
    mal: { fill: 'rgba(129, 140, 248, 0.10)', border: 'rgba(129, 140, 248, 0.26)' },
    opencritic: { fill: 'rgba(251, 146, 60, 0.10)', border: 'rgba(251, 146, 60, 0.26)' },
    backloggd: { fill: 'rgba(129, 140, 248, 0.10)', border: 'rgba(129, 140, 248, 0.26)' },
    tomatometer: { fill: 'rgba(248, 113, 113, 0.10)', border: 'rgba(248, 113, 113, 0.26)' },
    popcornmeter: { fill: 'rgba(251, 146, 60, 0.10)', border: 'rgba(251, 146, 60, 0.26)' },
  },
  surfaceBorder: themePalette.border,
  placeholder: themePalette.surfaceStrong,
  mediaCard: mediaCardPalette,
  rating: { ...ratingPalette, focusStyle: {} },
};

const palette = detailPagePalette;
const formPalette = { ...palette, ...palette.mediaCard, radius: 8, focusStyle: {}, dateTime: palette.mediaCard };
formPalette.accentBright = brightAccent(formPalette.accent);

const EMPTY_TRACK = { open: false, status: 'ready', model: null, tabs: [], values: {}, tracked: false, busy: false, serverError: '' };
const EMPTY_EPISODES = { rows: [], status: 'idle', error: '', sort: null, direction: null, sorts: [] };
const NO_DIALOG = { kind: '', busy: false, error: '', data: null };
const NO_TRACKING = { catalogItemId: null, tracked: false, tracking: null, score: null, plays: 0, notes: [], history: [], sourceUrl: '', sourceName: '' };

// Web: "Add new entry" is offered on a completed or dropped entry of these types,
// and always for games (app/track_actions.py).
const ADD_ENTRY_ALWAYS = new Set(['game', 'boardgame']);
const ADD_ENTRY_WHEN_FINISHED = new Set(['movie', 'anime', 'book', 'comic']);
const FINISHED_STATUSES = new Set(['Completed', 'Dropped']);
// Collected as physical volumes, so each copy may carry its own jacket.
const VOLUME_TYPES = new Set(['manga', 'book', 'comic', 'comic_issue']);

function renderRating({ value, label, scaleMax, palette: ratingColors, onSelect }) {
  return <RatingStars scaleMax={scaleMax} value={value} label={label}
    renderStar={RatingStarIcon} onSelect={onSelect} palette={ratingColors} />;
}

/** Whether two transport identities name the same item. */
function sameIdentity(left, right) {
  return Boolean(left && right) && detailIdentityKey(left) === detailIdentityKey(right);
}

/** The transports' identity from the page payload's identity. */
export function featureIdentity(model) {
  return normalizeApiIdentity(model?.identity, {
    ...(model?.publicView ? { publicView: true } : {}),
    ...(model?.publicList ? { publicList: model.publicList } : {}),
  });
}

function collectionAddressForIdentity(target) {
  // A show or season collects every one of its episodes (PUT .../collect/).
  if (target.mediaType === 'tv' || target.mediaType === 'season') {
    return { path: `${mediaPath(target)}/collect/` };
  }
  return collectionAddressFor({
    media_type: target.mediaType,
    source: target.source,
    media_id: target.mediaId,
    season_number: target.seasonNumber,
    episode_number: target.episodeNumber,
  });
}

function MediaCardActionHost({ open, action, palette: colors, onClose, children }) {
  return <AdaptivePresentationSheet isPresented={!!open} onDismiss={onClose} onClose={onClose}
    title={action?.title} titleColor={colors?.text} containerColor={themePalette.sidebar}>
    <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingHorizontal: 16, paddingBottom: 24 }}>
      {children}
    </ScrollView>
  </AdaptivePresentationSheet>;
}

// An editor sheet: Cancel and Save live in the sheet toolbar, and leaving with
// unsaved changes asks first.
function NotesDialog({ open, note, busy, error, onSave, onClose }) {
  const [draft, setDraft] = useState('');
  const [visibility, setVisibility] = useState('private');
  const [spoilers, setSpoilers] = useState(false);
  const [confirming, setConfirming] = useState(false);
  useEffect(() => {
    if (!open) return;
    setDraft(note?.text || '');
    setVisibility(note?.reviewVisibility || 'private');
    setSpoilers(Boolean(note?.reviewContainsSpoilers));
    setConfirming(false);
  }, [open, note]);
  const dirty = draft !== (note?.text || '') || visibility !== (note?.reviewVisibility || 'private')
    || spoilers !== Boolean(note?.reviewContainsSpoilers);
  const url = reviewLink(note?.reviewUrl);
  return <AdaptivePresentationSheet isPresented={!!open} onDismiss={onClose} onClose={onClose}
    onRequestClose={() => { if (dirty) setConfirming(true); else onClose(); }} dismissGuarded={dirty}
    title="Notes" titleColor={formPalette.text} containerColor={themePalette.sidebar} cancelLabel="Cancel"
    primaryAction={{ label: 'Save', busy, disabled: busy, onPress: () => onSave(draft, {
      review_visibility: draft.trim() ? visibility : 'private',
      review_contains_spoilers: spoilers,
    }) }}>
    <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingHorizontal: 16, paddingBottom: 24, gap: 12 }}>
      <MarkdownNotes labelHidden grouped label="Notes" value={draft} onChangeText={setDraft} palette={formPalette} />
      <ReviewShareFields visibility={visibility} spoilers={spoilers} hasText={Boolean(draft.trim())}
        onVisibilityChange={setVisibility} onSpoilersChange={setSpoilers} disabled={busy}
        onShare={url ? () => shareLink(url).catch(() => {}) : undefined}
        renderPicker={renderSelectRowPicker} palette={formPalette} />
      {error ? <Text accessibilityRole="alert" style={[styles.dialogText, { color: palette.danger }]}>{error}</Text> : null}
    </ScrollView>
    <ConfirmDialog systemAlert visible={confirming} title="Discard changes?" confirmLabel="Discard" cancelLabel="Keep editing"
      palette={formPalette} onCancel={() => setConfirming(false)} onConfirm={() => { setConfirming(false); onClose(); }} />
  </AdaptivePresentationSheet>;
}

function PlaysDialog({ open, identity, entries, onRemove, onClose }) {
  const [timeline, setTimeline] = useState({ status: 'idle', days: [], multiple: false });
  const [activity, setActivity] = useState(null);
  const [selectedDay, setSelectedDay] = useState('');
  const [removing, setRemoving] = useState(null);
  useEffect(() => {
    if (!open || !identity) return undefined;
    let cancelled = false;
    setTimeline({ status: 'loading', days: [], multiple: false });
    setActivity(null);
    setSelectedDay('');
    loadActivitySessions(identity).then(next => { if (!cancelled) setActivity(next); }).catch(() => {});
    loadActivityTimeline(identity)
      .then(next => { if (!cancelled) setTimeline({ status: 'ready', days: next.days, multiple: next.multipleInstances }); })
      .catch(() => { if (!cancelled) setTimeline({ status: 'error', days: [], multiple: false }); });
    return () => { cancelled = true; };
  }, [open, identity, entries.length]);
  const sessions = activity?.sessions || [];
  const calendar = new Set(sessions.map(session => session.date).filter(Boolean)).size > 1;
  const empty = timeline.status === 'ready' && !timeline.days.length && !entries.length;
  return <AdaptivePresentationSheet isPresented={!!open} onDismiss={onClose} onClose={onClose}
    title="Activity History" titleColor={formPalette.text} containerColor={themePalette.sidebar}>
    <SheetBodyScrollView contentContainerStyle={styles.historySheet}>
      {timeline.status === 'loading' ? <ActivityIndicator color={palette.accent} /> : null}
      {timeline.status === 'error' ? <Text accessibilityRole="alert" style={styles.dialogText}>Activity history could not be loaded.</Text> : null}
      {empty ? <Text style={styles.dialogText}>{"You haven't started tracking it yet."}</Text> : null}
      <ActivityTimeline days={timeline.days} multiple={timeline.multiple} entries={entries}
        palette={formPalette} onRemove={setRemoving} />
      {/* After the days: a month grid would fill the half-height sheet by itself. */}
      {calendar ? <HistoryActivityCalendar sessions={sessions}
        activityIntensity={activity.activityIntensity} selectedDay={selectedDay}
        onSelectDay={setSelectedDay} palette={formPalette} /> : null}
    </SheetBodyScrollView>
    <ConfirmDialog systemAlert visible={Boolean(removing)} title="Remove this entry?"
      message="Its dates, rating and notes are deleted. This cannot be undone."
      confirmLabel="Remove" cancelLabel="Cancel" palette={formPalette} onCancel={() => setRemoving(null)}
      onConfirm={() => { onRemove(removing); setRemoving(null); }} />
  </AdaptivePresentationSheet>;
}

function EditionDialog({ open, itemId, onSaved, onClose }) {
  const [query, setQuery] = useState('');
  const [state, setState] = useState({ status: 'loading', rows: [], selected: '' });
  const load = useCallback(needle => {
    setState(current => ({ ...current, status: 'loading' }));
    loadEditions(itemId, needle)
      .then(next => setState({ status: 'ready', ...next }))
      .catch(() => setState(current => ({ ...current, status: 'error' })));
  }, [itemId]);
  useEffect(() => { if (open) { setQuery(''); load(''); } }, [open, load]);
  const pick = async row => {
    try {
      await saveEdition(itemId, row.id);
      onSaved();
    } catch {
      setState(current => ({ ...current, status: 'error' }));
    }
  };
  return <MediaCardActionHost open={open} action={{ title: 'Edition' }} palette={formPalette} onClose={onClose}>
    <EditionPicker
      description="Pick a specific Hardcover edition (e.g. a different language or cover) to use for this title's title and cover. Leave the search blank to see every edition."
      provider="Hardcover" placeholder="Search editions..." query={query} results={state.rows}
      selectedId={state.selected} state={state.status} open
      palette={{ ...formPalette, radius: 8, radiusSmall: 6, accentText: formPalette.accentContrast }}
      onQueryChange={value => { setQuery(value); load(value.trim()); }}
      onSelect={pick} onRetry={() => load(query.trim())} />
  </MediaCardActionHost>;
}

// The web's "Save for later" list in a native sheet. Mounting it on open reads
// each platform's state fresh.
function RequestDialog({ open, identity, plex, seerr, onOpenUrl, onClose }) {
  // Joined by hand so a server installed under a sub-path keeps it.
  const server = String(getActiveAuthSession()?.serverUrl || '').replace(/\/+$/, '');
  const logo = name => `${server}/static/img/${name}-logo.svg`;
  return <MediaCardActionHost open={open} action={{ title: 'Save for later' }} palette={formPalette} onClose={onClose}>
    {open ? <RequestPanel palette={formPalette} onOpenUrl={onOpenUrl}
      plex={plex ? { logo: logo('plex'), load: () => loadPlexWatchlist(identity), toggle: () => togglePlexWatchlist(identity) } : null}
      seerr={seerr ? {
        logo: logo('seerr'),
        load: () => loadSeerr(identity),
        request: seasons => requestSeerr(identity, seasons),
      } : null} /> : null}
  </MediaCardActionHost>;
}

/**
 * @param model the page model the screen loaded (its `identity` names the item)
 * @param ready false while the page payload is loading or failed
 * @param refresh reloads the page model after a write
 * @param optimistic shows an action's result on the page model before the server answers
 */
export function useDetailFeatures({ model, ready, dataReady, refresh, optimistic, navigate, onOpenItem, onOpenExternal, shelfWidth }) {
  const { width } = useWindowDimensions();
  const [ratingOpen, setRatingOpen] = useState(false);
  // A custom rating scale: criterion values are edited here and saved together (chip lines or the sheet).
  const customScale = model?.viewerRating?.ratingScale || null;
  const [criteriaForm, setCriteriaForm] = useState({});
  const [criteriaSheet, setCriteriaSheet] = useState(false);
  const criteriaSnapshot = useRef(null);
  useEffect(() => {
    setCriteriaForm(customScale ? { ...ratingFormValues(customScale), score: model?.viewerRating?.value ?? '' } : {});
  }, [customScale, model?.viewerRating?.value]);
  const identityKey = JSON.stringify(featureIdentity(model));
  const identity = useMemo(() => JSON.parse(identityKey), [identityKey]);
  const enabled = Boolean(identity && ready && !model?.publicView);
  const title = model?.title || '';
  const [physicalTracking, setTracking] = useState(NO_TRACKING);
  const tracking = useMemo(() => episodeTrackingForDetail(model, physicalTracking), [model, physicalTracking]);
  const [track, setTrack] = useState(EMPTY_TRACK);
  const [trackTab, setTrackTab] = useState('general');
  useEffect(() => { if (!track.open) setTrackTab('general'); }, [track.open]);
  const [dialog, setDialog] = useState(NO_DIALOG);
  const [notice, setNotice] = useState('');
  const [collection, setCollection] = useState({ status: 'loading', entries: [], counts: [], error: '' });
  const [copy, setCopy] = useState({ open: false, values: {}, errors: {}, busy: false });
  const [progress, setProgress] = useState({ data: null, open: false, cancelling: false });
  const [scores, setScores] = useState({ chips: [], graphs: {}, gameLengths: null });
  const [checkin, setCheckin] = useState([]);
  const [checkinBusy, setCheckinBusy] = useState(false);
  const checkinRunning = useRef(false);
  const [headerReadyKey, setHeaderReadyKey] = useState(null);
  const [seerrFound, setSeerrFound] = useState(false);
  const [loadedEpisodes, setEpisodes] = useState(EMPTY_EPISODES);
  const episodes = loadedEpisodes.identityKey === identityKey ? loadedEpisodes : EMPTY_EPISODES;
  const [issues, setIssues] = useState({ rows: [], total: 0, status: 'idle', error: '', layout: 'grid', sort: null, direction: null, sorts: [] });
  const [siblings, setSiblings] = useState([]);
  // Each part of the page reloads on its own; an action reloads only the parts it changes.
  const [stamps, setStamps] = useState({ header: 0, collection: 0, episodes: 0 });
  const episodesGate = useRef(null);
  if (!episodesGate.current) episodesGate.current = createLatestGate();
  const pendingActions = useRef({ count: 0, scopes: new Set() });
  // A rating changes the scores listed in the activity history; it reloads when next opened.
  const historyStale = useRef(false);

  const isEpisode = identity?.mediaType === 'episode';
  useEffect(() => {
    if (!enabled || !isEpisode) return undefined;
    let active = true;
    loadEpisodeRuntime(identity).then(minutes => {
      if (!active || !minutes) return;
      setTrack(current => {
        if (!current.open || !sameIdentity(current.identity, identity)
          || (current.identity.libraryMediaType || '') !== (identity.libraryMediaType || '') || !current.model) return current;
        return { ...current, model: { ...current.model, fields: current.model.fields.map(field =>
          ['start_date', 'end_date'].includes(field.name) ? { ...field, runtimeMinutes: String(minutes) } : field) } };
      });
    });
    return () => { active = false; };
  }, [enabled, identity, isEpisode]);
  const isSeason = identity?.mediaType === 'season';
  const isFlatAnime = dataReady && identity?.mediaType === 'anime' && !model.usesSeasons;
  const isComic = identity?.mediaType === 'comic';
  const canRequest = identity?.source === 'tmdb' && (identity.mediaType === 'movie' || identity.mediaType === 'tv');
  /** Reloads the named parts once (all of them by default). */
  const reload = useCallback((scopes = RELOAD_SCOPES.all, options = {}) => {
    const parts = new Set(scopes);
    setStamps(current => ({
      header: current.header + (parts.has('header') ? 1 : 0),
      collection: current.collection + (parts.has('collection') ? 1 : 0),
      episodes: current.episodes + (parts.has('episodes') ? 1 : 0),
    }));
    if (parts.has('page')) refresh?.(options);
  }, [refresh]);
  const headerStamp = stamps.header;
  const collectionStamp = stamps.collection;
  const episodesStamp = stamps.episodes;

  /**
   * Runs a write whose result is already on screen. A failure puts the
   * previous state back and reports it. Once no write is in flight, the parts
   * the writes changed reload once, so the page ends where a full reload would.
   */
  const runOptimistic = useCallback(async ({ write, revert, scopes, onError }) => {
    const pending = pendingActions.current;
    pending.count += 1;
    // A failure that was put back needs no reload; one overtaken by a newer
    // tap reloads, so the page shows what the server kept.
    let restored = false;
    try {
      await write();
    } catch (cause) {
      restored = revert?.() === true;
      onError?.(cause);
    } finally {
      pending.count -= 1;
      if (!restored) scopes.forEach(scope => pending.scopes.add(scope));
      if (pending.count === 0 && pending.scopes.size) {
        const parts = [...pending.scopes];
        pending.scopes.clear();
        reload(parts);
      }
    }
  }, [reload]);

  // Ratings and plays recorded elsewhere reach an open page; web polls the
  // same change stamp from detail_score_chips.html and detail_title_block.html.
  useLibraryChanges(() => {
    if (pendingActions.current.count > 0) return false;
    reload(['page', 'header', 'episodes']);
    return true;
  }, { enabled, restartKey: identityKey });

  const cancelProgressRewatch = useCallback(async () => {
    const runKey = progress.data?.model?.runKey;
    if (!runKey) return;
    setProgress(current => ({ ...current, cancelling: true }));
    try {
      await cancelRewatch(identity, runKey);
    } catch {
      // A stale key (409) or a failed write: the fresh card below shows the
      // run the server kept, and the dialog re-offers cancel for that run.
    }
    let fresh = null;
    try { fresh = await loadProgressCard(identity); } catch { fresh = null; }
    setProgress(current => ({ ...current, data: fresh ?? current.data, cancelling: false }));
  }, [identity, progress.data]);

  useEffect(() => {
    if (!enabled) return undefined;
    let cancelled = false;
    // The native page reveals its header together; web's server-rendered
    // header already arrives with its tracking state and uses separate slots.
    loadDetailHeader(identity, { tracking: loadDetailTracking, progress: loadProgressCard,
      scores: loadScores, checkin: loadCheckIn }, NO_TRACKING).then(next => {
      if (cancelled) return;
      setTracking(next.tracking);
      setProgress({ data: next.progress, open: false });
      setScores(next.scores);
      setCheckin(next.checkin);
      setHeaderReadyKey(identityKey);
    });
    return () => { cancelled = true; };
  }, [enabled, identity, identityKey, headerStamp, canRequest]);

  useEffect(() => {
    if (!enabled) return undefined;
    let cancelled = false;
    let revision = 0;
    const refresh = () => {
      const request = ++revision;
      loadCheckIn(identity).then(next => {
        if (!cancelled && request === revision) setCheckin(next?.actions || []);
      }).catch(() => {});
    };
    const unsubscribe = subscribePlaybackChanges(refresh);
    const appState = AppState.addEventListener('change', value => { if (value === 'active') refresh(); });
    return () => { cancelled = true; unsubscribe(); appState?.remove(); };
  }, [enabled, identity]);

  // Older servers lack the capability flag; keep their existing discovery path
  // without holding the detail page on an optional external service.
  useEffect(() => {
    if (!enabled || !dataReady || !canRequest || model?.seerrConfigured !== undefined) return undefined;
    let cancelled = false;
    loadSeerr(identity).then(state => { if (!cancelled) setSeerrFound(Boolean(state)); })
      .catch(() => { if (!cancelled) setSeerrFound(false); });
    return () => { cancelled = true; };
  }, [enabled, identity, canRequest, dataReady, model?.seerrConfigured]);

  useEffect(() => {
    if (!enabled) return undefined;
    let cancelled = false;
    loadCollectionEntries(identity)
      .then(loaded => { if (!cancelled) setCollection({ status: 'ready', ...loaded, error: '' }); })
      .catch(cause => {
        if (!cancelled) setCollection({ status: 'error', entries: [], counts: [], error: cause?.message || 'Collection could not be loaded.' });
      });
    return () => { cancelled = true; };
  }, [enabled, identity, collectionStamp]);

  const refreshStaleHistory = useCallback(() => {
    if (!historyStale.current) return;
    historyStale.current = false;
    reload(['header']);
  }, [reload]);
  const episodesRef = useRef(episodes);
  episodesRef.current = episodes;
  const loadEpisodes = useCallback(async (more = false, sortOverride = null) => {
    if (!enabled || (!isFlatAnime && !isSeason)) return;
    if (more && episodesRef.current.status === 'loading') return;
    // A newer load or episode tap makes this answer stale.
    const token = episodesGate.current.begin();
    // The sort is the server's job (issue #1958): rows arrive in the
    // requested global order, so paging never re-sorts a partial page.
    const wanted = sortOverride || { sort: episodesRef.current.sort, direction: episodesRef.current.direction };
    setEpisodes(current => current.identityKey === identityKey
      ? { ...current, status: more || !current.rows.length ? 'loading' : 'ready', error: '' }
      : { ...EMPTY_EPISODES, identityKey, status: 'loading' });
    try {
      const next = isSeason ? await loadSeasonEpisodes(identity, identity.seasonNumber, { withPage: true, offset: more ? episodesRef.current.loadMore?.offset || 0 : 0, sort: wanted.sort, direction: wanted.direction })
        : await loadAnimeEpisodes(identity, more ? episodesRef.current.loadMore?.querystring : '', more ? {} : wanted);
      if (!episodesGate.current.isLatest(token)) return;
      setEpisodes(current => ({ ...current, rows: more ? [...current.rows, ...next.rows] : next.rows, loadMore: next.loadMore, total: next.total, sorts: next.sorts?.length ? next.sorts : current.sorts, sort: next.sort ?? wanted.sort ?? current.sort, direction: next.direction ?? wanted.direction ?? current.direction, status: 'ready', error: '' }));
    } catch (cause) {
      if (!episodesGate.current.isLatest(token)) return;
      setEpisodes(current => ({ ...current, status: 'error', error: cause?.message || 'Episodes could not be loaded.' }));
    }
  }, [enabled, identity, identityKey, isFlatAnime, isSeason, episodesStamp]);

  const changeEpisodeSort = useCallback((sort, direction) => {
    setEpisodes(current => ({ ...current, sort, direction, rows: [], loadMore: null, total: 0 }));
    loadEpisodes(false, { sort, direction });
  }, [loadEpisodes]);

  /** Changes episode rows on screen now; returns a revert that applies while still the latest change. */
  const patchEpisodes = useCallback((change, undo) => {
    const token = episodesGate.current.begin();
    // This change makes an unfinished load stale, so a revert must restart it.
    const interrupted = episodesRef.current.status === 'loading';
    setEpisodes(current => ({ ...current, rows: change(current.rows), error: '' }));
    return () => {
      if (!episodesGate.current.isLatest(token)) return false;
      setEpisodes(current => ({ ...current, rows: undo(current.rows) }));
      return !interrupted;
    };
  }, []);
  useEffect(() => { loadEpisodes(); }, [loadEpisodes]);

  // A comic volume lists its issues, twenty at a time.
  const issuesRef = useRef(issues);
  issuesRef.current = issues;
  const loadMoreIssues = useCallback(async (reset = false, sortOverride = null) => {
    if (!enabled || !isComic) return;
    const wanted = sortOverride || { sort: issuesRef.current.sort, direction: issuesRef.current.direction };
    setIssues(current => ({ ...current, status: 'loading', error: '', ...(reset ? { rows: [], total: 0 } : {}) }));
    try {
      const page = await loadIssues(identity, reset ? 0 : issuesRef.current.rows.length, 20, wanted);
      setIssues(current => ({ ...current, rows: reset ? page.rows : [...current.rows, ...page.rows], total: page.total, sorts: page.sorts?.length ? page.sorts : current.sorts, sort: page.sort ?? wanted.sort ?? current.sort, direction: page.direction ?? wanted.direction ?? current.direction, status: 'ready' }));
    } catch (cause) {
      setIssues(current => ({ ...current, status: 'error', error: cause?.message || 'Issues could not be loaded.' }));
    }
  }, [enabled, identity, isComic]);
  useEffect(() => { loadMoreIssues(true); }, [loadMoreIssues]);

  const changeIssuesSort = useCallback((sort, direction) => {
    setIssues(current => ({ ...current, sort, direction, rows: [], total: 0 }));
    loadMoreIssues(true, { sort, direction });
  }, [loadMoreIssues]);

  // The episode page steps to the previous and next episode of its season.
  useEffect(() => {
    if (!enabled || !isEpisode) { setSiblings([]); return undefined; }
    let cancelled = false;
    loadSeasonEpisodes(identity, identity.seasonNumber)
      .then(rows => { if (!cancelled) setSiblings(rows); })
      .catch(() => { if (!cancelled) setSiblings([]); });
    return () => { cancelled = true; };
  }, [enabled, identity, isEpisode]);

  const closeDialog = useCallback(() => setDialog(NO_DIALOG), []);
  const copyCoverPath = dialog.kind === 'copycover' ? dialog.data.path : '';
  const loadOneCopyCover = useCallback(() => loadCopyCover(copyCoverPath), [copyCoverPath]);
  const storeOneCopyCover = useCallback(cover => saveCopyCover(copyCoverPath, cover), [copyCoverPath]);
  const trackRequest = useRef(false);
  // The editor asks before it drops a draft, so the sheet's own close button goes through it.
  const trackClose = useRef(null);
  const [trackDirty, setTrackDirty] = useState(false);
  const closeTrack = useCallback(() => {
    if (!trackRequest.current) setTrack(EMPTY_TRACK);
  }, []);
  const coverItemId = tracking.catalogItemId;
  const loadCover = useCallback(() => loadCoverCandidates(coverItemId), [coverItemId]);
  const storeCover = useCallback(cover => saveCover(coverItemId, cover), [coverItemId]);

  const openTrack = useCallback(async (fresh = false, target = identity) => {
    if (!target) return;
    setTrack({ ...EMPTY_TRACK, identity: target, open: true, status: 'loading' });
    try {
      const loaded = await loadTrack(target, { trackTime: true, fresh });
      const floppy = sameIdentity(target, identity) ? model?.floppy : null;
      const trackModel = normalizeTrackForm(loaded.model);
      if (floppy && ['movie', 'episode'].includes(floppy.floppy_kind)) {
        trackModel.floppy = floppy;
        trackModel.isNew = !loaded.tracked;
        if (floppy.editions?.length > 1) trackModel.fields.push({
          name: 'floppy_edition', label: 'Edition for a new watch', type: 'select', value: '',
          options: floppyEditionOptions(floppy.editions),
        });
      }
      setTrack({
        ...EMPTY_TRACK,
        identity: target,
        open: true,
        status: 'ready',
        model: trackModel,
        tabs: loaded.tabs,
        tracked: loaded.tracked,
        values: initialTrackValues(trackModel),
      });
      if (target.mediaType === 'episode') {
        loadEpisodeRuntime(target).then(minutes => {
          if (!minutes) return;
          setTrack(current => !current.open || !sameIdentity(current.identity, target)
            || (current.identity.libraryMediaType || '') !== (target.libraryMediaType || '') || !current.model ? current : {
            ...current, model: { ...current.model, fields: current.model.fields.map(field =>
              ['start_date', 'end_date'].includes(field.name) ? { ...field, runtimeMinutes: String(minutes) } : field) },
          });
        });
      }
    } catch {
      setTrack({ ...EMPTY_TRACK, identity: target, open: true, status: 'error' });
    }
  }, [identity, model?.floppy]);

  const runTrackMutation = useCallback(async (action, fallbackError, after) => {
    if (!track.identity || !track.model || trackRequest.current) return;
    trackRequest.current = true;
    setTrack(current => ({ ...current, busy: true, serverError: '' }));
    try {
      await action(track.identity, track.model);
    } catch (cause) {
      setTrack(current => ({ ...current, busy: false, serverError: cause?.message || fallbackError }));
      return;
    } finally {
      trackRequest.current = false;
    }
    after?.();
    setTrack(EMPTY_TRACK);
    reload();
  }, [reload, track.identity, track.model]);

  const submitTrack = useCallback(values => runTrackMutation(
    (target, formModel) => saveTrack(target, formModel, values, track.tracked),
    'The change could not be saved.',
    () => { if (sameIdentity(track.identity, identity)) setTracking(current => applyTrackingStatus(current, values?.status)); },
  ), [identity, runTrackMutation, track.identity, track.tracked]);

  // Saves the form as a new entry beside the one being edited, as the web's "Save as new entry" does.
  const saveAsNewTrack = useCallback(values => runTrackMutation(
    (target, formModel) => saveTrack(target, formModel, values, false),
    'The entry could not be added.',
  ), [runTrackMutation]);

  const removeTrack = useCallback(() => runTrackMutation(
    (target, formModel) => deleteTrack(target, formModel),
    'The entry could not be removed.',
  ), [runTrackMutation]);

  const retryTabs = useCallback(async () => {
    if (!track.identity) return;
    try {
      const tabs = await loadTrackTabs(track.identity);
      setTrack(current => ({ ...current, tabs }));
    } catch {
      setTrack(current => ({
        ...current,
        tabs: current.tabs.map(tab => (tab.status === 'error' ? { ...tab, error: 'Tabs could not be reloaded.' } : tab)),
      }));
    }
  }, [track.identity]);

  // Tags: both the Tags dialog and the track dialog's Tags tab write through here.
  const applyTags = useCallback(async (tagList, toggledId, target = identity) => {
    const next = tagList.map(tag => (tag.id === toggledId ? { ...tag, hasTag: !tag.hasTag } : tag));
    await setTags(target, next.filter(tag => tag.hasTag).map(tag => tag.id));
    return next;
  }, [identity]);

  const toggleTrackTag = useCallback(async tag => {
    const tab = track.tabs.find(entry => entry.kind === 'tags');
    const mark = (pending, errorText) => setTrack(current => ({
      ...current,
      tabs: current.tabs.map(entry => (entry.kind !== 'tags' ? entry : {
        ...entry,
        tags: (entry.tags || []).map(row => (row.id === tag.id
          ? { ...row, pending, error: errorText, hasTag: errorText || pending ? row.hasTag : !row.hasTag }
          : row)),
      })),
    }));
    mark(true, '');
    try {
      await applyTags(tab?.tags || [], tag.id, track.identity);
      mark(false, '');
    } catch {
      mark(false, 'Could not update this tag.');
    }
  }, [applyTags, track.tabs, track.identity]);

  const createAndApplyTag = useCallback(async (target, existingTags, name) => {
    const created = await createTag(name);
    const applied = (existingTags || []).filter(row => row.hasTag).map(row => row.id);
    await setTags(target, [...applied, String(created.id)]);
    return { id: String(created.id), name, hasTag: true, pending: false, error: '' };
  }, []);

  const createTrackTag = useCallback(async name => {
    try {
      const tab = track.tabs.find(entry => entry.kind === 'tags');
      const added = await createAndApplyTag(track.identity, tab?.tags, name);
      setTrack(current => ({
        ...current,
        tabs: current.tabs.map(entry => (entry.kind !== 'tags' ? entry : {
          ...entry,
          tags: [...(entry.tags || []), added],
        })),
      }));
      return true;
    } catch {
      return false;
    }
  }, [createAndApplyTag, track.identity, track.tabs]);

  const openTags = useCallback(async () => {
    setDialog({ kind: 'tags', busy: true, error: '', data: [] });
    try {
      setDialog({ kind: 'tags', busy: false, error: '', data: await loadTags(identity) });
    } catch (cause) {
      setDialog({ kind: 'tags', busy: false, error: cause?.message || "Couldn't load your tags.", data: [] });
    }
  }, [identity]);

  const toggleDialogTag = useCallback(async tag => {
    setDialog(current => ({ ...current, busy: true, error: '' }));
    try {
      const next = await applyTags(dialog.data, tag.id);
      setDialog({ kind: 'tags', busy: false, error: '', data: next });
    } catch {
      setDialog(current => ({ ...current, busy: false, error: 'Could not update this tag.' }));
    }
  }, [applyTags, dialog.data]);

  const createDialogTag = useCallback(async name => {
    try {
      const added = await createAndApplyTag(identity, dialog.data, name);
      setDialog(current => ({ ...current, data: [...(current.data || []), added] }));
      return true;
    } catch {
      return false;
    }
  }, [createAndApplyTag, dialog.data, identity]);

  // Lists for the page item, or for an issue's own identity.
  const openLists = useCallback(async (target = identity, itemTitle = title) => {
    const blank = { membership: {}, model: null, pending: {}, errors: {} };
    setDialog({ kind: 'lists', busy: true, error: '', target, data: { status: 'loading', ...blank } });
    try {
      const data = normalizeListsModel(await loadLists(target, itemTitle));
      setDialog({ kind: 'lists', busy: false, error: '', target, data: { ...blank, status: 'ready', model: data, membership: listsMembership(data) } });
    } catch {
      setDialog({ kind: 'lists', busy: false, error: '', target, data: { status: 'error', ...blank } });
    }
  }, [identity, title]);

  const toggleListMembership = useCallback(async list => {
    const data = dialog.data;
    if (!data || data.pending[list.id]) return;
    const patch = value => setDialog(current => ({ ...current, data: { ...current.data, ...value(current.data) } }));
    patch(current => ({ pending: { ...current.pending, [list.id]: true }, errors: { ...current.errors, [list.id]: '' } }));
    try {
      const result = await toggleList(dialog.target || identity, list.id, Boolean(data.membership[list.id]));
      patch(current => ({ membership: applyListToggle(current.membership, list.id, result.hasItem), pending: { ...current.pending, [list.id]: false } }));
    } catch (cause) {
      patch(current => ({ pending: { ...current.pending, [list.id]: false }, errors: { ...current.errors, [list.id]: cause?.message || listLabels.toggleFailed } }));
    }
  }, [dialog.data, dialog.target, identity]);

  const openNotes = useCallback(note => {
    const target = note || ('noteTarget' in tracking ? tracking.noteTarget : tracking.tracking && {
      id: String(tracking.tracking.id), text: tracking.tracking.notes,
      reviewVisibility: tracking.tracking.reviewVisibility,
      reviewContainsSpoilers: tracking.tracking.reviewContainsSpoilers,
      reviewUrl: tracking.tracking.reviewUrl,
    });
    // Notes belong to an entry: an untracked item opens the track dialog instead.
    if (!target || target.id === 'null') { openTrack(); return; }
    setDialog({ kind: 'notes', busy: false, error: '', data: target });
  }, [tracking, openTrack]);

  const saveNotes = useCallback(async (text, review) => {
    setDialog(current => ({ ...current, busy: true, error: '' }));
    try {
      await saveEntryNotes(dialog.data.identity || identity, dialog.data.id, text, review);
      closeDialog();
      reload();
    } catch (cause) {
      setDialog(current => ({ ...current, busy: false, error: cause?.message || 'The notes could not be saved.' }));
    }
  }, [closeDialog, dialog.data, identity, reload]);

  const removePlay = useCallback(async entry => {
    try {
      await deleteHistoryEntry(entry.identity || dialog.target || identity, entry.id);
      reload();
    } catch (cause) {
      setNotice(cause?.message || 'The play could not be removed.');
    }
  }, [dialog.target, identity, reload]);

  const runSync = useCallback(async () => {
    setNotice('Syncing metadata…');
    try {
      await syncMetadata(identity);
      setNotice('Metadata synced successfully.');
      reload(RELOAD_SCOPES.all, { artwork: true });
    } catch (cause) {
      setNotice(cause?.message || 'Metadata could not be synced.');
    }
  }, [identity, reload]);

  const rateEpisode = useCallback((child, score) => {
    const previous = child.score ?? null;
    const revert = patchEpisodes(rows => applyEpisodeScore(rows, child.identity, score),
      rows => applyEpisodeScore(rows, child.identity, previous));
    return runOptimistic({
      write: () => saveScore(child.identity, storedScore(score, child.scaleMax)),
      revert,
      scopes: RELOAD_SCOPES.episodeRate,
      onError: cause => setEpisodes(current => ({ ...current, error: cause?.message || 'The score could not be saved.' })),
    });
  }, [patchEpisodes, runOptimistic]);

  function openCopyDialog(target = identity, itemTitle = title) {
    setCopy({ open: true, target, title: itemTitle, context: null, values: emptyCopyValues(copyFieldsFor(target.mediaType)), errors: {}, busy: false, gamePlatforms: [] });
    loadCollectionEntries(target).then(loaded => {
      setCopy(current => current.open && current.target === target ? { ...current, context: loaded.context, barcode: loaded.barcode,
        values: loaded.barcode?.value && !current.editingId ? { ...current.values, barcode: loaded.barcode.value } : current.values } : current);
    }).catch(() => {
      setCopy(current => current.open && current.target === target ? { ...current, context: { error: true } } : current);
    });
    // Loaded once when the editor opens; the Custom search only filters it.
    if (target.mediaType === 'game') {
      createCollectionTransport().loadFields()
        .then(payload => {
          const platforms = gamePlatformOptionsFromPayload(payload);
          setCopy(current => current.open && current.target === target ? { ...current, gamePlatforms: platforms } : current);
        })
        .catch(() => {});
    }
  }

  async function saveCopy() {
    if (copy.busy) return;
    setCopy(current => ({ ...current, busy: true, errors: {} }));
    try {
      const transport = createCollectionTransport();
      if (copy.editingId && copy.editingKind === 'season') {
        await transport.updateSeason({ seasonId: copy.editingId, values: copy.values, initial: copy.initialValues });
      } else if (copy.editingId) {
        await transport.updateCopy({ entryId: copy.editingId, values: copy.values, initial: copy.initialValues });
      } else {
        await transport.addCopy({ address: collectionAddressForIdentity(copy.target), values: copy.values });
      }
      const loaded = await loadCollectionEntries(identity);
      setCollection({ status: 'ready', ...loaded, error: '' });
      setCopy({ open: false, values: {}, errors: {}, busy: false });
      reload();
    } catch (cause) {
      setCopy(current => ({ ...current, busy: false, errors: { form: cause?.message || 'The copy could not be saved.' } }));
    }
  }

  function editCollectionCopy(entry) {
    const values = copyValuesFromCopy(entry);
    setCopy(current => ({ ...current, editingId: entry.id, editingKind: entry.kind, editingLabel: entry.label, values, initialValues: values, errors: {} }));
  }

  // The cover editor is its own sheet, so the copy sheet closes and comes back.
  function changeCopyCover(path) {
    const { target, title: itemTitle } = copy;
    setCopy(current => ({ ...current, open: false }));
    setDialog({ ...NO_DIALOG, kind: 'copycover', data: { path, target, itemTitle } });
  }

  function closeCopyCover() {
    const { target, itemTitle } = dialog.data;
    closeDialog();
    openCopyDialog(target, itemTitle);
  }

  async function changeWanted(change) {
    setCopy(current => ({ ...current, busy: true, errors: {} }));
    try {
      await change();
      const [parent, target] = await Promise.all([loadCollectionEntries(identity), loadCollectionEntries(copy.target)]);
      setCollection({ status: 'ready', ...parent, error: '' });
      setCopy(current => ({ ...current, context: target.context, busy: false }));
      reload();
    } catch (cause) {
      setCopy(current => ({ ...current, busy: false, errors: { form: cause?.message || 'That did not work.' } }));
    }
  }

  function removeWanted(wanted) {
    Alert.alert('Remove from wanted?', wanted.label || 'This copy', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Remove', style: 'destructive', onPress: () => changeWanted(() => removeWantedCopy(wanted.id)) },
    ]);
  }

  function removeCollectionCopy(entry) {
    Alert.alert(entry.kind === 'season' ? 'Remove season?' : 'Remove copy?', entry.kind === 'season' ? 'This removes all collected episode entries for this season.' : 'This removes the selected collection entry.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Remove', style: 'destructive', onPress: async () => {
        setCopy(current => ({ ...current, busy: true, errors: {} }));
        try {
          const transport = createCollectionTransport();
          if (entry.kind === 'season') await transport.removeSeason({ seasonId: entry.id });
          else await transport.removeCopy({ entryId: entry.id });
          const [parent, target] = await Promise.all([loadCollectionEntries(identity), loadCollectionEntries(copy.target)]);
          setCollection({ status: 'ready', ...parent, error: '' });
          setCopy(current => ({ ...current, context: target.context, busy: false,
            ...(current.editingId === entry.id ? { editingId: null, values: emptyCopyValues(copyFieldsFor(current.target.mediaType)), initialValues: {} } : {}) }));
          reload();
        } catch (cause) {
          setCopy(current => ({ ...current, busy: false, errors: { form: cause?.message || 'The copy could not be removed.' } }));
        }
      } },
    ]);
  }

  const wantedCopies = copy.context?.wanted || [];
  const rawCopies = copy.context?.copies || [];
  const mapCopy = entry => ({
    id: String(entry.id),
    label: entry.item__season_number == null ? (entry.label || entry.item__title || 'Copy')
      : `S${String(entry.item__season_number).padStart(2, '0')}${entry.item__episode_number == null ? '' : `E${String(entry.item__episode_number).padStart(2, '0')}`} · ${entry.item__title}`,
    mediaType: entry.media_type || '', resolution: entry.resolution || '', hdr: entry.hdr || '',
    is3d: !!entry.is_3d, audioCodec: entry.audio_codec || '', audioChannels: entry.audio_channels || '',
    bitrate: entry.bitrate == null ? '' : String(entry.bitrate),
    purchasePrice: entry.purchase_price == null ? '' : String(entry.purchase_price),
    purchaseLocation: entry.purchase_location || '', collectedAt: (entry.collected_at || '').slice(0, 10),
    ...(VOLUME_TYPES.has(copy.target?.mediaType) ? {
      cover: entry.image || '', coverPath: `/api/v1/collection/${entry.id}/cover/`,
    } : null),
  });
  const auditKind = copy.context?.auditKind;
  const auditRows = copy.context?.auditEntries || [];
  const collectionCopies = auditKind === 'seasons' && auditRows.length
    ? auditRows.map(row => {
      const metadata = row.metadata || {};
      const episodes = collectionSeasonEpisodes(row.episodes || []);
      return { ...mapCopy(metadata), id: String(row.id), kind: 'season', label: row.title,
        sourceLabels: row.source_labels, qualityLabel: row.quality_label, collectedAt: '', episodes };
    })
    : auditKind === 'episodes' && auditRows.length
      ? auditRows.map(row => {
        const raw = rawCopies.find(entry => entry.id === row.id);
        return raw ? { ...mapCopy(raw), label: row.title, sourceLabels: row.source_labels, qualityLabel: row.quality_label } : null;
      }).filter(Boolean)
      : rawCopies.filter(entry => entry.item__media_type === copy.target?.mediaType).map(mapCopy);


  if (!enabled) return { enabled: false };

  // Check-in's Edit names the entry the web shows; /state/ lists newest created first.
  const editAction = checkin.find(action => action.key === 'edit');
  const status = editAction?.status || tracking.tracking?.status || '';
  const editCurrent = (action = editAction) => openTrack(false,
    action?.instance_id ? { ...identity, instanceId: Number(action.instance_id) } : identity);
  const statusText = status.replace('In progress', 'In Progress');
  const offersNewEntry = tracking.tracked && (
    ADD_ENTRY_ALWAYS.has(identity.mediaType)
    || (ADD_ENTRY_WHEN_FINISHED.has(identity.mediaType) && FINISHED_STATUSES.has(status)));
  const runCheckinAction = async action => {
    // A second tap while the first is still saving must not send another.
    if (checkinRunning.current) return;
    checkinRunning.current = true;
    setCheckinBusy(true);
    try {
      const next = await runCheckIn(identity, action.key);
      setCheckin(next?.actions || []);
      if (action.then === 'edit') editCurrent(next?.actions?.find(item => item.key === 'edit'));
      else reload();
    } catch (cause) {
      setNotice(cause?.message || 'The check-in could not be updated.');
    } finally {
      checkinRunning.current = false;
      setCheckinBusy(false);
    }
  };
  const trackActions = checkin.map(action => ({
    key: action.key,
    label: action.key === 'edit' ? (statusText || action.label) : action.label,
    icon: action.icon,
    onPress: () => {
      if (action.key === 'edit') editCurrent();
      else if (action.key === 'create') openTrack(true);
      else runCheckinAction(action);
    },
  }));
  const trackRest = trackActions.slice(1);
  const openKind = kind => () => {
    if (kind === 'history') refreshStaleHistory();
    setDialog({ ...NO_DIALOG, kind });
  };
  const historyItem = { key: 'history', label: 'View history', icon: 'history', onPress: openKind('history') };
  const canPickCover = tracking.tracked && tracking.catalogItemId && !isEpisode;
  // Keep cover/edition tools available without displacing the PWA's quick actions.
  const extraItems = [
    canPickCover ? { key: 'cover', label: 'Change cover', icon: 'image', onPress: openKind('cover') } : null,
    canPickCover && identity.source === 'hardcover' && identity.mediaType === 'book'
      ? { key: 'edition', label: 'Edition', icon: 'book', onPress: openKind('edition') } : null,
  ].filter(Boolean);
  const linkSections = model?.linkSections?.filter(section => section.entries?.some(entry => entry.url)) || [];
  const links = linkSections.length ? linkSections : tracking.sourceUrl
    ? [{ title: 'Source', entries: [{ label: tracking.sourceName || 'Source', url: tracking.sourceUrl }] }]
    : [];
  const sourceItem = links.length ? {
    key: 'source',
    label: 'Links',
    icon: 'link',
    onPress: openKind('links'),
  } : null;
  const canSeerr = Boolean(model?.seerrConfigured ?? seerrFound);
  const canPlex = Boolean(model?.plexWatchlist);
  const viewerRating = model?.viewerRating;
  const saveFavoriteState = next => {
    const previous = Boolean(viewerRating?.favorite);
    const token = optimistic?.apply(current => applyViewerFavorite(current, next));
    return runOptimistic({
      write: () => saveFavorite(viewerRating.favoriteItemId, next),
      revert: () => optimistic?.revert(token, current => applyViewerFavorite(current, previous)),
      scopes: RELOAD_SCOPES.rate,
      onError: cause => setNotice(cause?.message || 'The favorite could not be saved.'),
    });
  };
  // Favoriting is independent of the score, so it sits with the other quick actions: it works for an
  // unrated item and on a custom scale, where the rating control opens a form instead of the popup.
  const favoriteQuick = viewerRating?.favoriteEnabled && viewerRating.favoriteItemId != null && !tracking.unavailable
    ? favoriteAction({ favorited: Boolean(viewerRating.favorite), onToggle: () => saveFavoriteState(!viewerRating.favorite) }) : null;
  const quickItems = [
    favoriteQuick,
    canSeerr || canPlex ? { key: 'request', label: 'Save for later', icon: 'bookmark', onPress: openKind('request') } : null,
    sourceItem,
    { key: 'tags', label: 'Tags', icon: 'tag', onPress: () => openTags() },
    { key: 'lists', label: 'Add to list', icon: 'listAdd', onPress: () => openLists() },
    historyItem,
    identity.source !== 'manual' ? { key: 'sync', label: 'Sync metadata', icon: 'sync', onPress: runSync } : null,
  ].filter(Boolean);
  // PWA keeps four quick actions plus More below 400px; wider screens expose them.
  const overflowItems = width < 400 && quickItems.length > 5 ? quickItems.slice(4) : [];
  const moreItems = [...overflowItems, ...extraItems];

  const actions = isEpisode ? {
    primary: {
      label: tracking.unavailable ? 'Tracking unavailable' : tracking.plays > 0 ? 'Watched' : 'Mark Watched',
      disabled: Boolean(tracking.unavailable),
      icon: tracking.plays > 0 ? 'eye' : 'eyeClosed',
      onPress: () => openTrack(false),
    },
    quick: [
      { key: 'notes', label: 'Add or edit notes', icon: 'page', onPress: () => openNotes() },
      { key: 'lists', label: 'Add to custom lists', icon: 'listAdd', onPress: () => openLists() },
      { key: 'history', label: 'View your activity history', icon: 'history', onPress: openKind('history') },
    ],
  } : {
    primary: trackActions.length ? {
      label: trackActions[0].label,
      icon: trackActions[0].icon,
      onPress: trackActions[0].onPress,
      busy: checkinBusy,
    } : {
      label: tracking.unavailable ? 'Tracking unavailable' : !tracking.tracked ? 'Add to tracker' : (offersNewEntry ? 'Add new entry' : (statusText || 'Edit')),
      disabled: Boolean(tracking.unavailable),
      icon: tracking.tracked && !offersNewEntry ? 'edit' : 'plus',
      onPress: () => openTrack(Boolean(offersNewEntry)),
    },
    edit: trackActions.length
      ? (trackRest.length > 1
        ? { label: 'More tracking actions', icon: 'chevronDown', onPress: openKind('trackmenu') }
        : trackRest.length === 1
          ? { label: trackRest[0].key === 'edit' ? `Edit entry, ${status}` : trackRest[0].label, icon: trackRest[0].icon, onPress: trackRest[0].onPress }
          : null)
      : offersNewEntry ? { label: `Edit entry, ${status}`, onPress: () => openTrack(false) } : null,
    quick: [
      ...(overflowItems.length ? quickItems.slice(0, 4) : quickItems),
      moreItems.length ? { key: 'more', label: 'More', icon: 'ellipsis', onPress: openKind('more') } : null,
    ].filter(Boolean),
  };

  const providerLogo = model?.scoreChips?.find(chip => chip.key === 'provider')?.logo_src || '';
  const chips = visibleProviderChips(mergeScoreChips([], scores, providerLogo), model?.floppy?.rating_visibility, identity.source);
  const visibleGraphs = Object.fromEntries(Object.entries(scores.graphs || {}).filter(
    ([key]) => chips.some(chip => chip.graph === key),
  ));
  const saveCriteriaForm = () => {
    const summary = overallSummary(customScale, criteriaForm);
    const body = criteriaBody(customScale, criteriaForm);
    setNotice('');
    if (tracking.tracked) historyStale.current = true;
    return runOptimistic({
      write: () => saveCriteria(identity, { ...body, ...(summary.manual ? { score: Number(criteriaForm.score) } : {}) }),
      revert: () => {},
      scopes: RELOAD_SCOPES.rate,
      onError: cause => setNotice(cause?.message || 'The rating could not be saved.'),
    });
  };
  const chip = viewerRating?.editable ? <RatingChip
    scale={customScale}
    onOpenSheet={() => { criteriaSnapshot.current = criteriaForm; setCriteriaSheet(true); }}
    value={viewerRating.value}
    scaleMax={viewerRating.scaleMax || 10}
    displayValue={viewerRating.displayValue}
    cardDisplayValue={viewerRating.cardDisplayValue ?? (viewerRating.value == null ? null : Number(viewerRating.value).toFixed(1))}
    derived={viewerRating.derived}
    layout={isEpisode ? 'pill' : 'card'}
    palette={ratingPalette}
    renderStar={RatingStarIcon}
    open={ratingOpen}
    onOpenChange={setRatingOpen}
    favorited={Boolean(viewerRating.favorite)}
    onFavoriteToggle={viewerRating.favoriteEnabled && viewerRating.favoriteItemId != null && !tracking.unavailable
      ? saveFavoriteState : undefined}
    onSelect={score => {
      // The rating shows at once; a failed save puts the previous one back.
      const previous = viewerRating.value ?? null;
      setNotice('');
      if (tracking.tracked) historyStale.current = true;
      const token = optimistic?.apply(current => applyViewerRating(current, score));
      return runOptimistic({
        write: () => saveScore(identity, storedScore(score, viewerRating.scaleMax)),
        revert: () => optimistic?.revert(token, current => applyViewerRating(current, previous)),
        // An untracked item gains an entry, which changes the header too.
        scopes: tracking.tracked ? RELOAD_SCOPES.rate : RELOAD_SCOPES.all,
        onError: cause => setNotice(cause?.message || 'The rating could not be saved.'),
      });
    }} /> : null;
  const ratingSlot = chip && customScale ? <>
    {chip}
    <RatingCriteriaSheet renderSheet={renderBrowseSheet} open={criteriaSheet} scale={customScale} values={criteriaForm} palette={palette}
      onChange={(name, value) => setCriteriaForm(current => ({ ...current, [name]: value }))}
      onClose={() => { setCriteriaSheet(false); saveCriteriaForm(); }}
      onCancel={() => { setCriteriaForm(criteriaSnapshot.current || {}); setCriteriaSheet(false); }} renderWheel={renderNumberWheel}
      subtitle={customScale.name} />
  </> : chip;
  const progressSlot = progress.data ? <ProgressCard
    model={progress.data.card}
    variant="detail"
    labels={progress.data.model?.labels}
    palette={progressDetailPalette}
    onOpen={() => setProgress(current => ({ ...current, open: true }))} /> : null;

  const at = isEpisode ? siblings.findIndex(row => Number(row.number) === Number(identity.episodeNumber)) : -1;
  // Seasons and episodes open as the show's own detail types, as the page payload names them.
  const openChild = child => {
    const target = child.identity || {};
    const seasoned = target.mediaType === 'season' || target.mediaType === 'episode';
    onOpenItem?.({ identity: seasoned ? { ...target, mediaType: target.libraryMediaType === 'anime' ? 'anime' : 'tv', detailType: target.mediaType } : target });
  };

  const collectionAddress = collectionAddressForIdentity(identity);
  // The episode page (web episode_details): its title line and episode picker.
  const currentEpisode = at >= 0 ? siblings[at] : null;
  const headerSlot = isEpisode ? <DetailEpisodeHeader
    showStill={false}
    episode={{
      title,
      seasonTitle: `Season ${identity.seasonNumber}`,
      numberLabel: `Ep ${identity.episodeNumber}`,
      airDate: model?.floppy?.metadata_active_fields?.includes('release_date')
        ? formatUserDate(selectedDetailField(model.floppy, 'release_date', '')) : (currentEpisode?.airDate || ''),
      runtime: currentEpisode?.runtime || '',
      watchedText: tracking.plays ? (tracking.plays === 1 ? 'Watched once' : `Watched ${tracking.plays} times`) : '',
    }}
    selector={siblings.length ? {
      items: siblings.map(row => ({
        key: row.key,
        label: `${row.number}. ${Number(row.number) === Number(identity.episodeNumber) ? selectedDetailField(model.floppy, 'title', row.title) : row.title}`,
        current: Number(row.number) === Number(identity.episodeNumber),
        identity: row.identity,
      })),
      previous: siblings[at - 1],
      next: siblings[at + 1],
      onOpen: openChild,
    } : null}
    labels={{ selectEpisode: 'Select episode', previousEpisode: 'Previous episode', nextEpisode: 'Next episode' }}
    palette={palette}
    onOpenSeason={() => onOpenItem?.({ identity: { mediaType: identity.libraryMediaType === 'anime' ? 'anime' : 'tv', detailType: 'season', source: identity.source, mediaId: identity.mediaId, seasonNumber: identity.seasonNumber } })}
  /> : null;
  const collectionAction = collectionAddress ? { label: 'Add to collection', onPress: () => openCopyDialog() } : null;
  // iOS puts the add action in the list as a row; web and Android keep the heading's + button.
  const addAsRow = Platform.OS === 'ios';
  const collectionSlot = isEpisode ? null : <DetailBlock grouped title="Collection" palette={palette}
      action={addAsRow ? null : collectionAction}>
      {collection.status === 'loading' ? <DetailLoading text="Loading" palette={palette} /> : null}
      {collection.status === 'error' ? <DetailEmpty text={collection.error} palette={palette} /> : null}
      {collection.status === 'ready' ? <DetailCollectionBlock counts={collection.counts}
        entries={collection.entries} empty="No collection data available" palette={palette}
        actionRow={addAsRow ? collectionAction : null} /> : null}
    </DetailBlock>;
  const notesSlot = tracking.notes.length ? <DetailNotesBlock title="Your Notes" notes={tracking.notes} editLabel="Edit notes"
    onEdit={tracking.notes.some(note => note.editable !== false) ? openNotes : undefined} palette={palette} /> : null;
  const savedEpisodes = isSeason && !episodes.rows.length && model.children?.episodes?.length > 0;
  const episodeError = episodes.error ? <View style={styles.errorRow}>
    <Text style={[styles.dialogText, { color: palette.danger }]}>{episodes.error}</Text>
    <Button label="Try again" tone="surface" onPress={() => loadEpisodes()} />
  </View> : null;
  const noticeSlot = <>
    {notice ? <Text accessibilityLiveRegion="polite" style={styles.notice}>{notice}</Text> : null}
    {savedEpisodes ? episodeError : null}
  </>;
  const historySlot = ['tv', 'season'].includes(identity.mediaType) && model.trackingEntries?.count > 1
    ? <DetailTrackingHistory entries={model.trackingEntries.entries.slice(1)} count={model.trackingEntries.count}
      hasMore={model.trackingEntries.hasMore} title="History" repeatsLabel="Repeats"
      onEdit={entry => openTrack(false, entry.identity)}
      onOpenHistory={() => { refreshStaleHistory(); setDialog({ ...NO_DIALOG, kind: 'history' }); }} palette={palette} /> : null;
  const sectionSlots = { collection: collectionSlot, notes: notesSlot, history: historySlot };
  const sectionsSlot = <>{collectionSlot}{notesSlot}{noticeSlot}</>;

  const sortedEpisodes = episodes.rows
    .map(row => ({ ...row, actions: isFlatAnime ? [{ key: 'track', label: 'Track Episode' }] : [
      row.canWatch ? { key: row.watched ? 'unwatch' : 'watch', label: row.watched ? 'Mark unwatched' : 'Mark watched' } : null,
      row.canCollect ? { key: 'collection', label: row.collected ? 'Collected' : 'Uncollected' } : null,
      row.canList ? { key: 'lists', label: 'Add to list' } : null,
      { key: 'history', label: 'View history' },
    ].filter(Boolean) }));
  // The web show page lists its seasons as titled poster cards, like its related grids.
  const seasonCards = model.usesSeasons ? (model.children?.seasons || []).map(season => ({
    key: season.key,
    title: season.number === 0 ? 'Specials' : `Season ${season.number}`,
    image: season.image?.src || '',
    date: season.dateLabel,
    card: season.card,
    identity: season.identity,
  })) : [];
  const seasonsSlot = seasonCards.length ? <WindowedRail title="Seasons" items={seasonCards}
    itemWidth={shelfWidth} palette={palette}
    renderItem={season => <MediaCard width={shelfWidth} palette={palette.mediaCard || palette}
      model={{ ...season.card, title: season.title, image: { src: season.image },
        lines: season.date ? [{ parts: [{ text: String(season.date).slice(0, 4) }] }] : [] }}
      onOpen={() => openChild(season)} onOpenLink={href => onOpenItem?.({ href })} />} /> : null;
  const issuesSlot = isComic && (issues.rows.length || issues.status === 'loading') ? <DetailIssueCards
    rows={issues.rows} total={issues.total} loading={issues.status === 'loading'} error={issues.error}
    layout={issues.layout} onLayout={layout => setIssues(current => ({ ...current, layout }))}
    onOpen={openChild} onTrack={issue => openTrack(false, issue.identity)}
    onLists={issue => openLists(issue.identity, issue.title)}
    onMore={() => loadMoreIssues(false)} palette={palette}
    sortOptions={issues.sorts} sort={issues.sort} direction={issues.direction} onSortChange={changeIssuesSort} />
    : null;
  const episodesSlot = (isFlatAnime || isSeason) && !savedEpisodes && (episodes.rows.length || episodes.error) ? <View style={styles.children}>
      {episodeError}
      <DetailEpisodeCards
        nativeAnime={isFlatAnime}
        loadMore={episodes.loadMore}
        onMore={() => loadEpisodes(true)}
        loadingMore={episodes.status === 'loading'}
        title="Episodes"
        count={episodes.total || sortedEpisodes.length}
        sortOptions={episodes.sorts} sort={episodes.sort} direction={episodes.direction} onSortChange={changeEpisodeSort}
        episodes={sortedEpisodes}
        labels={{ rate: 'Rate' }}
        palette={palette}
        renderRating={renderRating}
        onOpen={openChild}
        onAction={async (key, child) => {
          if (key === 'track') { openTrack(false, child.identity); return; }
          if (key === 'lists') { openLists(child.identity, child.title); return; }
          if (key === 'collection') { openCopyDialog(child.identity, child.title); return; }
          if (key === 'history') {
            setDialog({ ...NO_DIALOG, kind: 'history', target: child.identity });
            return;
          }
          if (!['watch', 'unwatch'].includes(key)) return;
          // The row shows watched or unwatched at once; a failed save puts it back.
          const watched = key === 'watch';
          const revert = patchEpisodes(rows => applyEpisodeWatched(rows, child.identity, watched),
            rows => rows.map(row => (row.key === child.key ? child : row)));
          await runOptimistic({
            write: () => (watched ? watchEpisode(child.identity) : unwatchEpisode(child.identity)),
            revert,
            scopes: RELOAD_SCOPES.episodeWatch,
            onError: cause => setEpisodes(current => ({ ...current, error: cause?.message || 'The episode could not be updated.' })),
          });
        }}
        onRate={rateEpisode} />
    </View> : null;

  const childSlots = { seasons: seasonsSlot, issues: issuesSlot, episodes: episodesSlot };
  const childrenSlot = seasonsSlot || issuesSlot || episodesSlot;

  const overlays = <>
    <TrackPresentation open={track.open} busy={track.busy} dirty={trackDirty} onClose={() => (trackClose.current || closeTrack)()}
      tabs={track.status === 'ready' ? track.tabs : []} activeTab={trackTab} onTabChange={setTrackTab}
      // New entry and Edit entry follow the web's add-versus-edit flow; a loading or failed form keeps "Tracking".
      title={track.status !== 'ready' ? 'Tracking' : track.tracked ? 'Edit Entry' : 'New Entry'}
      titleColor={formPalette.text} containerColor={themePalette.sidebar}>
      {({ railTabs }) => <View style={{ flex: 1 }}>
    <TrackDialog
      onShareLink={url => shareLink(url).catch(() => {})}
    onSearchPeople={searchPeople}
      grouped
      renderSelectPicker={renderSelectRowPicker}
      renderMonthYearWheels={renderMonthYearWheels}
      renderTimeWheels={renderTimeWheels}
      renderNumberWheel={renderNumberWheel}
      renderSheet={renderBrowseSheet}
      open={track.open}
      embedded
      // The web offers "Save as new entry" on a tracked entry where it offers a new entry at all.
      model={track.status === 'ready' && track.model ? { ...track.model, repeatIdentity: {
        ...(track.model.repeatIdentity || {}), canSaveAsNew: Boolean(track.tracked && offersNewEntry),
        saveAsNewLabel: 'Save as New Entry' } } : null}
      values={track.values}
      status={track.status}
      serverError={track.serverError}
      busy={track.busy}
      palette={formPalette}
      tabs={withIdentityFooter(track.tabs, { palette: formPalette, onChanged: async ({ artwork }) => {
        await retryTabs();
        reload(RELOAD_SCOPES.all, { artwork });
      } })}
      railTabs={railTabs}
      activeTab={trackTab}
      onTabChange={setTrackTab}
      onChange={(name, value) => setTrack(current => ({ ...current, values: { ...current.values, [name]: value } }))}
      onSubmit={submitTrack}
      onSaveAsNew={saveAsNewTrack}
      onDelete={track.tracked ? removeTrack : undefined}
      onClose={closeTrack}
      closeRef={trackClose}
      onDirtyChange={setTrackDirty}
      onRetry={() => openTrack(false, track.identity)}
      onRetryTabs={retryTabs}
      onTagToggle={toggleTrackTag}
      onTagCreate={createTrackTag}
      onArtworkSave={async imageUrl => {
        if (!track.identity || !imageUrl) return;
        await saveArtwork(track.identity, imageUrl);
        reload(RELOAD_SCOPES.all, { artwork: true });
      }}
      onMetadataSave={async values => {
        const metadataTab = (track.tabs || []).find(tab => tab.id === 'metadata');
        const itemId = metadataTab?.itemId;
        if (!itemId) throw new Error('This title cannot be edited yet.');
        await saveItemMetadata(itemId, values);
        await retryTabs();
        reload(RELOAD_SCOPES.all, { artwork: true });
      }}
      onDiscoverToggle={(itemId, hidden) => setDiscoverHidden(itemId, hidden)} />
    </View>}
    </TrackPresentation>
    <AdaptivePresentationSheet isPresented={dialog.kind === 'tags'} onDismiss={closeDialog}
      onClose={closeDialog} title="Tags" titleColor={formPalette.text} containerColor={themePalette.sidebar}>
    <View style={{ flex: 1, paddingHorizontal: 16 }}>
    <TagAssignmentDialog
      open={dialog.kind === 'tags'}
      embedded showClose={false}
      item={{ title, mediaType: itemTypeKey(identity?.mediaType, identity?.libraryMediaType) }}
      tags={dialog.kind === 'tags' ? dialog.data || [] : []}
      palette={formPalette}
      busy={dialog.busy}
      error={dialog.kind === 'tags' ? dialog.error : ''}
      onToggle={toggleDialogTag}
      onCreate={createDialogTag}
      onClose={closeDialog} />
    </View>
    </AdaptivePresentationSheet>
    <MediaCardActionHost open={dialog.kind === 'links'} action={{ title: 'Links' }} palette={formPalette} onClose={closeDialog}>
      {links.map(section => <View key={section.title} style={{ marginBottom: 16 }}>
        <Text style={{ color: formPalette.textMuted, fontSize: 12, fontWeight: '600', marginBottom: 8 }}>{section.title}</Text>
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
          {section.entries.filter(entry => entry.url).map(entry => <Pressable key={entry.url} accessibilityRole="link"
            onPress={() => { closeDialog(); onOpenExternal?.(entry.url); }}
            style={{ backgroundColor: palette.surfaceStrong, borderColor: palette.border, borderWidth: 1, borderRadius: 20, paddingHorizontal: 14, paddingVertical: 8 }}>
            <Text style={{ color: formPalette.text }}>{entry.label}</Text>
          </Pressable>)}
        </View>
      </View>)}
    </MediaCardActionHost>
    <AdaptivePresentationSheet isPresented={dialog.kind === 'lists'} onDismiss={closeDialog} onClose={closeDialog}
      title="Lists" titleColor={formPalette.text} containerColor={themePalette.sidebar}>
      {dialog.kind === 'lists' && dialog.data ? <ListsForm
        model={dialog.data.model}
        membership={dialog.data.membership}
        tag=""
        status={dialog.data.status}
        pending={dialog.data.pending}
        errors={dialog.data.errors}
        labels={listLabels}
        palette={formPalette}
        showHeader={false}
        embedded
        onTagChange={() => {}}
        onRetry={() => openLists(dialog.target || identity)}
        onCreate={async name => {
          await createListTransport().create({ name });
          await openLists(dialog.target || identity);
        }}
        onClose={closeDialog}
        onToggle={toggleListMembership} /> : null}
    </AdaptivePresentationSheet>
    {progress.data ? <ProgressDialog renderSheet={renderBrowseSheet}
      visible={progress.open}
      title={title}
      model={progress.data.model}
      labels={progress.data.model?.labels}
      palette={progressDetailPalette}
      cancelling={Boolean(progress.cancelling)}
      onCancelRewatch={cancelProgressRewatch}
      onClose={() => setProgress(current => ({ ...current, open: false }))}
      onOpenSeason={href => { setProgress(current => ({ ...current, open: false })); navigate?.('Detail', { href }); }}
      onOpenEpisode={href => { setProgress(current => ({ ...current, open: false })); navigate?.('Detail', { href }); }} /> : null}
    <AdaptivePresentationSheet isPresented={copy.open}
      onDismiss={() => setCopy(current => ({ ...current, open: false }))}
      onClose={() => setCopy(current => ({ ...current, open: false }))}
      title={copy.editingId ? `Edit ${copy.editingLabel || copy.title}` : copy.title} titleColor={formPalette.text} containerColor={themePalette.sidebar}>
    <CollectionCopyDialog
        renderSelectPicker={renderSelectRowPicker}
      embedded
      visible={copy.open}
      item={copy.open ? { title: copy.title, mediaType: copy.target?.mediaType, prefill: copy.barcode?.value } : null}
      context={copy.editingId ? undefined : copy.context}
      showExisting={collectionCopies.length > 0 && !copy.editingId}
      labels={{ existing: auditKind === 'seasons' && auditRows.length ? 'Seasons' : auditKind === 'episodes' && auditRows.length ? 'Episodes' : 'Collected items' }}
      copies={collectionCopies}
      copyLimit={5}
      editingId={copy.editingId}
      onEdit={editCollectionCopy}
      onRemove={removeCollectionCopy}
      onCover={entry => changeCopyCover(entry.coverPath)}
      wanted={wantedCopies}
      onAcquireWanted={wanted => changeWanted(() => acquireWantedCopy(wanted.id))}
      onCoverWanted={wanted => changeCopyCover(`/api/v1/collection/wanted/${wanted.id}/cover/`)}
      onRemoveWanted={removeWanted}
      fields={[...(copy.barcode && !copy.editingId ? [BARCODE_FIELD] : []), ...copyFieldsFor(copy.target?.mediaType, copy.gamePlatforms)]
        .filter(field => copy.editingKind !== 'season' || !['purchasePrice', 'purchaseLocation', 'collectedAt'].includes(field.name))
        // A whole show or season is saved per episode, which keeps no price or place (as on web).
        .filter(field => !['tv', 'season'].includes(copy.target?.mediaType) || !['purchasePrice', 'purchaseLocation'].includes(field.name))}
      values={copy.values}
      errors={copy.errors}
      palette={palette}
      canMutate
      busy={copy.busy}
      onClose={() => setCopy(current => ({ ...current, open: false }))}
      onChange={(name, value) => setCopy(current => ({
        ...current,
        values: { ...current.values, [name]: value },
        errors: { ...current.errors, [name]: '' },
      }))}
      onSave={saveCopy} />
    </AdaptivePresentationSheet>
    <MediaCardActionHost open={dialog.kind === 'more'} action={{ title }} palette={palette} onClose={closeDialog}>
      {moreItems.map(item => <Pressable key={item.key} accessibilityRole="button"
        onPress={() => { closeDialog(); item.onPress(); }} style={styles.moreRow}>
        <Icon spec={actionIcons[item.icon]} size={16} color={palette.textSecondary} />
        <Text style={[styles.dialogText, { color: palette.text }]}>{item.label}</Text>
      </Pressable>)}
    </MediaCardActionHost>
    <MediaCardActionHost open={dialog.kind === 'trackmenu'} action={{ title }} palette={palette} onClose={closeDialog}>
      {trackRest.map(item => <Pressable key={item.key} accessibilityRole="button"
        onPress={() => { closeDialog(); item.onPress(); }} style={styles.moreRow}>
        <Text style={[styles.dialogText, { color: palette.text }]}>{item.label}</Text>
      </Pressable>)}
    </MediaCardActionHost>
    <CoverDialog open={dialog.kind === 'cover'} load={loadCover} save={storeCover} palette={formPalette}
      onSaved={() => { closeDialog(); reload(RELOAD_SCOPES.all, { artwork: true }); }} onClose={closeDialog} />
    <CoverDialog open={dialog.kind === 'copycover'} load={loadOneCopyCover} save={storeOneCopyCover}
      remove={() => removeCopyCover(copyCoverPath)}
      labels={{ title: 'Volume cover', remove: 'Use default cover' }} palette={formPalette}
      onSaved={() => { closeCopyCover(); reload(RELOAD_SCOPES.all, { artwork: true }); }} onClose={closeCopyCover} />
    <EditionDialog open={dialog.kind === 'edition'} itemId={tracking.catalogItemId}
      onSaved={() => { closeDialog(); reload(RELOAD_SCOPES.all, { artwork: true }); }} onClose={closeDialog} />
    <NotesDialog open={dialog.kind === 'notes'} note={dialog.data} busy={dialog.busy}
      error={dialog.kind === 'notes' ? dialog.error : ''} onSave={saveNotes} onClose={closeDialog} />
    <PlaysDialog open={dialog.kind === 'history'} identity={dialog.target || identity} entries={dialog.target ? [] : tracking.history}
      onRemove={removePlay} onClose={closeDialog} />
    <RequestDialog open={dialog.kind === 'request'} identity={identity} plex={canPlex} seerr={canSeerr}
      onOpenUrl={url => { closeDialog(); onOpenExternal?.(url); }} onClose={closeDialog} />
  </>;

  return {
    enabled: true,
    headerReady: headerReadyKey === identityKey,
    pageType: isSeason ? 'tv' : isEpisode ? null : identity.mediaType,
    headerSlot,
    actionsSlot: <DetailActionBar primary={actions.primary} edit={actions.edit} quick={actions.quick} palette={palette} quickPalette={{ ...palette, accent: favoriteColor(palette) }} inlineAt={isEpisode ? 640 : 768} />,
    ratingInScoreRow: Boolean(ratingSlot),
    scoreSlot: chips.length || progressSlot || ratingSlot
      ? <DetailScoreRow chips={chips} graphs={visibleGraphs} onOpenLink={onOpenExternal}
        progressSlot={progressSlot} palette={palette} compact={isEpisode}>{ratingSlot}</DetailScoreRow> : null,
    sectionSlots,
    // A game's collected platform leads the Platforms row on the Details card.
    collectedPlatforms: identity.mediaType === 'game'
      ? [...new Set((collection.entries || []).map(entry => entry.resolution).filter(Boolean))] : [],
    childSlots,
    noticeSlot,
    sectionsSlot,
    childrenSlot,
    overlays,
    // The page payload's own Collection and notes sections give way to the editable ones.
    replacedSections: ['collection', 'notes'],
    replacesChildren: Boolean(childrenSlot),
  };
}

const styles = StyleSheet.create({
  children: { gap: spacing.sm },
  moreRow: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 12 },
  errorRow: { gap: spacing.sm },
  dialogText: { color: palette.textSecondary, fontSize: 14, lineHeight: 20 },
  dialogActions: { flexDirection: 'row', justifyContent: 'flex-end', gap: spacing.sm },
  historySheet: { paddingHorizontal: 16, paddingBottom: 32, gap: 24 },
  playMeta: { color: palette.textMuted, fontSize: 12 },
  notice: { color: palette.textMuted, fontSize: 13 },
});
