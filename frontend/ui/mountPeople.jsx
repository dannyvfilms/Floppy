import React, { useEffect, useState } from 'react';
import { mountRoot } from '../settings/root';
import { PeopleView } from '../pages/PeopleView';
import { PeopleSearchView } from '../pages/PeopleSearchView';
import { AdvancedDiscoverView } from '../pages/AdvancedDiscoverView';
import { ListPeople } from './ListPeople';
import { personCardModel } from './cardModels';
import { MediaCard } from './MediaCard.web';
import { shelfCardWidth } from './HomeShelves';
import { rootStyle } from './rootStyle.web';
import { createWebRequest } from './webRequest.web';
import { useDeferredYoutubeWatch } from './useDeferredYoutubeWatch';
import { TagAssignmentDialog } from './TagManagement';
import { FilterBar } from './FilterBar';
import { applyGameGroupFilterIntent, gameGroupHref } from './gameGroupFilters';
import { createPersonTagActions, createPersonTagStore } from './personTagsCore';
import { usePersonTags } from './usePersonTags';
import { videoGamePath, videoGameRequest } from './detailSecondaryModel';
import { PersonalMediaList } from './People';
import { themePalette } from './themePalette';

const request = createWebRequest();

// The talent poller swaps the hero out of band, which mounts a fresh island.
// The tag store lives outside it, so an open tag sheet, a write in flight and
// the latest membership survive the swap instead of being rebuilt stale.
const personTagStores = new Map();

function personTagStore(props) {
  const info = props.personTags;
  if (!info) return null;
  const key = `${props.person?.sourceUrl || props.person?.name}|${info.urls.favorite}`;
  let entry = personTagStores.get(key);
  if (!entry) {
    const [, source, personId] = info.urls.favorite.match(/people\/([^/]+)\/([^/]+)\/favorite/) || [];
    entry = createPersonTagStore(info, createPersonTagActions(
      createWebRequest({ csrfToken: csrfFromCookie() }),
      { source: decodeURIComponent(source), personId: decodeURIComponent(personId) },
    ));
    personTagStores.set(key, entry);
  }
  return entry;
}

function csrfFromCookie() {
  const match = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : '';
}

function rejectVideoGame(video, mode) {
  return createWebRequest({ csrfToken: csrfFromCookie() })(videoGamePath(video), videoGameRequest(mode));
}

const canvas = document.createElement('canvas');
canvas.width = canvas.height = 1;
const ctx = canvas.getContext('2d');

