import { useMobileGridLayout } from './shelfWidth.web';
import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Pressable, Text, View } from 'react-native';
import { mountRoot } from '../settings/root';
import { CollectionView } from '../pages/CollectionView';
import { MediaCard } from './MediaCard.web';
import { rootStyle } from './rootStyle.web';
import { theme } from './theme';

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
    accentContrast: theme.onAccentStrong,
    link: color('--color-link', '#818cf8'),
    danger: color('--color-danger', '#ef4444'),
    warning: '#f59e0b',
    success: '#10b981',
    radius: 8,
    radiusSmall: 6,
    mediaCard: {
      card: color('--color-surface', '#27272a'),
      text: color('--color-text', '#fafafa'),
      textSecondary: color('--color-text-secondary', '#d4d4d8'),
      textMuted: color('--color-text-muted', '#a1a1aa'),
      border: color('--color-surface-border', '#3f3f46'),
      link: color('--color-link', '#818cf8'),
      star: theme.star,
      chipBackground: 'rgba(24, 24, 27, 0.92)',
      chipText: '#ffffff',
      placeholder: color('--color-surface-strong', '#3f3f46'),
      progressTrack: 'rgba(24, 24, 27, 0.6)',
      progressFill: color('--color-accent', '#6366f1'),
      progressPaused: 'rgba(99, 102, 241, 0.4)',
    },
  };
}

function assign(url) {
  if (url) window.location.assign(url);
}

