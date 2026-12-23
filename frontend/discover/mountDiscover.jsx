import { useMobileGridLayout, useShelfCardWidth } from '../ui/shelfWidth.web';
import React, { useEffect, useState } from 'react';
import { View } from 'react-native';
import { mountRoot } from '../settings/root';
import { Icon } from '../ui/Icon';
import { RatingStarIcon } from '../ui/RatingStarIcon.web';
import { RatingStars } from '../ui/RatingStars';
import {
  DiscoverHeader,
  DiscoverHidden,
  DiscoverPreview,
  DiscoverRow,
  DiscoverState,
  DiscoverToast,
} from './DiscoverScreen';

const palette = {
  text: 'var(--color-text)',
  textSecondary: 'var(--color-text-secondary)',
  textMuted: 'var(--color-text-muted)',
  surface: 'var(--color-surface)',
  surfaceStrong: 'var(--color-surface-strong)',
  border: 'var(--color-surface-border)',
  surfaceMuted: 'var(--color-surface-muted)',
  accent: 'var(--color-accent)',
  accentText: '#ffffff',
  warning: 'var(--color-warning-text)',
  success: 'var(--color-status-clean)',
  danger: 'var(--color-error-text)',
  arrow: 'var(--color-text-secondary)',
  arrowDisabled: 'var(--color-surface-muted)',
  loading: 'var(--color-accent)',
  focus: 'var(--color-accent)',
  star: 'var(--color-warning-text)',
};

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

function useActionHandler(props) {
  return (_model, action) => {
    if (!action) return;
    if (action.kind === 'modal') {
      window.dispatchEvent(new CustomEvent('floppy-open-modal', { detail: action }));
      return;
    }
    if (action.kind === 'link') {
      navigate(action.href);
      return;
    }
    if (action.kind === 'post') {
      window.htmx?.ajax('POST', action.url, {
        target: action.target,
        swap: action.swap || 'innerHTML',
        values: action.vals,
        headers: { 'X-CSRFToken': action.csrfToken || props.csrfToken || '' },
      });
    }
  };
}

function useRateHandler() {
  return (model, score) => {
    const rating = model?.rating;
    if (!rating?.rateUrl) return;
    window.htmx?.ajax('POST', rating.rateUrl, {
      swap: 'none',
      headers: { 'X-CSRFToken': model.csrfToken || '' },
      values: { score: score ?? rating.value, toggle: true },
    });
  };
}

function cardProps(props) {
  const onAction = useActionHandler(props);
  const onRate = useRateHandler();
  return {
    palette,
    labels: props.labels,
    onOpenCard: navigate,
    onOpenLink: navigate,
    onAction,
    onRate,
    renderRating,
    renderActionIcon,
  };
}

function DiscoverGrid({ component: Grid, ...props }) {
  const mobileGridLayout = useMobileGridLayout();
  return <Grid {...props} mobileGridLayout={mobileGridLayout} />;
}

// Hiding or planning a title replaces its row, so remember how far the row was
// scrolled and open the replacement at the same card.
const SHELF_GAP = 16;
const rowPositions = new Map();
const rowPosition = row => `${row?.items?.[0]?.mediaType || ''}:${row?.key}`;

function rowScroller(host) {
  return [...host.querySelectorAll('[role="list"] > div')].find(node => node.scrollWidth > node.clientWidth);
}

function Shelf({ component: Row, ...props }) {
  const itemWidth = useShelfCardWidth();
  const offset = rowPositions.get(rowPosition(props.row)) || 0;
  return <Row {...props} itemWidth={itemWidth}
    initialScrollIndex={Math.round(offset / (itemWidth + SHELF_GAP))} />;
}

export function mountDiscoverRow(host, props) {
  const dispose = mountRoot(host, <Shelf component={DiscoverRow} row={props.row} {...cardProps(props)} />);
  return () => {
    rowPositions.set(rowPosition(props.row), rowScroller(host)?.scrollLeft || 0);
    dispose();
  };
}

export function mountDiscoverHidden(host, props) {
  const CardProps = cardProps(props);
  return mountRoot(host, <DiscoverGrid component={DiscoverHidden} entries={props.entries}
    initialGridWidth={host?.clientWidth || 0}
    count={props.count} palette={palette} labels={props.labels} {...CardProps} />);
}

export function mountDiscoverPreview(host, props) {
  return mountRoot(host, <Shelf component={DiscoverPreview} row={props.row} {...cardProps(props)} />);
}

function State({ props }) {
  return <DiscoverState kind={props.kind} palette={palette} labels={props.labels} itemWidth={useShelfCardWidth()} />;
}

export function mountDiscoverState(host, props) {
  return mountRoot(host, <State props={props} />);
}

// The page's Alpine scope owns the refresh flow; the islands mirror it.
function useAlpine(host, read) {
  const [state, setState] = useState(() => read(window.Alpine?.$data(host)));
  useEffect(() => {
    const Alpine = window.Alpine;
    if (!Alpine) return undefined;
    const runner = Alpine.effect(() => setState(read(Alpine.$data(host))));
    return () => Alpine.release(runner);
  }, [host, read]);
  return state;
}

const readHeader = data => ({
  hideActions: data?.selectedMedia === 'hidden',
  showMore: Boolean(data?.showMore),
  refreshing: Boolean(data?.refreshing || data?.cacheRefreshing),
});

function Header({ host, props }) {
  const state = useAlpine(host, readHeader);
  const data = () => window.Alpine?.$data(host);
  return <DiscoverHeader {...state} title={props.title} subtitle={props.subtitle}
    labels={props.labels} palette={palette}
    onToggleShowMore={() => data()?.toggleShowMore()} onRefresh={() => data()?.refreshRows()} />;
}

export function mountDiscoverHeader(host, props) {
  return mountRoot(host, <Header host={host} props={props} />);
}

const readToast = data => ({
  refreshStatus: {
    visible: Boolean(data?.refreshStatusVisible),
    message: data?.refreshStatusMessage || '',
  },
  toast: {
    visible: Boolean(data?.toastVisible),
    message: data?.toastMessage || '',
    undoToken: data?.undoToken || '',
  },
});

function Toast({ host, props }) {
  const state = useAlpine(host, readToast);
  const visible = state.toast.visible || state.refreshStatus.visible;
  useEffect(() => { host.classList.toggle('hidden', !visible); }, [host, visible]);
  const data = () => window.Alpine?.$data(host);
  return <View style={toastFrame}>
    <View style={toastBox}>
      <DiscoverToast {...state} labels={props.labels} palette={palette}
        onDismissRefreshStatus={() => data()?.dismissRefreshStatus?.()}
        onDismissToast={() => data()?.dismissToast?.()}
        onUndo={() => data()?.undoAction?.()} />
    </View>
  </View>;
}

const toastFrame = {
  position: 'fixed', top: 96, left: 'var(--rail-left, 0px)', right: 'var(--rail-right, 0px)', zIndex: 50,
  paddingHorizontal: 16, alignItems: 'center', pointerEvents: 'box-none',
};
const toastBox = { width: '100%', maxWidth: 576 };

export function mountDiscoverFeedback(host, props) {
  return mountRoot(host, <Toast host={host} props={props} />);
}