function resolveColor(value, fallback) {
  if (!value) return fallback;
  if (/^(?:#|rgba?\()/i.test(value.trim())) return value.trim();
  if (!ctx) return fallback;
  ctx.clearRect(0, 0, 1, 1);
  ctx.fillStyle = fallback;
  ctx.fillStyle = value;
  ctx.fillRect(0, 0, 1, 1);
  const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
  return `rgba(${r}, ${g}, ${b}, ${a / 255})`;
}

function readPalette() {
  const css = rootStyle();
  const token = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  const color = (name, fallback) => resolveColor(token(name, fallback), fallback);
  return {
    background: color('--color-page-bg', '#18181b'),
    surface: color('--color-surface', '#27272a'),
    surfaceStrong: color('--color-surface-strong', '#3f3f46'),
    surfaceMuted: color('--color-surface-muted', '#52525b'),
    border: color('--color-surface-border', '#3f3f46'),
    text: color('--color-text', '#fafafa'),
    textSecondary: color('--color-text-secondary', '#d4d4d8'),
    textMuted: color('--color-text-muted', '#a1a1aa'),
    accent: color('--color-accent', '#6366f1'),
    accentStrong: color('--color-accent-strong', '#4f46e5'),
    accentContrast: '#ffffff',
    link: color('--color-link', '#818cf8'),
    star: '#facc15',
    favorite: color('--color-favorite', '#fb7185'),
    danger: color('--color-danger', '#ef4444'),
    placeholder: color('--color-surface-strong', '#3f3f46'),
    chipBackground: 'rgba(24, 24, 27, 0.92)',
    chipText: '#ffffff',
    radius: 8,
    radiusSmall: 6,
  };
}

const personActionPalette = {
  radius: 6,
  primary: {
    background: 'var(--color-amber-600)',
    pressed: 'var(--color-amber-700)',
    hovered: 'var(--color-amber-700)',
    text: '#ffffff',
    border: 'transparent',
  },
};

function openExternal(url) {
  if (url) window.open(url, '_blank', 'noopener,noreferrer');
}

function openInternal(url) {
  if (url) window.location.assign(url);
}

function readCollapsed(key) {
  if (!key) return false;
  try {
    return window.localStorage.getItem(key) === 'false';
  } catch (_) {
    return false;
  }
}


function CastRail({ props, palette }) {
  const [collapsed, setCollapsed] = useState(() => readCollapsed(props.collapseKey));
  const [width, setWidth] = useState(() => shelfCardWidth(window.innerWidth, document.body.dataset.mobileGrid));
  useEffect(() => {
    const update = () => setWidth(shelfCardWidth(window.innerWidth, document.body.dataset.mobileGrid));
    window.addEventListener('resize', update);
    const observer = new MutationObserver(update);
    observer.observe(document.body, { attributes: true, attributeFilter: ['data-mobile-grid'] });
    return () => { window.removeEventListener('resize', update); observer.disconnect(); };
  }, []);
  useEffect(() => {
    if (!props.collapseKey) return;
    try {
      window.localStorage.setItem(props.collapseKey, collapsed ? 'false' : 'true');
    } catch (_) {}
  }, [props.collapseKey, collapsed]);
  const viewAll = props.viewAll ? {
    label: props.viewAll.label,
    onPress: () => openInternal(props.viewAll.href),
  } : undefined;
  return <PeopleView
    part="cast"
    items={props.items}
    title={props.title}
    labels={props.labels}
    palette={palette}
    web
    castWidth={width}
    renderPersonCard={person => <MediaCard variant="grid" model={personCardModel(person)} />}
    viewAll={viewAll}
    collapsible={Boolean(props.collapseKey)}
    collapsed={props.collapseKey ? collapsed : undefined}
    onCollapsedChange={props.collapseKey ? setCollapsed : undefined}
    onOpenPerson={entry => openInternal(entry.href)} />;
}

function Adapter({ props }) {
  const [palette, setPalette] = useState(readPalette);
  const [advancedProps, setAdvancedProps] = useState(props);
  const youtubeWatch = useDeferredYoutubeWatch(props.youtubeWatchUrl, request);

  useEffect(() => {
    const update = () => setPalette(readPalette());
    const observer = new MutationObserver(update);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'style'] });
    const scheme = window.matchMedia('(prefers-color-scheme: dark)');
    scheme.addEventListener('change', update);
    return () => {
      observer.disconnect();
      scheme.removeEventListener('change', update);
    };
  }, []);

  if (props.kind === 'listPeople') {
    return <ListPeople
      people={props.people}
      title={props.title}
      palette={palette}
      onOpen={person => window.location.assign(person.url)} />;
  }

  if (props.kind === 'advanced-discover') {
    return <AdvancedDiscoverView props={advancedProps} palette={palette} onOpenTitle={openInternal} onOpenSource={openExternal}
      onSearchPeople={async query => { const result = await request(props.searchUrl, { query: { action: 'people', q: query, type: advancedProps.mediaType } }); return result.people || []; }}
      onSearch={async filters => { const query = new URLSearchParams(); query.set('format', 'json'); query.set('search', '1');
        query.set('type', filters.type); query.set('person_role', filters.personRole); query.set('person_logic', filters.personLogic);
        query.set('certification_country', filters.certificationCountry); query.set('sort', filters.sort); query.set('adult_mode', filters.adultMode);
        query.set('include_video', String(filters.includeVideo)); query.set('include_null_first_air_dates', String(filters.includeNullFirstAirDates)); query.set('page', String(filters.page));
        filters.people.forEach(person => { query.append('person', person.person_id); query.set(`person_name_${person.person_id}`, person.name); });
        filters.certifications.forEach(value => query.append('certification', value));
        try {
          const result = await request(`${props.searchUrl}?${query.toString()}`);
          setAdvancedProps(current => ({ ...current, ...result }));
        } catch {
          setAdvancedProps(current => ({ ...current, error: 'TMDB discovery is unavailable right now. Please try again.', results: [], searched: true }));
        }
      }} />;
  }

  if (props.kind === 'search') {
    return <PeopleSearchView
      {...props}
      palette={{
        text: palette.text,
        secondary: palette.textSecondary,
        muted: palette.textMuted,
        surface: palette.surface,
        border: palette.border,
        accent: palette.accent,
      }}
      onSearch={async query => {
        const result = await request('/api/v1/people/search/', { query: { query } });
        return result.people || [];
      }}
      onOpenPerson={person => openInternal(person.href)}
      onOpenSource={openExternal} />;
  }

  if (props.kind === 'cast') {
    return <CastRail props={props} palette={palette} />;
  }

  if (props.kind === 'extras') {
    return <PeopleView
      part="extras"
      variant="web"
      gameLengths={props.gameLengths}
      youtubeWatch={youtubeWatch}
      playedLabel={props.playedLabel}
      labels={props.labels}
      palette={palette}
      onOpenVideo={item => openInternal(item.href)} onRejectVideo={rejectVideoGame}
      onOpenSource={openExternal} />;
  }

  if (props.kind === 'game_group') {
    return <GameGroupHero props={props} palette={palette} />;
  }

  if (props.kind === 'studio') {
    return <PeopleView
      part="hero"
      kind="studio"
      studio={props.studio}
      counts={props.counts}
      labels={props.labels}
      palette={palette}
      headingLevel={props.headingLevel}
      sourcePlacement={props.sourcePlacement}
      showBiography={props.showBiography}
      hideArtwork={props.hideArtwork}
      notice={props.notice}
      onOpenWebsite={openExternal} />;
  }

  return <PersonIntroWithTags props={props} palette={palette} />;
}

