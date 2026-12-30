import { uiLabels } from './uiText';
import React, { useEffect, useRef, useState } from 'react';
import {
  Image,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { Button } from './Button';
import { IconButton } from './IconButton';
import { DropdownItem, DropdownMenu } from './DropdownMenu';
import { Reveal } from './Reveal';
import { Spinner } from './Spinner';
import { themePalette } from './themePalette';

// The signed-in sidebar as shared React Native presentation. The browser
// adapter supplies links, storage, drag and transport; this file only lays out
// the logo, media-type groups, pinned lists and bottom actions.

const defaultPalette = themePalette([
  'text', 'textSecondary', 'textMuted', 'surface', 'surfaceStrong', 'surfaceMuted', 'surfaceHover', 'border',
  'link', 'danger', 'sidebar', 'overlay',
], {
  hoverDim: 'rgba(255, 255, 255, 0.05)',
  focusStyle: {},
  radius: 6,
  navRowHeight: 36,
  navFontSize: 14,
  navIconSize: 20,
});

const defaultLabels = uiLabels({
  logo: 'Floppy',
  explore: 'Explore',
  logout: 'Logout',
  pinnedLists: 'Pinned lists',
  navOptions: 'Navigation options',
  pin: 'Pin to sidebar',
  unpin: 'Unpin from sidebar',
  listOptions: 'List options',
  reorder: 'Reorder',
  delete: 'Delete',
  cancel: 'Cancel',
  deleteCopy: 'Your library and history will stay unchanged.',
  deleteError: 'Could not delete this view. Try again.',
  done: 'Done',
  closeMenu: 'Close menu',
  navigation: 'Navigation',
  savedViews: 'Saved %(name)s views',
  viewOptions: 'Options for %(name)s',
  confirmDelete: 'Delete the saved view \u201c%(name)s\u201d?',
});

const controlGlyphs = {
  chevron: '\u2304',
  ellipsis: '\u2026',
  drag: '\u2195',
  reorder: '\u21c5',
  trash: '\u232b',
  check: '\u2713',
  close: '\u00d7',
};

// Saved views run full width like the main links. Their bullet sits in the icon
// column, so the text lines up with the media type labels above it.
const LINK_PADDING = 16;
const LINK_GAP = 12;
const BULLET_SIZE = 5;

function Bullet({ palette, color }) {
  return <View style={{ width: palette.navIconSize, height: palette.navIconSize,
    alignItems: 'center', justifyContent: 'center' }}>
    <View style={{ width: BULLET_SIZE, height: BULLET_SIZE, borderRadius: BULLET_SIZE / 2,
      backgroundColor: color }} />
  </View>;
}

const format = (template, name) => template.replace('%(name)s', () => name);

function IconSlot({ spec, glyph, renderIcon, size = 20, color, rotate }) {
  const transform = rotate ? [{ rotate }] : undefined;
  if (renderIcon && spec) {
    return <View style={{ width: size, height: size, alignItems: 'center',
      justifyContent: 'center', color, fontSize: size, transform }}>
      {renderIcon(spec, { size, color })}
    </View>;
  }
  return <Text aria-hidden style={{ fontSize: size, lineHeight: size + 2, color, transform }}>
    {glyph || '\u2022'}
  </Text>;
}

// Where a dropdown sits under its trigger: right edges aligned, flipped above
// when it would run off the bottom. `anchor` is the trigger's window rectangle.
// The row's options open as a dropdown under their button, like the preference
// dropdowns: no scrim, and a tap outside closes it. Without a measured button
// (no window position available) it falls back to a centred, dimmed menu.

function MenuModal({ open, onClose, children, palette, labels, anchor }) {
  return <DropdownMenu open={open} onClose={onClose} anchor={anchor} palette={palette}
    closeLabel={labels.closeMenu}>{children}</DropdownMenu>;
}

// The ellipsis button of a row. It reports its window rectangle so the menu can open under it.
function EllipsisButton({ label, expanded, onOpen, palette, icons, renderIcon }) {
  const ref = useRef(null);
  const press = () => {
    const node = ref.current;
    if (node && typeof node.measureInWindow === 'function') {
      node.measureInWindow((x, y, width, height) => onOpen({ x, y, width, height }, node));
    } else {
      onOpen(null, node);
    }
  };
  return <IconButton ref={ref} label={label} expanded={Boolean(expanded)} onPress={press}
    palette={{ surfaceHover: palette.hoverDim, focusStyle: palette.focusStyle }} style={{ borderRadius: palette.radius }}>
    <IconSlot spec={icons?.ellipsis} glyph={controlGlyphs.ellipsis} renderIcon={renderIcon}
      size={16} color={palette.textMuted} />
  </IconButton>;
}

function MenuButton({ label, onPress, palette, danger = false, icon, glyph, renderIcon }) {
  return <DropdownItem label={label} onPress={onPress} accessibilityRole="button" danger={danger} palette={palette}
    icon={icon || glyph ? <IconSlot spec={icon} glyph={glyph} renderIcon={renderIcon} size={16}
      color={danger ? palette.danger : palette.textSecondary} /> : null} />;
}

function PinMenu({ pinKey, pins, palette, labels, icons, renderIcon }) {
  const [open, setOpen] = useState(false);
  const [anchor, setAnchor] = useState(null);
  const pinned = pins.isPinned(pinKey);
  return <View style={styles.action}>
    <EllipsisButton label={labels.navOptions} expanded={open} palette={palette} icons={icons}
      renderIcon={renderIcon} onOpen={rect => { setAnchor(rect); setOpen(value => !value); }} />
    <MenuModal open={open} onClose={() => setOpen(false)} anchor={anchor} palette={palette} labels={labels}>
      <MenuButton label={pinned ? labels.unpin : labels.pin} palette={palette}
        onPress={() => { pins.toggle(pinKey); setOpen(false); }} />
    </MenuModal>
  </View>;
}

function HoverRow({ active, pending, palette, rowActions = 'always', children, actions, style, ...rest }) {
  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  const reveal = rowActions !== 'always';
  const visible = !reveal || hovered || focused;
  const hoverProps = reveal ? {
    onPointerEnter: () => setHovered(true),
    onPointerLeave: () => setHovered(false),
  } : {};
  const focusProps = reveal ? {
    onFocus: () => setFocused(true),
    onBlur: () => setFocused(false),
  } : {};
  return <View {...rest} {...hoverProps} aria-busy={pending || undefined}
    style={[styles.row, style, { borderTopLeftRadius: palette.radius, borderTopRightRadius: palette.radius,
        borderBottomLeftRadius: palette.radius, borderBottomRightRadius: palette.radius, minHeight: palette.navRowHeight, overflow: 'hidden' },
      hovered && !active && { backgroundColor: palette.hoverDim },
      active && { backgroundColor: palette.border }]}>
    {children}
    <Pending show={pending} palette={palette} style={styles.pendingInRow} />
    {/* The row's options sit where the spinner does, so they step aside while it shows. */}
    {actions ? <View {...focusProps}
      style={[styles.rowActions, { opacity: visible && !pending ? 1 : 0 }]}>{actions}</View> : null}
  </View>;
}

// Spinner for the row whose page is still loading after a click. Screen readers
// skip it: the row reports the wait through aria-busy. It sits at the row's end
// so it is in the same place whatever the label's length.
function Pending({ show, palette, style }) {
  return show ? <View style={[styles.pending, style]}><Spinner size={12} color={palette.textMuted} /></View> : null;
}

function LinkRow({ item, palette, labels, renderIcon, onNavigate, rowActions, action }) {
  const link = item.platformProps || {};
  const webLink = Boolean(link.href);
  return <HoverRow active={item.active} pending={item.pending} palette={palette} rowActions={rowActions} actions={action}>
    <Pressable {...link} accessibilityRole="link"
      accessibilityLabel={item.label} accessibilityState={{ selected: item.active }}
      onPress={webLink ? undefined : () => onNavigate?.(item)}
      style={({ pressed, focused }) => [styles.link, { minHeight: palette.navRowHeight },
        pressed && !webLink && { backgroundColor: palette.hoverDim },
        focused && palette.focusStyle]}>
      <IconSlot spec={item.icon} glyph={item.glyph} renderIcon={renderIcon} size={palette.navIconSize}
        color={item.active ? palette.link : palette.textMuted} />
      <Text numberOfLines={1} style={[styles.linkText,
        { color: item.active ? palette.text : palette.textMuted, fontSize: palette.navFontSize }]}>{item.label}</Text>
    </Pressable>
  </HoverRow>;
}

function SavedViewGroup({
  item, pins, palette, labels, renderIcon, rowActions, onNavigate, icons,
  enableSortable, onToggleGroup, onDeleteView, onFinishReorder,
}) {
  const [open, setOpen] = useState(Boolean(item.open));
  const [reordering, setReordering] = useState(false);
  const [views, setViews] = useState(item.views);
  const [menuFor, setMenuFor] = useState(null);
  const [menuAnchor, setMenuAnchor] = useState(null);
  const list = useRef(null);
  const [pending, setPending] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const deleting = useRef(false);
  const trigger = useRef(null);

  // The Delete menu item unmounts before the dialog opens. Return to its row instead.
  useEffect(() => {
    if (!pending && !menuFor) {
      trigger.current?.focus?.();
      trigger.current = null;
    }
  }, [pending, menuFor]);

  const confirmDelete = async () => {
    if (!pending || deleting.current) return;
    deleting.current = true;
    setBusy(true);
    setError('');
    try {
      await onDeleteView(pending);
      setViews(current => current.filter(view => view.id !== pending.id));
      setPending(null);
    } catch {
      setError(labels.deleteError);
    } finally {
      deleting.current = false;
      setBusy(false);
    }
  };

  // The sidebar survives in-place navigation and refreshes its model when the
  // menu opens, so the current view's filters arrive after mount. The rows keep
  // their local order (a reorder is saved asynchronously) and take the
  // highlight from the latest model (#2294).
  const currentViewId = item.views?.find(view => view.current)?.id;
  useEffect(() => {
    if (currentViewId != null) setOpen(true);
  }, [currentViewId]);

  const toggle = () => {
    const next = !open;
    setOpen(next);
    onToggleGroup?.(item.key, next);
  };

  useEffect(() => {
    if (!reordering || !enableSortable || !list.current) return undefined;
    return enableSortable(list.current, (from, to) => {
      setViews(current => {
        const next = [...current];
        next.splice(to, 0, next.splice(from, 1)[0]);
        return next;
      });
    });
  }, [reordering, enableSortable]);

  const menuView = menuFor == null ? null : views.find(view => view.id === menuFor);
  const finish = () => {
    setReordering(false);
    onFinishReorder?.(item.key, views);
  };

  const actions = <React.Fragment>
    <IconButton label={format(labels.savedViews, item.label)} expanded={open} onPress={toggle}
      palette={{ surfaceHover: palette.hoverDim, focusStyle: palette.focusStyle }} style={{ borderRadius: palette.radius }}>
      <IconSlot spec={icons?.chevron} glyph={controlGlyphs.chevron} renderIcon={renderIcon}
        size={16} color={palette.textMuted} rotate={open ? '0deg' : '-90deg'} />
    </IconButton>
    {item.pinKey ? <PinMenu pinKey={item.pinKey} pins={pins} palette={palette} labels={labels}
      icons={icons} renderIcon={renderIcon} /> : null}
  </React.Fragment>;

  return <View>
    <HoverRow active={item.active} pending={item.pending} palette={palette} rowActions={rowActions} actions={actions}>
      <Pressable {...(item.platformProps || {})} accessibilityRole="link"
        accessibilityLabel={item.label} accessibilityState={{ selected: item.active }}
        onPress={item.platformProps?.href ? undefined : () => onNavigate?.(item)}
        style={({ focused }) => [styles.link, { minHeight: palette.navRowHeight }, focused && palette.focusStyle]}>
        <IconSlot spec={item.icon} glyph={item.glyph} renderIcon={renderIcon} size={palette.navIconSize}
          color={item.active ? palette.link : palette.textMuted} />
        <Text numberOfLines={1} style={[styles.linkText,
          { color: item.active ? palette.text : palette.textMuted, fontSize: palette.navFontSize }]}>{item.label}</Text>
      </Pressable>
    </HoverRow>
    {open ? <View ref={list} style={styles.savedViewList}>
      {views.map(view => <SavedViewRow key={view.id} view={{ ...view, current: view.id === currentViewId }}
        reordering={reordering} expanded={menuFor === view.id}
        palette={palette} labels={labels} rowActions={rowActions} icons={icons}
        renderIcon={renderIcon} onNavigate={onNavigate}
        onMenu={(rect, node) => { trigger.current = node; setMenuAnchor(rect); setMenuFor(view.id); }} />)}
      {reordering ? <Button tone="ghost" navigation label={labels.done} size="sm" onPress={finish}>
        <IconSlot spec={icons?.check} glyph={controlGlyphs.check} renderIcon={renderIcon}
          size={16} color={palette.link} />
        <Text style={[styles.doneText, { color: palette.link }]}>{labels.done}</Text>
      </Button> : null}
    </View> : null}
    <MenuModal open={Boolean(menuView)} onClose={() => setMenuFor(null)} anchor={menuAnchor}
      palette={palette} labels={labels}>
      {menuView ? <React.Fragment>
        <MenuButton label={labels.reorder} palette={palette} icon={icons?.reorder}
          glyph={controlGlyphs.reorder} renderIcon={renderIcon}
          onPress={() => { setMenuFor(null); setOpen(true); setReordering(true); }} />
        {onDeleteView ? <MenuButton label={labels.delete} palette={palette} danger icon={icons?.trash}
          glyph={controlGlyphs.trash} renderIcon={renderIcon}
          onPress={() => { setMenuFor(null); setError(''); setPending(menuView); }} /> : null}
      </React.Fragment> : null}
    </MenuModal>
    <ConfirmDialog visible={Boolean(pending)} palette={palette}
      title={pending ? format(labels.confirmDelete, pending.name) : ''} message={labels.deleteCopy}
      confirmLabel={labels.delete} cancelLabel={labels.cancel} busy={busy} error={error}
      onCancel={() => setPending(null)} onConfirm={confirmDelete} />
  </View>;
}

function SavedViewRow({ view, expanded, reordering, palette, labels, rowActions, icons, renderIcon, onNavigate, onMenu }) {
  const actions = reordering ? null : <EllipsisButton expanded={expanded} label={format(labels.viewOptions, view.name)}
    palette={palette} icons={icons} renderIcon={renderIcon} onOpen={onMenu} />;
  return <HoverRow testID={`saved-view-row-${view.id}`} active={view.current} pending={view.pending} palette={palette}
    rowActions={rowActions} actions={actions}
    style={[styles.savedViewRow, { minHeight: palette.navRowHeight }]}>
    {reordering ? <View testID="saved-view-handle" style={styles.dragHandle}>
      <IconSlot spec={icons?.drag} glyph={controlGlyphs.drag} renderIcon={renderIcon}
        size={16} color={palette.textMuted} />
    </View> : null}
    <Pressable {...(reordering ? {} : view.platformProps || {})} accessibilityRole="link"
      accessibilityLabel={view.name} accessibilityState={{ selected: view.current }}
      {...(view.platformProps?.href ? { 'aria-current': view.current ? 'page' : undefined } : {})}
      disabled={reordering}
      onPress={view.platformProps?.href ? undefined : () => onNavigate?.(view)}
      style={({ focused }) => [styles.savedViewLink, focused && palette.focusStyle]}>
      <Bullet palette={palette} color={view.current ? palette.link : palette.textMuted} />
      <Text numberOfLines={1} style={[styles.savedViewText,
        { color: view.current ? palette.text : palette.textMuted, fontSize: palette.navFontSize }]}>{view.name}</Text>
    </Pressable>
  </HoverRow>;
}

function ListsItem({
  item, pins, model, palette, labels, renderIcon, rowActions, onNavigate, icons,
  onToggleLists, onUnpinList,
}) {
  const initial = Boolean(item.open);
  const [open, setOpen] = useState(initial);
  const [menuFor, setMenuFor] = useState(null);
  const [menuAnchor, setMenuAnchor] = useState(null);
  const count = useRef(pins.pinnedLists.length);
  const current = pins.pinnedLists.some(entry => entry.url === model.currentUrl);
  const expanded = open || current;

  useEffect(() => {
    if (pins.pinnedLists.length > count.current) setOpen(true);
    count.current = pins.pinnedLists.length;
  }, [pins.pinnedLists.length]);

  const toggle = () => {
    const next = !expanded;
    setOpen(next);
    onToggleLists?.(next);
  };

  const menuEntry = menuFor == null ? null : pins.pinnedLists.find(entry => entry.id === menuFor);

  const actions = <React.Fragment>
    {pins.pinnedLists.length > 0 ? <IconButton label={labels.pinnedLists} expanded={expanded} onPress={toggle}
      palette={{ surfaceHover: palette.hoverDim, focusStyle: palette.focusStyle }} style={{ borderRadius: palette.radius }}>
      <IconSlot spec={icons?.chevron} glyph={controlGlyphs.chevron} renderIcon={renderIcon}
        size={16} color={palette.textMuted} rotate={expanded ? '0deg' : '-90deg'} />
    </IconButton> : null}
    <PinMenu pinKey="lists" pins={pins} palette={palette} labels={labels}
      icons={icons} renderIcon={renderIcon} />
  </React.Fragment>;

  return <View>
    <HoverRow active={item.active} pending={item.pending} palette={palette} rowActions={rowActions} actions={actions}>
      <Pressable {...(item.platformProps || {})} accessibilityRole="link"
        accessibilityLabel={item.label} accessibilityState={{ selected: item.active }}
        onPress={item.platformProps?.href ? undefined : () => onNavigate?.(item)}
        style={({ focused }) => [styles.link, { minHeight: palette.navRowHeight }, focused && palette.focusStyle]}>
        <IconSlot spec={item.icon} glyph={item.glyph} renderIcon={renderIcon} size={palette.navIconSize}
          color={item.active ? palette.link : palette.textMuted} />
        <Text numberOfLines={1} style={[styles.linkText,
          { color: item.active ? palette.text : palette.textMuted, fontSize: palette.navFontSize }]}>{item.label}</Text>
      </Pressable>
    </HoverRow>
    {expanded ? <View style={styles.savedViewList}>
      {pins.pinnedLists.map(entry => <View key={entry.id}
        style={[styles.savedViewRow, { backgroundColor: 'transparent', minHeight: palette.navRowHeight }]}>
        <Pressable {...(entry.platformProps || {})} accessibilityRole="link"
          accessibilityLabel={entry.name}
          onPress={entry.platformProps?.href ? undefined : () => onNavigate?.({ ...entry, href: entry.url })}
          style={styles.savedViewLink}>
          <Bullet palette={palette} color={palette.textMuted} />
          <Text numberOfLines={1} style={[styles.savedViewText,
            { color: palette.textMuted, fontSize: palette.navFontSize }]}>{entry.name}</Text>
          <Pending show={entry.pending} palette={palette} />
        </Pressable>
        <EllipsisButton label={labels.listOptions} palette={palette} icons={icons} renderIcon={renderIcon}
          onOpen={rect => { setMenuAnchor(rect); setMenuFor(entry.id); }} />
      </View>)}
    </View> : null}
    <MenuModal open={Boolean(menuEntry)} onClose={() => setMenuFor(null)} anchor={menuAnchor}
      palette={palette} labels={labels}>
      {menuEntry ? <MenuButton label={labels.unpin} palette={palette}
        onPress={() => { setMenuFor(null); onUnpinList?.(menuEntry.id); }} /> : null}
    </MenuModal>
  </View>;
}

function BottomLink({ item, palette, renderIcon, onNavigate }) {
  return <Pressable {...(item.platformProps || {})} accessibilityRole={item.platformProps?.href ? 'link' : 'button'}
    accessibilityLabel={item.label}
    onPress={item.platformProps?.href ? undefined : () => onNavigate?.(item)}
    style={({ pressed, hovered, focused }) => [styles.bottomLink, { borderTopLeftRadius: palette.radius, borderTopRightRadius: palette.radius,
        borderBottomLeftRadius: palette.radius, borderBottomRightRadius: palette.radius, minHeight: palette.navRowHeight },
      (pressed || hovered) && { backgroundColor: palette.hoverDim },
      focused && palette.focusStyle]}>
    <IconSlot spec={item.icon} glyph={item.glyph} renderIcon={renderIcon} size={palette.navIconSize}
      color={item.active ? palette.link : palette.textMuted} />
    <Text style={[styles.linkText, { color: item.active ? palette.text : palette.textMuted, fontSize: palette.navFontSize }]}>
      {item.label}
    </Text>
    <Pending show={item.pending} palette={palette} />
  </Pressable>;
}

export function Sidebar({
  model,
  pins = { pinned: [], pinnedLists: [], isPinned: () => false, toggle: () => {}, unpinList: () => {} },
  renderIcon,
  onNavigate,
  onToggleGroup,
  onToggleLists,
  onUnpinList,
  onDeleteView,
  onFinishReorder,
  enableSortable,
  onLogout,
  rowActions = 'always',
  showLogo = true,
  edge = null,
  labels: labelOverrides,
  palette: paletteOverrides,
  style,
}) {
  const labels = { ...defaultLabels, ...labelOverrides };
  const palette = { ...defaultPalette, ...paletteOverrides };
  const [navOpen, setNavOpen] = useState(false);
  const [rootHeight, setRootHeight] = useState(0);
  const [bottomHeight, setBottomHeight] = useState(0);
  const [exploreContentHeight, setExploreContentHeight] = useState(0);
  const hasUnpinned = model?.pinKeys.some(key => !pins.isPinned(key)) || false;
  const unpinned = (model?.secondary || []).filter(item => !pins.isPinned(item.pinKey));
  const pinned = (model?.secondary || []).filter(item => pins.isPinned(item.pinKey));
  const secondaryVisible = pinned.length > 0;

  useEffect(() => {
    if (!hasUnpinned) setNavOpen(false);
  }, [hasUnpinned]);

  const toggleNav = () => setNavOpen(value => !value);

  const renderItem = item => {
    if (item.type === 'group') {
      return <SavedViewGroup key={item.key} item={item} pins={pins} palette={palette}
        labels={labels} renderIcon={renderIcon} rowActions={rowActions} icons={model.icons}
        onNavigate={onNavigate} enableSortable={enableSortable} onToggleGroup={onToggleGroup}
        onDeleteView={onDeleteView} onFinishReorder={onFinishReorder} />;
    }
    if (item.type === 'lists') {
      return <ListsItem key="lists" item={item} pins={pins} model={model}
        palette={palette} labels={labels} renderIcon={renderIcon} rowActions={rowActions}
        icons={model.icons} onNavigate={onNavigate} onToggleLists={onToggleLists}
        onUnpinList={onUnpinList || pins.unpinList} />;
    }
    return <LinkRow key={item.href} item={item} palette={palette} labels={labels}
      renderIcon={renderIcon} onNavigate={onNavigate} rowActions={rowActions}
      action={item.pinKey ? <PinMenu pinKey={item.pinKey} pins={pins}
        palette={palette} labels={labels} icons={model.icons} renderIcon={renderIcon} /> : null} />;
  };

  const logo = model?.logo || {};

  const overlayTop = showLogo ? 64 : 0;
  const overlayHeight = Math.max(rootHeight - bottomHeight - overlayTop, 0);

  return <View onLayout={event => setRootHeight(event.nativeEvent.layout.height)}
    style={[styles.root, { backgroundColor: palette.sidebar }, style]}>
    {/* A draggable edge that sets the width. Web only: native apps have no edge to drag, so they pass none.
        Its place and accent line are in sidebar.css. */}
    {edge ? <View nativeID="sidebar-resize-handle" role="separator" tabIndex={0} aria-label={edge.label}
      aria-valuemin={edge.min} aria-valuemax={edge.max} aria-valuenow={edge.width} {...edge.handlers} /> : null}
    {showLogo ? <View style={[styles.header, { borderBottomColor: palette.border }]}>
      {logo.src
        ? <Image accessible accessibilityLabel={logo.alt || labels.logo}
          resizeMode={logo.mono ? 'cover' : 'contain'} source={{ uri: logo.src }}
          style={logo.mono ? styles.logoMono : styles.logo} />
        : <Text style={[styles.logoText, { color: palette.text }]}>{logo.text || labels.logo}</Text>}
    </View> : null}
    {model ? <><ScrollView style={styles.primary}
      aria-hidden={navOpen}
      accessibilityElementsHidden={navOpen}
      importantForAccessibility={navOpen ? 'no-hide-descendants' : 'auto'}
      contentContainerStyle={[styles.navContent, {
        paddingTop: palette.navContentPaddingTop ?? 16,
        paddingLeft: palette.navContentPaddingLeft ?? 16,
        paddingRight: palette.navContentPaddingRight ?? 16,
      }]}>
      {model.primary.map(item => renderItem({ ...item, pinKey: null }))}
      <View style={[secondaryVisible && styles.secondary, { borderTopColor: palette.border }]}>
        <View style={styles.navGroup}>{pinned.map(renderItem)}</View>
      </View>
    </ScrollView>
    <View pointerEvents="box-none" aria-hidden={!navOpen}
      accessibilityElementsHidden={!navOpen}
      importantForAccessibility={navOpen ? 'auto' : 'no-hide-descendants'} style={[styles.exploreViewport, {
      top: overlayTop,
      bottom: bottomHeight,
    }]}>
      <Reveal open={navOpen}>
        <View style={[styles.explorePanel, { height: Math.min(overlayHeight, exploreContentHeight || overlayHeight),
          backgroundColor: palette.sidebar, borderTopColor: palette.border }]}>
          <ScrollView style={styles.secondaryScroll} onContentSizeChange={(_width, height) => setExploreContentHeight(height)}
            contentContainerStyle={[styles.navContent, {
              paddingTop: palette.navContentPaddingTop ?? 16,
              paddingLeft: palette.navContentPaddingLeft ?? 16,
              paddingRight: palette.navContentPaddingRight ?? 16,
            }]}>
            <View style={styles.navGroup}>{unpinned.map(renderItem)}</View>
          </ScrollView>
        </View>
      </Reveal>
    </View></> : <View style={styles.primary} />}
    <View onLayout={event => setBottomHeight(event.nativeEvent.layout.height)}>
      <View style={[styles.bottom, { borderTopColor: palette.border }]}>
        {model ? <><Button tone="ghost" navigation label={labels.explore}
          size={palette.navRowHeight === 44 ? 'md' : 'base'}
          expanded={navOpen} disabled={!hasUnpinned} onPress={toggleNav}>
          <IconSlot spec={model.icons?.chevron} glyph={controlGlyphs.chevron} renderIcon={renderIcon}
            size={palette.navIconSize} color={palette.textMuted} rotate={navOpen ? '0deg' : '180deg'} />
          <Text style={[styles.linkText, { color: palette.textMuted, fontSize: palette.navFontSize }]}>{labels.explore}</Text>
        </Button>
        <BottomLink item={model.bottom.settings} palette={palette}
          renderIcon={renderIcon} onNavigate={onNavigate} /></> : null}
        <Pressable {...(model?.bottom?.logoutPlatformProps || {})}
          accessibilityRole={model?.bottom?.logoutPlatformProps?.href ? 'link' : 'button'}
          accessibilityLabel={labels.logout} onPress={onLogout}
          style={({ pressed, hovered, focused }) => [styles.bottomLink, { borderTopLeftRadius: palette.radius, borderTopRightRadius: palette.radius,
          borderBottomLeftRadius: palette.radius, borderBottomRightRadius: palette.radius, minHeight: palette.navRowHeight },
            (pressed || hovered) && { backgroundColor: palette.hoverDim },
            focused && palette.focusStyle]}>
          <IconSlot spec={model?.bottom?.logoutIcon} glyph={model?.bottom?.logoutGlyph || '\u21e5'}
            renderIcon={renderIcon} size={palette.navIconSize} color={palette.textMuted} />
          <Text style={[styles.linkText, { color: palette.textMuted, fontSize: palette.navFontSize }]}>{labels.logout}</Text>
        </Pressable>
      </View>
    </View>
  </View>;
}

const styles = StyleSheet.create({
  root: { flex: 1, minHeight: 0, flexDirection: 'column' },
  header: { height: 64, flexDirection: 'row', alignItems: 'center',
    paddingHorizontal: 24, borderBottomWidth: 1 },
  logo: { width: 118, height: 36 },
  logoMono: { width: 158, height: 36 },
  logoText: { fontSize: 20, fontWeight: '700', letterSpacing: 0.2 },
  primary: { flex: 1, minHeight: 0 },
  exploreViewport: { position: 'absolute', left: 0, right: 0,
    justifyContent: 'flex-end', zIndex: 2 },
  explorePanel: { width: '100%', borderTopWidth: 1 },
  navContent: { padding: 16, gap: 4 },
  navGroup: { gap: 4 },
  secondary: { borderTopWidth: 1, marginTop: 4, paddingTop: 4 },
  secondaryScroll: { flex: 1, minHeight: 0 },
  secondaryContent: { width: '100%' },
  row: { minHeight: 36, flexDirection: 'row', alignItems: 'center',
    backgroundColor: 'transparent' },
  pending: { marginLeft: 'auto' },
  pendingInRow: { marginRight: 16 },
  rowActions: { position: 'absolute', right: 8, top: 0, bottom: 0,
    flexDirection: 'row', alignItems: 'center' },
  link: { flex: 1, minWidth: 0, flexDirection: 'row', alignItems: 'center',
    gap: 12, paddingHorizontal: 16, paddingVertical: 8 },
  linkText: { flexShrink: 1, fontSize: 14 },
  action: { flexShrink: 0, marginRight: 8 },
  savedViewList: { marginTop: 4, gap: 4 },
  savedViewRow: { minHeight: 32, flexDirection: 'row', alignItems: 'center',
    paddingLeft: LINK_PADDING, paddingRight: 4 },
  savedViewLink: { flex: 1, minWidth: 0, paddingVertical: 8, flexDirection: 'row', alignItems: 'center', gap: LINK_GAP },
  savedViewText: { flexShrink: 1, fontSize: 14 },
  dragHandle: { width: 24, alignItems: 'center', justifyContent: 'center' },
  doneText: { fontSize: 14 },
  bottom: { padding: 16, borderTopWidth: 1, gap: 8 },
  bottomLink: { flexDirection: 'row', alignItems: 'center', gap: 12,
    paddingHorizontal: 16, paddingVertical: 8, borderRadius: 6 },
});
