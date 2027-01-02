import React, { useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { Image, Linking, useWindowDimensions } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { DetailView } from '../../../frontend/pages/DetailView';
import { libraryParamsForDetailUrl } from '../data/homeRowDestinationCore';
import { shelfCardWidth } from '../../../frontend/ui/HomeShelves';
import { detailSecondaryOrder } from '../../../frontend/ui/detailSecondaryModel';
import { useDeferredYoutubeWatch } from '../../../frontend/ui/useDeferredYoutubeWatch';
import WindowedRail from '../surfaces/WindowedRail';
import { useMobileGridLayout } from '../data/useMobileGridLayout';
import { useDevicePose } from '../data/useDevicePose';
import { Screen } from '../components/Screen';
import { createDetailModelForItem, loadDetailModel } from '../surfaces/DetailSlot';
import { identityFromDetailItem } from '../surfaces/detailIdentity.mjs';
import { applyViewerRating, createLatestGate, storedScore } from '../surfaces/detailActions.mjs';
import { useDetailFeatures } from '../surfaces/DetailFeatures';
import { setShellPageType, ShellLayoutContext } from '../surfaces/shellContext';
import { useScreenRevalidate } from '../navigation/ScreenLayer';
import { useScreenFocused } from '../../../frontend/ui/screenFocus';
import { horizontalContentPadding } from '../safeAreaSpacing.mjs';
import { getActiveAuthSession } from '../data/authSession';
import StatisticsMenu from '../surfaces/StatisticsMenu';
import { readRelatedTitlePreferences, writeRelatedTitlePreferences } from '../data/relatedTitlePreferences';
import { recommendationModeKey } from '../../../frontend/ui/recommendationSources';
import { changeVideoGame, loadCreditAge, personalAction, saveMetadataField, searchVideoGames, submitFloppyAction } from '../data/detailTransport';
import { episodeActionPath, mediaPath, resolveServerUrl } from '../data/detailTransportCore';
import { floppyActionKey } from '../../../frontend/ui/floppyIdentity';
import { FloppyIdentityControls } from '../../../frontend/ui/MetadataReview';
import { copyText } from '../../../frontend/ui/clipboard.native';
import { formatUserDate, formatUserDateTime } from '../data/userDate';
import { detailSeed } from '../data/detailSeed.mjs';
import { addLateArtwork, prepareDetailArtwork } from '../data/prepareDetailArtwork.mjs';
import { OPTIONAL_GRACE_MS } from '../data/settleWithin.mjs';
import { palette } from '../theme';

export default function DetailScreen({ params, onBack, navigate }) {
  const viewportWindow = useWindowDimensions();
  const mobileGridLayout = useMobileGridLayout();
  // The device pose (closed, open or partial; vertical or horizontal), for laying Media Details out per pose.
  const pose = useDevicePose();
  const insets = useSafeAreaInsets();
  const shellLayout = useContext(ShellLayoutContext);
  const heroViewport = { width: shellLayout?.width || viewportWindow.width - insets.left - insets.right,
    height: shellLayout?.height || viewportWindow.height - insets.top - insets.bottom,
    headerHeight: shellLayout?.headerHeight || 0, insets, pose,
    gutters: horizontalContentPadding(insets, 22) };
  const item = useMemo(
    () => params?.item || (params?.href ? { href: params.href } : null),
    [params?.item, params?.href],
  );
  // The tapped card names the page until the server answers.
  const known = useMemo(() => (params?.seed ? { ...item, ...params.seed } : item), [item, params?.seed]);
  const pendingModel = useMemo(() => {
    const identity = identityFromDetailItem(item);
    if (!identity?.mediaType || !identity.source || !identity.mediaId) return null;
    return { ...createDetailModelForItem(known),
      identity: { ...identity, mediaType: identity.detailType || identity.mediaType,
        ...(identity.detailType && identity.mediaType === 'anime' ? { libraryMediaType: 'anime' } : {}) },
      publicView: Boolean(identity.publicView || params?.publicView) };
  }, [item, known, params?.publicView]);
  const [model, setModel] = useState(() => createDetailModelForItem(known));
  const [loading, setLoading] = useState(Boolean(item));
  const [dataReady, setDataReady] = useState(false);
  const [error, setError] = useState('');
  const [loadFailed, setLoadFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [actionBusy, setActionBusy] = useState(false);
  // Orders page refreshes and on-screen changes: a refresh that started before
  // a newer tap is dropped, so a late answer never undoes what the viewer sees.
  const modelGate = useRef(null);
  if (!modelGate.current) modelGate.current = createLatestGate();
  // Related Titles display mode per media type (#2335), kept on this device
  // per account like the calendar filters.
  const relatedScope = useRef(null);
  const relatedModes = useRef({});
  const [relatedModesState, setRelatedModesState] = useState({});
  useEffect(() => {
    const session = getActiveAuthSession();
    const user = session?.user || {};
    relatedScope.current = user.id ?? user.pk ?? user.username ?? session?.serverUrl ?? 'device';
    let cancelled = false;
    readRelatedTitlePreferences(relatedScope.current).then(stored => {
      if (cancelled) return;
      const modes = stored?.modes && typeof stored.modes === 'object' ? stored.modes : {};
      relatedModes.current = modes;
      setRelatedModesState(modes);
    });
    return () => { cancelled = true; };
  }, []);
  // The loaded server identity is snake_case (media_type); the route's pending one is camelCase.
  const relatedModeKey = model?.identity?.mediaType || model?.identity?.media_type;
  const changeRelatedMode = useCallback((mediaType, value) => {
    if (!mediaType) return;
    const next = { ...relatedModes.current, [mediaType]: value };
    relatedModes.current = next;
    setRelatedModesState(next);
    writeRelatedTitlePreferences({ modes: next }, relatedScope.current);
  }, []);

  useEffect(() => {
    if (!item) {
      setLoading(false);
      setDataReady(false);
      setModel(createDetailModelForItem(null));
      return undefined;
    }
    let cancelled = false;
    setLoading(true);
    setDataReady(false);
    setLoadFailed(false);
    setError('');
    // Never leave another title's page up while this one loads.
    setModel(createDetailModelForItem(known));
    let earlyArtwork;
    loadDetailModel(item, {
      publicView: params?.publicView,
      // A slow game gallery joins the page when it arrives; it does not hold it.
      onLateArtwork: artwork => {
        if (!cancelled) setModel(current => ({ ...current, artwork: addLateArtwork(current.artwork, artwork) }));
      },
      onGallery: gallery => {
        if (cancelled) return;
        const backdrop = gallery?.hero?.url || gallery?.overview?.url || '';
        const logo = gallery?.overview?.logo_url || gallery?.hero?.logo_url || '';
        if (backdrop || logo) {
          earlyArtwork = { backdrop, logo, prepared: prepareDetailArtwork({ artwork: { backdrop, logo } }, Image, OPTIONAL_GRACE_MS) };
        }
      },
    }).then(async next => {
      if (cancelled) return;
      // Start the header requests while artwork is being prepared.
      setModel(next);
      setDataReady(true);
      const matchesEarly = earlyArtwork && earlyArtwork.backdrop === next.artwork?.backdrop
        && earlyArtwork.logo === (next.artwork?.logo || '');
      const earlyResult = matchesEarly ? await earlyArtwork.prepared : null;
      const prepared = earlyResult
        ? { ...next, artwork: { ...next.artwork, ...earlyResult.artwork } }
        : await prepareDetailArtwork(next, Image, OPTIONAL_GRACE_MS);
      if (cancelled) return;
      // Only the measured shapes: late artwork or a tap may have changed the page meanwhile.
      const { backdropAspect, logoAspect } = prepared.artwork || {};
      if (backdropAspect || logoAspect) {
        setModel(current => ({ ...current, artwork: { ...current.artwork, backdropAspect, logoAspect } }));
      }
      setLoading(false);
    }).catch(cause => {
      if (cancelled) return;
      setModel(createDetailModelForItem(known));
      setError(cause?.message || 'The detail could not be loaded from the server.');
      setLoadFailed(true);
      setLoading(false);
    });
    return () => { cancelled = true; };
  }, [item, known, attempt, params?.publicView]);

  // A write from one of the page's own controls refreshes the page payload in
  // place. The artwork on screen stays (actions do not change it) unless the
  // write changed it (`artwork: true`), so no gallery request or image swap.
  // The feature adapter reloads its own sections; this no longer bumps
  // `version`, which made every action load those sections twice.
  const refresh = useCallback((options = {}) => {
    if (!item) return Promise.resolve();
    const token = modelGate.current.begin();
    const keepArtwork = !options.artwork;
    return loadDetailModel(item, { publicView: params?.publicView, ...(keepArtwork ? { gallery: false } : {}) })
      .then(next => {
        if (!modelGate.current.isLatest(token)) return;
        setModel(current => (keepArtwork && current?.artwork
          ? { ...next, artwork: { ...next.artwork, ...current.artwork, gallery: next.artwork?.gallery || current.artwork.gallery } }
          : next));
      })
      .catch(cause => setError(cause?.message || 'The detail could not be loaded from the server.'));
  }, [item, params?.publicView]);
  // Back to a retained page refreshes it in place; a page that never loaded tries again.
  useScreenRevalidate(() => {
    if (loadFailed) setAttempt(value => value + 1);
    else if (!loading) refresh();
  });

  // Shows an action's result before the server answers. Returns a token; a
  // revert applies only while no newer change or refresh has started.
  const optimistic = useMemo(() => ({
    apply(change) {
      const token = modelGate.current.begin();
      setModel(current => change(current));
      return token;
    },
    revert(token, change) {
      if (!modelGate.current.isLatest(token)) return false;
      setModel(current => change(current));
      return true;
    },
  }), []);

  const wrapAction = action => ({
    ...action,
    onPress: async () => {
      if (actionBusy) return;
      setActionBusy(true);
      setError('');
      try {
        await action.onPress?.();
        const next = await loadDetailModel(item, { publicView: params?.publicView });
        setModel(next);
      } catch (cause) {
        setError(cause?.message || 'The action could not be completed.');
      } finally {
        setActionBusy(false);
      }
    },
  });
  const actionableModel = model?.actions ? {
    ...model,
    actions: {
      ...model.actions,
      primary: model.actions.primary ? wrapAction(model.actions.primary) : null,
      items: (model.actions.items || []).map(wrapAction),
    },
  } : model;

  async function loadMoreEpisodes() {
    const page = model?.children?.nextPage;
    if (!page) return;
    setActionBusy(true);
    setError('');
    try {
      const next = await loadDetailModel(item, { publicView: params?.publicView, episodePage: page });
      setModel(current => ({
        ...next,
        children: {
          ...next.children,
          episodes: [...(current?.children?.episodes || []), ...(next.children?.episodes || [])],
        },
      }));
    } catch (cause) {
      setError(cause?.message || 'The next episodes could not be loaded.');
    } finally {
      setActionBusy(false);
    }
  }

  async function changeChildSort(sort, direction) {
    setActionBusy(true);
    setError('');
    try {
      const next = await loadDetailModel(item, { publicView: params?.publicView, childSort: { sort, direction } });
      setModel(next);
    } catch (cause) {
      setError(cause?.message || 'The episodes could not be reordered.');
    } finally {
      setActionBusy(false);
    }
  }

  function openDetail(identity) {
    const target = identity?.identity || identity;
    const seed = target?.href ? detailSeed(identity, target.href) : null;
    if (target?.href) navigate?.('Detail', { href: target.href, ...(seed ? { seed } : {}) });
    else if (target) navigate?.('Detail', { item: { identity: target } });
  }

  function openExternal(url) {
    if (!url) return;
    Linking.openURL(resolveServerUrl(url, getActiveAuthSession()?.serverUrl)).catch(() => {});
  }

  // Library links, such as a genre, stay in the app.
  function openMetadata(url) {
    const target = libraryParamsForDetailUrl(url);
    if (target) navigate?.('Library', target);
    else openExternal(url);
  }

  function openVideo(video) {
    const key = video?.key || video?.id;
    if (key) openExternal(`https://www.youtube.com/watch?v=${encodeURIComponent(key)}`);
  }

  async function rateRelatedItem(card, score) {
    const identity = card?.identity;
    const request = getActiveAuthSession()?.request;
    if (!identity?.mediaType || !identity?.source || !identity?.mediaId || !request) return;
    await request(`${mediaPath(identity)}/`, { method: 'PATCH', json: { score } });
    refresh();
  }

  async function runChildAction(key, child) {
    const identity = child?.identity;
    const request = getActiveAuthSession()?.request;
    if (!identity?.mediaId || !identity?.source || identity.seasonNumber == null
      || identity.episodeNumber == null || !request) return;
    setActionBusy(true);
    setError('');
    try {
      await request(episodeActionPath(identity, 'watch'), { method: key === 'unwatch' ? 'DELETE' : 'POST' });
      refresh();
    } catch (cause) {
      setError(cause?.message || 'The episode action could not be completed.');
    } finally {
      setActionBusy(false);
    }
  }

  async function rateChild(child, score) {
    const identity = child?.identity;
    const request = getActiveAuthSession()?.request;
    if (!identity?.mediaId || !identity?.source || identity.seasonNumber == null
      || identity.episodeNumber == null || !request) return;
    setActionBusy(true);
    setError('');
    try {
      await request(episodeActionPath(identity, 'score'), {
        method: 'PATCH', json: { score: storedScore(score, child.scaleMax) },
      });
      refresh();
    } catch (cause) {
      setError(cause?.message || 'The episode rating could not be saved.');
    } finally {
      setActionBusy(false);
    }
  }

  async function rateMain(score) {
    const request = getActiveAuthSession()?.request;
    const identity = model?.identity;
    if (!identity?.media_type || !identity?.source || !identity?.media_id || !request) return;
    const parentType = identity.parent_media_type || identity.media_type;
    const target = {
      mediaType: identity.media_type,
      source: identity.source,
      mediaId: identity.media_id,
      seasonNumber: identity.season_number,
      episodeNumber: identity.episode_number,
    };
    const path = identity.media_type === 'episode'
      ? episodeActionPath(target, 'score')
      : identity.media_type === 'season'
        ? `/api/v1/media/${encodeURIComponent(parentType)}/${encodeURIComponent(identity.source)}/${encodeURIComponent(identity.media_id)}/${encodeURIComponent(identity.season_number)}/`
        : `${mediaPath({ ...target, mediaType: parentType })}/`;
    const previous = model.viewerRating?.value ?? null;
    setError('');
    // The rating shows at once; a failed save puts the previous one back.
    const token = optimistic.apply(current => applyViewerRating(current, score));
    try {
      await request(path, {
        method: 'PATCH', json: { score: storedScore(score, model.viewerRating?.scaleMax) },
      });
      refresh();
    } catch (cause) {
      if (!optimistic.revert(token, current => applyViewerRating(current, previous))) refresh();
      setError(cause?.message || 'The rating could not be saved.');
    }
  }

  // A season page's title is the show's name and opens the show, like the web title link.
  const seasonIdentity = model?.identity?.media_type === 'season' ? model.identity : null;
  const showIdentity = seasonIdentity?.source && seasonIdentity?.media_id ? {
    mediaType: seasonIdentity.parent_media_type || 'tv',
    source: seasonIdentity.source,
    mediaId: seasonIdentity.media_id,
  } : null;

  const features = useDetailFeatures({
    // Native starts read-only header requests from the navigation identity;
    // web receives the same information in its server-rendered response.
    model: dataReady ? model : (pendingModel || model),
    ready: Boolean(item) && !loadFailed,
    dataReady,
    refresh,
    optimistic,
    navigate,
    onOpenItem: openDetail,
    onOpenExternal: openExternal,
    shelfWidth: shelfCardWidth(viewportWindow.width, mobileGridLayout),
  });

  // The header search follows the page like the web header: a film page searches Movies.
  const pageType = features.enabled ? features.pageType : null;
  const focused = useScreenFocused();
  useEffect(() => {
    if (!focused) return undefined;
    setShellPageType(pageType);
    return () => setShellPageType(null);
  }, [pageType, focused]);

  const children = actionableModel?.children;
  const hasChildren = Boolean(children?.seasons?.length || children?.episodes?.length || children?.issues?.length);
  const showTime = detailSecondaryOrder(model.secondary?.layout, ['game_lengths'], 'content').length > 0;
  const youtubeWatchPath = !loading && dataReady && showTime ? model.youtubeWatchPath : null;
  const youtubeWatch = useDeferredYoutubeWatch(youtubeWatchPath, getActiveAuthSession()?.request);
  const viewModel = {
    ...actionableModel,
    secondary: youtubeWatchPath ? { ...actionableModel.secondary, youtubeWatch } : actionableModel.secondary,
    // A film has no seasons, episodes or issues: the web page shows no such section.
    children: hasChildren && !features.replacesChildren ? {
      ...children,
      // A season page switches season from its title, like the web; it does not list them again.
      seasons: model?.identity?.media_type === 'season' ? [] : children.seasons,
      episodes: (children.episodes || []).map(episode => ({
        ...episode, dateLabel: formatUserDate(episode.dateLabel) || episode.dateLabel,
      })),
    } : null,
    // The score row already shows each stored source: keep the viewer's score and the tag chips.
    scoreChips: features.scoreSlot
      ? (actionableModel.scoreChips || []).filter(chip => chip.kind === 'viewer' || chip.text)
      : actionableModel.scoreChips,
    sections: features.enabled
      ? (actionableModel.sections || []).filter(section => !features.replacedSections.includes(section.id))
      : actionableModel.sections,
  };

  function openPerson(person) {
    navigate?.('People', {
      identity: { kind: 'person', source: model?.identity?.source, personId: person.person_id },
    });
  }

  function openStudio(studio) {
    navigate?.('People', {
      identity: { kind: 'studio', source: studio.source || model?.identity?.source, studioId: studio.studio_id },
    });
  }

  function openGameGroup(group) {
    navigate?.('People', {
      identity: { kind: group.kind, source: group.source, groupId: group.id },
    });
  }

  const canonicalUrl = model?.floppy?.canonical_url;
  const serverUrl = getActiveAuthSession()?.serverUrl;
  return <Screen onBack={onBack} chrome={false} artworkBleed
    contentStyle={{ paddingTop: heroViewport.headerHeight }}>
    <DetailView
      model={viewModel}
      heroViewport={heroViewport}
      shelfCardWidth={shelfCardWidth(viewportWindow.width, mobileGridLayout)}
      railComponent={WindowedRail}
      labels={model.labels}
      renderSynopsis={model.synopsis?.intentionallyBlank ? () => null : undefined}
      palette={palette}
      loading={loading}
      error={error}
      hideContent={loadFailed}
      onRetry={item ? () => setAttempt(value => value + 1) : undefined}
      onOpenItem={openDetail}
      onVideoGameSearch={searchVideoGames}
      onVideoGameChange={changeVideoGame}
      onPersonalAction={personalAction}
      onOpenTitle={showIdentity ? () => openDetail(showIdentity) : undefined}
      onOpenExternal={openExternal}
      onOpenMetadata={openMetadata}
      onOpenVideo={openVideo}
      onLoadMore={loadMoreEpisodes}
      onChildSortChange={changeChildSort}
      onChildAction={runChildAction}
      onRate={rateRelatedItem}
      relatedMenu={StatisticsMenu}
      relatedMode={relatedModesState[relatedModeKey] || 'all'}
      onRelatedModeChange={value => changeRelatedMode(relatedModeKey, value)}
      recommendationSource={relatedModesState[recommendationModeKey(relatedModeKey)]}
      onRecommendationSourceChange={value => changeRelatedMode(recommendationModeKey(relatedModeKey), value)}
      onRateChild={rateChild}
      onRateMain={rateMain}
      onOpenPerson={model?.identity?.source ? openPerson : undefined}
      onLoadCreditAge={loadCreditAge}
      onOpenStudio={openStudio}
      onOpenGameGroup={openGameGroup}
      actionsSlot={features.actionsSlot}
      scoreSlot={features.headerSlot || features.scoreSlot || model?.floppy?.metadata_archived
        ? <>{features.headerSlot}{features.scoreSlot}{model?.floppy?.metadata_archived ? <FloppyIdentityControls
          key={model.floppy.floppy_id}
          // Only an archived record, which has no Track sheet, shows these on the page.
          // Expo opens typed identities directly. Legacy bookmark choices belong to the web route.
          model={{ ...model.floppy,
            canonical_url: resolveServerUrl(canonicalUrl, serverUrl),
            watches: model.floppy.metadata_archived ? model.floppy.watches?.map(watch => ({
              ...watch, date_label: formatUserDateTime(watch.played_at),
            })) : undefined,
          }}
          palette={palette} onCopy={copyText}
          onSaveField={async (field, value) => {
            await saveMetadataField(model.floppy.metadata_field_url_template, field, value);
            await refresh({ artwork: ['poster', 'backdrop', 'logo', 'episode_thumbnail'].includes(field) });
          }}
          onAction={async (command, payload) => {
            await submitFloppyAction(model.floppy.identity_actions[floppyActionKey(command, payload)], payload);
            await refresh();
          }} /> : null}</> : null}
      sectionSlots={features.sectionSlots}
      collectedPlatforms={features.collectedPlatforms}
      childSlots={features.childSlots}
      noticeSlot={features.noticeSlot}
      ratingInScoreRow={features.ratingInScoreRow}
      sectionsSlot={features.sectionsSlot}
      childrenSlot={features.childrenSlot}
    >{features.overlays}</DetailView>
  </Screen>;
}