function GameGroupHero({ props, palette }) {
  const [filters, setFilters] = useState(() => props.filterBar?.filters || null);
  useEffect(() => {
    if (props.filterBar?.filters) setFilters(props.filterBar.filters);
  }, [props.filterBar]);
  const change = intent => {
    const next = applyGameGroupFilterIntent(filters, intent);
    setFilters(next);
    const href = gameGroupHref(props.baseUrl, next);
    if (href) window.location.assign(href);
  };
  const toolbar = props.filterBar && filters ? <FilterBar variant="toolbar" showClear={false}
    filters={filters} options={props.filterBar.options} labels={props.filterBar.labels}
    palette={palette} onChange={change} /> : undefined;
  return <PeopleView
    part="hero"
    kind="studio"
    studio={props.studio}
    counts={props.counts}
    labels={props.labels}
    palette={palette}
    headingLevel={props.headingLevel}
    sourcePlacement={props.sourcePlacement}
    showBiography={props.showBiography}
    hideArtwork={props.hideArtwork}
    notice={props.notice}
    toolbar={toolbar}
    onOpenWebsite={openExternal} />;
}

function PersonIntroWithTags({ props, palette }) {
  const store = personTagStore(props);
  // A fresh server render carries the same rows; take it outside render.
  useEffect(() => { store?.replaceFromServer(props.personTags); }, [store, props.personTags]);
  const tagState = usePersonTags(store || emptyStore);
  const tags = store ? tagState : null;
  return <>
    <PeopleView
    part="hero"
    variant="web"
    kind="person"
    person={props.person}
    counts={props.counts}
    labels={props.labels}
    palette={palette}
    headingLevel={props.headingLevel}
    showBiography={props.showBiography}
    canViewHistory={props.canViewHistory}
    actionPalette={personActionPalette}
    onOpenSource={openExternal}
    onViewHistory={props.historyUrl ? () => window.location.assign(props.historyUrl) : undefined}
    onAddToLists={props.listsModal
      ? () => window.dispatchEvent(new CustomEvent('floppy-open-modal', { detail: props.listsModal }))
      : undefined}
    personTags={tags}
    onToggleFavorite={store ? favorited => store.setFavorite(favorited) : undefined}
    onOpenTags={store ? () => store.open() : undefined}
    onOpenTag={entry => openInternal(`/tags/${entry.tagId}/people`)} />
    {store ? <TagAssignmentDialog
      open={tagState.open}
      target="person"
      variant="web"
      item={{ title: props.personTags.title }}
      tags={tagState.tags}
      palette={tagPalette}
      busy={tagState.busy}
      error={tagState.error}
      onToggle={tag => store.setTag(tag)}
      onCreate={name => { store.createTag(name); return true; }}
      onDelete={tag => store.deleteTag(tag)}
      onClose={() => store.close()} /> : null}
  </>;
}

// getState must return the same object every time, or the screen re-renders forever.
const NO_TAGS = {};
const emptyStore = { subscribe: () => () => {}, getState: () => NO_TAGS };
const tagPalette = themePalette([
  'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted', 'accent',
  'danger', 'success', 'overlay',
]);

export function mountPeople(host, props) {
  if (Array.isArray(props)) return mountRoot(host, <PersonalMediaList items={props} palette={readPalette()}
    variant="web" onOpen={item => window.location.assign(item.href)} />);
  return mountRoot(host, <Adapter props={props} />);
}