function Adapter({ host, props }) {
  const mobileGridLayout = useMobileGridLayout();
  const [palette, setPalette] = useState(readPalette);
  const [model, setModel] = useState(() => props.model || props || { items: [] });
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadingGroups, setLoadingGroups] = useState({});
  const loading = useRef(false);
  // The copy dialog reuses the media page's server-rendered Collection
  // modal (populated edit/add forms and write endpoints). The adapter
  // hosts it in an RN-primitive portal shell and lets htmx swap the
  // fragment in (the mountMetadataReview pattern); saves and deletes
  // keep the server forms' own redirect/reload behaviour, so the page
  // behind never shows stale copies or counts.
  const [copyDialog, setCopyDialog] = useState(null);
  const copyContainerRef = useRef(null);
  const copyPanelRef = useRef(null);
  const copyReturnFocus = useRef(null);
  const closeCopyRef = useRef(() => {});

  function closeCopy() {
    setCopyDialog(null);
    const target = copyReturnFocus.current;
    if (target?.isConnected) window.requestAnimationFrame(() => target.focus?.());
  }

  useEffect(() => { closeCopyRef.current = closeCopy; });

  function openCopy(item) {
    if (!item?.modalUrl) {
      assign(item?.href);
      return;
    }
    copyReturnFocus.current = document.activeElement;
    setCopyDialog({ item, status: 'loading' });
  }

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

  async function requestJson(url) {
    const response = await window.fetch(url, {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
    });
    if (!response.ok) throw new Error(`Collection page failed: ${response.status}`);
    return response.json();
  }

  async function loadMore() {
    if (!model.nextUrl || loading.current) return;
    loading.current = true;
    setLoadingMore(true);
    try {
      const payload = await requestJson(model.nextUrl);
      setModel(current => ({
        ...current,
        items: [...(current.items || []), ...(payload.items || [])],
        nextUrl: payload.nextUrl || '',
        resultCount: payload.resultCount ?? current.resultCount,
      }));
    } catch (error) {
      assign(model.nextUrl);
    } finally {
      loading.current = false;
      setLoadingMore(false);
    }
  }

  async function loadMoreGroup(group) {
    if (!group?.nextUrl) return;
    const key = group.key || group.type;
    setLoadingGroups(current => ({ ...current, [key]: true }));
    try {
      const payload = await requestJson(group.nextUrl);
      setModel(current => ({
        ...current,
        groups: (current.groups || []).map(entry => (entry.key || entry.type) === key
          ? {
            ...entry,
            items: [...(entry.items || []), ...(payload.items || [])],
            loadedCount: (entry.loadedCount ?? (entry.items || []).length) + (payload.items || []).length,
            nextUrl: payload.nextUrl || '',
            total: payload.resultCount ?? entry.total,
          }
          : entry),
      }));
    } catch (error) {
      assign(group.nextUrl);
    } finally {
      setLoadingGroups(current => {
        const next = { ...current };
        delete next[key];
        return next;
      });
    }
  }

  const groups = (model.groups || []).map(group => ({
    ...group,
    loadingMore: !!loadingGroups[group.key || group.type],
  }));

  useEffect(() => {
    if (copyDialog?.status !== 'loading') return undefined;
    const container = copyContainerRef.current;
    const { item } = copyDialog;
    if (!container || !window.htmx?.ajax) {
      assign(item.href);
      return undefined;
    }
    const url = new URL(item.modalUrl, window.location.href);
    url.searchParams.set('entry_id', String(item.id));
    url.searchParams.set('return_url', window.location.pathname);
    url.searchParams.set('embedded', '1');
    let cancelled = false;
    window.htmx.ajax('GET', url.pathname + url.search, { target: container, swap: 'innerHTML' })
      .then(() => {
        if (!cancelled) {
          setCopyDialog(current => (current?.item.id === item.id && current?.status === 'loading'
            ? { item, status: 'ready' } : current));
        }
      })
      .catch(() => {
        if (!cancelled) {
          setCopyDialog(current => (current?.item.id === item.id && current?.status === 'loading'
            ? { item, status: 'error' } : current));
        }
      });
    return () => { cancelled = true; };
  }, [copyDialog?.status, copyDialog?.item.id]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (copyDialog?.status !== 'ready') return undefined;
    const container = copyContainerRef.current;
    if (!container) return undefined;
    // A login redirect or error page swapped in instead of the modal has
    // no copy form; show the error state with the details fallback.
    if (!container.querySelector('#collection-add-form')) {
      setCopyDialog(current => (current?.item.id === copyDialog.item.id ? { ...current, status: 'error' } : current));
      return undefined;
    }
    // The server modal's close button clears an Alpine flag on the media
    // page; capture-phase interception closes this overlay instead.
    const onClick = event => {
      const button = event.target.closest?.('button');
      if (button?.getAttribute('@click')?.includes('collectionOpen')) {
        event.stopPropagation();
        closeCopyRef.current();
      }
    };
    container.addEventListener('click', onClick, true);
    container.querySelector('[data-collection-focused-entry]')?.scrollIntoView?.({ block: 'nearest' });
    copyPanelRef.current?.querySelector?.('[data-testid="collection-copy-close"]')?.focus?.();
    return () => container.removeEventListener('click', onClick, true);
  }, [copyDialog?.status, copyDialog?.item.id]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!copyDialog) return undefined;
    const onKeyDown = event => {
      if (event.key === 'Escape') closeCopyRef.current();
    };
    document.addEventListener('keydown', onKeyDown);
    const previousOverflow = document.documentElement.style.overflow;
    document.documentElement.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.documentElement.style.overflow = previousOverflow;
    };
  }, [!!copyDialog]);

  useEffect(() => {
    if (!model.nextUrl || typeof IntersectionObserver === 'undefined') return undefined;
    let observer;
    let frame = window.requestAnimationFrame(() => {
      const sentinel = host.querySelector('[data-testid="collection-load-more"]');
      if (!sentinel) return;
      observer = new IntersectionObserver(entries => {
        if (entries.some(entry => entry.isIntersecting)) loadMore();
      }, { rootMargin: '400px' });
      observer.observe(sentinel);
    });
    return () => {
      window.cancelAnimationFrame(frame);
      observer?.disconnect();
    };
  }, [model.nextUrl, model.items.length]);

  const detailsLabel = props.labels?.openDetails || props.labels?.openMediaDetails || 'Open media details';
  const closeLabel = props.labels?.close || 'Close';

  // Below its list the dialog draws its own title and Back, so this header steps aside.
  const [subPage, setSubPage] = useState(false);
  useEffect(() => {
    setSubPage(false);
    const onPage = event => setSubPage(event.detail.page !== 'list');
    document.addEventListener('collection-page', onPage);
    return () => document.removeEventListener('collection-page', onPage);
  }, [copyDialog?.item?.href]);

  return <>
    <CollectionView
      mobileGridLayout={mobileGridLayout}
      title=""
      subtitle=""
      items={model.items || []}
      groups={model.groups ? groups : null}
      filters={model.filters || {}}
      options={model.options || {}}
      labels={props.labels}
      palette={palette}
      chrome={false}
      resultCount={model.resultCount}
      hasMore={!!model.nextUrl}
      loadingMore={loadingMore}
      tableColumns={model.tableColumns}
      onOpenCopy={openCopy}
      onLoadMore={loadMore}
      onLoadMoreGroup={loadMoreGroup}
      renderCard={(item, handlers) => <MediaCard model={item.card} labels={props.labels} host={host} standalone
        onOpen={handlers?.onOpen}
        variant={item.card?.shape === 'square' ? 'grid-square' : 'grid'} />} />
    {copyDialog ? createPortal(<View style={{
      position: 'fixed', top: 0, right: 0, bottom: 0, left: 0, zIndex: 50,
      backgroundColor: 'rgba(0, 0, 0, 0.5)', alignItems: 'center', justifyContent: 'center', padding: 16,
    }}>
      <Pressable
        accessibilityRole="button" accessibilityLabel={closeLabel}
        onPress={closeCopy}
        style={{ position: 'absolute', top: 0, right: 0, bottom: 0, left: 0 }} />
      <View
        ref={copyPanelRef}
        role="dialog" accessibilityLabel={copyDialog.item.title} aria-modal
        style={{
          width: '100%', maxWidth: 672, maxHeight: '100%', overflowY: 'auto',
          backgroundColor: palette.surface, borderRadius: 8,
        }}>
        {subPage ? <View style={{ height: 12 }} /> : <><View style={{
          flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between',
          paddingHorizontal: 24, paddingTop: 16, gap: 12,
        }}>
          <Text numberOfLines={1} style={{ flex: 1, color: palette.text, fontSize: 20, fontWeight: '700' }}>
            {copyDialog.item.title}
          </Text>
          <Pressable
            testID="collection-copy-close"
            accessibilityRole="button" accessibilityLabel={closeLabel}
            onPress={closeCopy} hitSlop={8}>
            <Text style={{ color: palette.textMuted, fontSize: 20, padding: 4 }}>×</Text>
          </Pressable>
        </View>
        <View style={{ paddingHorizontal: 24, paddingBottom: 4 }}>
          <Pressable accessibilityRole="link" onPress={() => assign(copyDialog.item.href)}>
            <Text style={{ color: palette.link, fontSize: 14 }}>{detailsLabel}</Text>
          </Pressable>
        </View></>}
        {copyDialog.status === 'loading' ? <Text style={{
          padding: 32, textAlign: 'center', fontSize: 14, color: palette.textMuted,
        }}>
          {props.labels?.loadingCollection || 'Loading collection…'}
        </Text> : null}
        {copyDialog.status === 'error' ? <View style={{ padding: 32, alignItems: 'center' }}>
          <Text style={{ fontSize: 14, color: palette.text }}>
            {props.labels?.collectionUnavailable || 'The collection could not be loaded.'}
          </Text>
          <Pressable accessibilityRole="link" onPress={() => assign(copyDialog.item.href)} style={{ marginTop: 8 }}>
            <Text style={{ color: palette.link, fontSize: 14 }}>{detailsLabel}</Text>
          </Pressable>
        </View> : null}
        <View ref={copyContainerRef} style={{ paddingHorizontal: 24, paddingBottom: 24 }} />
      </View>
    </View>, document.body) : null}
  </>;
}

export function mountCollectionBrowser(host, props) {
  return mountRoot(host, <Adapter host={host} props={props} />);
}
