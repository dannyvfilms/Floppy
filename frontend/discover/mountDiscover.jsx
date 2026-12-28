import { useMobileGridLayout, useShelfCardWidth } from '../ui/shelfWidth.web';
import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { View } from 'react-native';
import { mountRoot } from '../settings/root';
import { DiscoverView } from '../pages/DiscoverView';
import { useDiscoverPage } from '../pages/useDiscoverPage';
import { createWebRequest } from '../ui/webRequest.web';
import { ShelfSkeleton } from '../ui/HomeShelves';
import { Icon } from '../ui/Icon';
import { RatingStarIcon } from '../ui/RatingStarIcon.web';
import { RatingStars } from '../ui/RatingStars';
import { DiscoverPreview, DiscoverToast } from './DiscoverScreen';
import { themePalette } from '../ui/themePalette';

const palette = themePalette([
  'text', 'textSecondary', 'textMuted', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'accent', 'accentText',
  'warning', 'success', 'danger', 'focus', 'link', 'arrow:textSecondary', 'arrowDisabled:surfaceMuted',
  'loading:accent', 'star:warning',
]);

function navigate(href) {
  if (href) window.location.assign(href);
}

function renderActionIcon(action) {
  return action?.icon ? <Icon spec={action.icon} /> : null;
}

function renderRating({ value, label, scaleMax, palette: ratingPalette, onSelect }) {
  return <RatingStars scaleMax={scaleMax} value={value} label={label}
    onSelect={onSelect} palette={ratingPalette} renderStar={lit => RatingStarIcon(lit)} />;
}

function openAction(action) {
  if (action?.kind === 'modal') window.dispatchEvent(new CustomEvent('floppy-open-modal', { detail: action }));
  else if (action?.kind === 'link') navigate(action.href);
}

function rate(model, score) {
  const rating = model?.rating;
  if (!rating?.rateUrl) return;
  window.htmx?.ajax('POST', rating.rateUrl, {
    swap: 'none',
    headers: { 'X-CSRFToken': model.csrfToken || '' },
    values: { score: score ?? rating.value, toggle: true },
  });
}

const cardProps = { palette, onOpenCard: navigate, onOpenLink: navigate, onRate: rate, renderRating, renderActionIcon };

// The page's cards are the server's media cards (track popup, lists, links), so
// it reads the page views as JSON rather than the plainer API the app uses.
function createPageTransport({ urls, csrfToken, labels }) {
  const request = createWebRequest({ csrfToken });
  const query = ({ mediaType, showMore }) => ({ media_type: mediaType, show_more: showMore ? '1' : '0' });

  async function post(url, values) {
    const response = await fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { Accept: 'application/json', 'X-CSRFToken': csrfToken },
      body: new URLSearchParams(values),
    });
    const answer = await response.json().catch(() => null);
    if (!response.ok || !answer) throw new Error(answer?.detail || labels.actionFailed);
    return answer;
  }

  return {
    // A failed request's own text is not for people; the page says it could not load.
    load: tab => request(urls.rows, { query: query(tab) }).then(answer => answer.page, () => { throw new Error(labels.error); }),
    status: tab => request('/api/v1/discover/status/', { query: query(tab) }).then(answer => ({ refreshing: !!answer.is_refreshing })),
    refresh: tab => post(urls.refresh, query(tab)),
    async action(values) {
      const { page, feedback } = await post(urls.action, values);
      return {
        page,
        message: feedback?.message,
        undo: feedback?.undo_token
          ? () => post(urls.action, { ...values, action: 'undo', undo_token: feedback.undo_token })
          : null,
      };
    },
  };
}

// controls.css fades the sides marked as holding more chips.
function ChipFrame({ children }) {
  const [more, setMore] = useState({ start: false, end: false });
  const mark = useCallback(next => setMore(current => (current.start === next.start && current.end === next.end ? current : next)), []);
  return <View dataSet={{ chipFrame: '', moreStart: more.start ? '' : undefined, moreEnd: more.end ? '' : undefined }}>
    {children(mark)}
  </View>;
}

