import React, { useEffect, useMemo, useState } from 'react';
import { useWindowDimensions } from 'react-native';
import { mountRoot } from '../settings/root';
import { actionIcons } from './actionIcons';
import { RowGroup, GroupedRow, GroupHeading } from './GroupedRows';
import { palette } from './mountCollectionCopyFields';
import { DetailGameGroups, DetailGenres, DetailMetadata, DetailStudios, DetailWatchProviders } from './DetailSecondary';
import { detailSecondaryModel, personalMediaRequest, videoGamePath, videoGameRequest } from './detailSecondaryModel';
import { createWebRequest } from './webRequest.web';
import { uiText } from './uiText';

// The legacy CSS hides promoted facts and the genre card once the hero carousel shows them.
const CAROUSEL_ACTIVE = '.detail-carousel-grid:has(#detail-carousel-wrap:not(:empty))';
function carouselActive() {
  try { return !!document.querySelector(CAROUSEL_ACTIVE); } catch { return false; }
}

function useCarouselActive() {
  const [active, setActive] = useState(carouselActive);
  useEffect(() => {
    const wrap = document.getElementById('detail-carousel-wrap');
    if (!wrap) return undefined;
    const observer = new MutationObserver(() => setActive(carouselActive()));
    observer.observe(wrap, { childList: true });
    return () => observer.disconnect();
  }, []);
  return active;
}

function openLink(href) {
  if (/^https?:\/\//i.test(href) && new URL(href).origin !== window.location.origin) window.open(href, '_blank', 'noopener');
  else window.location.assign(href);
}

async function searchVideoGames(query) {
  const response = await fetch(`/api/v1/library/bulk/video-game/?q=${encodeURIComponent(query)}`);
  if (!response.ok) throw new Error(uiText('Could not search for games.'));
  return response.json();
}

async function changeVideoGame(video, mode, choice) {
  const { method, body } = videoGameRequest(mode, choice);
  const csrf = document.querySelector('input[name=csrfmiddlewaretoken]')?.value
    || document.cookie.match(/csrftoken=([^;]+)/)?.[1] || '';
  const response = await fetch(videoGamePath(video), { method, headers: {
    'Content-Type': 'application/json', 'X-CSRFToken': csrf,
  }, body: body ? JSON.stringify(body) : undefined });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || uiText('Could not update the game.'));
  return data;
}

function personalAction(action, source, data) {
  const { path, options } = personalMediaRequest(action, source, data);
  const csrfToken = document.cookie.match(/csrftoken=([^;]+)/)?.[1] || '';
  return createWebRequest({ csrfToken })(path, options);
}

function Card({ props }) {
  const { width } = useWindowDimensions();
  const carousel = useCarouselActive();
  const model = useMemo(() => detailSecondaryModel(props.payload), [props.payload]);
  const titles = props.payload.titles || {};
  const wide = width >= 768;
  const promoted = carousel && width >= 600 && model.promoted?.length > 0;
  const common = { palette, variant: 'web', onOpenLink: openLink };
  const providers = model.watchProviderRegion !== 'UNSET' && Array.isArray(model.watchProviders)
    ? <DetailWatchProviders providers={model.watchProviders} region={model.watchProviderRegion}
      title={model.labels?.streaming} emptyLabel={model.labels?.noWatchProviders} palette={palette} variant="web" /> : null;
  switch (props.kind) {
    case 'heading':
      return <GroupHeading title={props.title} palette={palette} variant="web" />;
    // Phones show Streaming on its own, under the synopsis.
    case 'providers':
      return providers;
    case 'details':
      return <DetailMetadata facts={model.facts} title={model.labels?.details} emptyLabel={model.labels?.noDetails}
        promoted={promoted} collectedPlatforms={props.payload.collected_platforms || []} platformCounts={model.platformCounts}
        videoGame={model.videoGame} onVideoGameSearch={searchVideoGames} onVideoGameChange={changeVideoGame}
        relatedMedia={model.relatedMedia} onPersonalAction={personalAction} {...common}>{wide ? providers : null}</DetailMetadata>;
    case 'genres':
      // The genres move into the hero's tooltip when the carousel is active (wide, signed in).
      return carousel && wide && !model.publicView ? null : <DetailGenres genres={model.genres} title={titles.genres} {...common} />;
    case 'studios':
      return <DetailStudios studios={model.studios} title={titles.studios} {...common} />;
    case 'game_groups':
      return <DetailGameGroups franchises={model.franchises} collections={model.collections}
        franchiseTitle={model.labels?.franchises} collectionTitle={model.labels?.series || model.labels?.collections} {...common} />;
    case 'collection':
      return <RowGroup palette={palette} variant="web">
        {props.payload.collection_rows.map(row => <GroupedRow key={row.key} icon={row.key === 'seasons' ? actionIcons.fourSquare : actionIcons.list}
          label={row.label} value={row.value} palette={palette} singleLine />)}
        {props.payload.collection_rows.length ? null
          : <GroupedRow icon={actionIcons.info} label={props.payload.collection_empty} palette={palette} />}
      </RowGroup>;
    default:
      return null;
  }
}

// The Django wrapper's class hooks drive the legacy hiding rules, which the React card now owns.
const LEGACY_HOOKS = ['detail-sidebar-details', 'detail-sidebar-genres--in-tooltip'];

export function mountDetailSidebarCard(host, props) {
  const wrapper = host.parentElement;
  const hooks = LEGACY_HOOKS.filter(name => wrapper?.classList.contains(name));
  hooks.forEach(name => wrapper.classList.remove(name));
  // The replaced headings carried the gap between sidebar cards (mt-6).
  const spaced = ['genres', 'studios', 'game_groups', 'providers'].includes(props.kind);
  if (spaced) host.classList.add('detail-sidebar-card--spaced');
  const dispose = mountRoot(host, <Card props={props} />);
  return () => { dispose(); hooks.forEach(name => wrapper.classList.add(name)); if (spaced) host.classList.remove('detail-sidebar-card--spaced'); };
}