// Next season's anime is a server-rendered row of server media cards. It comes
// from MyAnimeList, so it loads after the page; without it the space closes.
function SeasonRow({ url }) {
  const host = useRef(null);
  const itemWidth = useShelfCardWidth();
  const [state, setState] = useState('loading');
  useLayoutEffect(() => {
    let current = true;
    const target = host.current;
    const finish = () => { if (current) setState(target.childElementCount ? 'ready' : 'none'); };
    if (window.htmx) window.htmx.ajax('GET', url, { target, swap: 'innerHTML' }).then(finish, finish);
    else setState('none');
    return () => {
      current = false;
      // React does not tell htmx, whose cleanup also unmounts the row inside.
      document.dispatchEvent(new CustomEvent('htmx:beforeCleanupElement', { detail: { elt: target } }));
    };
  }, [url]);
  return <View style={state === 'none' ? { display: 'none' } : undefined}>
    {state === 'loading' ? <ShelfSkeleton palette={palette} itemWidth={itemWidth} /> : null}
    <View ref={host} dataSet={{ discoverLead: '' }} />
  </View>;
}

function DiscoverPage({ host, props }) {
  const labels = props.labels;
  const itemWidth = useShelfCardWidth();
  const mobileGridLayout = useMobileGridLayout();
  const [transport] = useState(() => createPageTransport(props));
  const { page, act, reload, showToast, toastProps, viewProps } = useDiscoverPage({ transport, initial: props, labels });
  const { selectedMediaType, showMore } = viewProps;

  useEffect(() => {
    const search = new URLSearchParams({ media_type: selectedMediaType, show_more: showMore ? '1' : '0' });
    window.history.replaceState(window.history.state, '', `${window.location.pathname}?${search}`);
  }, [selectedMediaType, showMore]);

  // The page's entrance fade is off only while loaded artwork is on it
  // (input.css), so replacing the shelves would replay it.
  const first = useRef(page);
  useEffect(() => {
    if (page !== first.current) host.closest('main > .container')?.style.setProperty('animation', 'none');
  }, [host, page]);

  // The track popup can hide or show a title; it announces the result.
  const announced = useRef(null);
  announced.current = detail => {
    showToast(detail?.message || '');
    reload();
  };
  useEffect(() => {
    const listen = event => announced.current(event.detail);
    document.body.addEventListener('discoverActionComplete', listen);
    return () => document.body.removeEventListener('discoverActionComplete', listen);
  }, []);

  return <DiscoverView {...viewProps} {...cardProps} labels={labels} itemWidth={itemWidth}
    mobileGridLayout={mobileGridLayout} initialGridWidth={host.clientWidth || 0} chipFrame={ChipFrame}
    lead={page.seasonRowUrl ? <SeasonRow url={page.seasonRowUrl} /> : null}
    onAction={(_model, action) => (action?.kind === 'post' ? act(() => transport.action(action.vals)) : openAction(action))}>
    <View style={toastFrame}>
      <View style={toastBox}><DiscoverToast {...toastProps} labels={labels} palette={palette} /></View>
    </View>
  </DiscoverView>;
}

const toastFrame = {
  position: 'fixed', top: 96, left: 'var(--rail-left, 0px)', right: 'var(--rail-right, 0px)', zIndex: 50,
  paddingHorizontal: 16, alignItems: 'center', pointerEvents: 'box-none',
};
const toastBox = { width: '100%', maxWidth: 576 };

export function mountDiscoverPage(host, props) {
  return mountRoot(host, <DiscoverPage host={host} props={props} />);
}

function Preview({ props }) {
  return <DiscoverPreview row={props.row} itemWidth={useShelfCardWidth()} labels={props.labels}
    {...cardProps} onAction={(_model, action) => openAction(action)} />;
}

export function mountDiscoverPreview(host, props) {
  return mountRoot(host, <Preview props={props} />);
}
