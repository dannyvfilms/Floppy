import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { AccessibilityInfo, LayoutAnimation, PanResponder, StyleSheet, useWindowDimensions, View } from 'react-native';
import { Stack } from 'expo-router';
import Constants, { ExecutionEnvironment } from 'expo-constants';
import { ArrangementView, Host, RNHostView } from '@expo/ui/swift-ui';
import { arrangementViewStyle, frame } from '@expo/ui/swift-ui/modifiers';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { ReservedRegionsProvider, useReservedRegions } from 'react-native-reserved-regions';
import { useVerticalBarEdgeIOS } from 'expo-status-bar';
import { TopBar } from '../../../frontend/ui/Shell';
import { RailModalHost, RailModalProvider, useRailModal } from '../../../frontend/ui/Modal';
import { menuGeometry } from './menuGeometry.mjs';
import { useDevicePose } from '../data/useDevicePose';
import { horizontalContentPadding, topRowPadding, usesTopRow } from '../safeAreaSpacing.mjs';
import { ShellBackContext } from '../../../frontend/ui/PageBack';
import { claimBack, FloatingSearchContext, ShellLayoutContext } from './shellContext';
import { ScrollEdgeBlur } from '../../../frontend/ui/ScrollEdgeBlur';
import { useEdgeColor } from '../data/useEdgeColor';

function MenuLayout({ open, sidebar, search, children, palette, division, reduceMotion, inlineMenu, onToggle, labels, topRow }) {
  const { width } = useWindowDimensions();
  const insets = useSafeAreaInsets();
  const [contentWidth, setContentWidth] = useState(0);
  const [arrangement, setArrangement] = useState(null);
  const [viewport, setViewport] = useState({ width: 0, height: 0 });
  const [searchHeight, setSearchHeight] = useState(96);
  // A rail device's search floats: pages scroll underneath it, through the soft scroll edge. A phone's
  // search sits in the top bar, which is not floating.
  const floating = !inlineMenu;
  const edgeColor = useEdgeColor();
  // The soft edge appears only once the page has moved, so nothing is blurred at rest.
  const [scrolled, setScrolled] = useState(false);
  const onScrollOffset = useCallback(offset => setScrolled(offset > 2), []);
  const pose = useDevicePose();
  const measuredDivision = division?.frame || (arrangement?.containerWidth === contentWidth ? arrangement : null);
  const target = menuGeometry(contentWidth || width, pose, measuredDivision);
  const [geometry, setGeometry] = useState(target);
  // The panel is part of one shape with the side rail: it reaches the screen edge through the
  // safe-area insets (the rail on a full-width menu) and slides in with the panel, so the rail
  // colour is never a separate jump or fade.
  const bleed = { top: inlineMenu ? 0 : insets.top, left: insets.left, right: geometry.full ? insets.right : 0 };
  useLayoutEffect(() => {
    if (geometry.full === target.full && geometry.menuWidth === target.menuWidth && geometry.gap === target.gap) return;
    if (open && !reduceMotion && (pose.hinged && pose.fold !== 'closed')) {
      LayoutAnimation.configureNext({ duration: 220, update: { type: LayoutAnimation.Types.easeOut } });
    }
    setGeometry(target);
  }, [geometry, target.full, target.menuWidth, target.gap, pose.fold, open, reduceMotion]);
  const layout = <View style={styles.row} onLayout={event => setContentWidth(event.nativeEvent.layout.width)}>
    {Constants.executionEnvironment === ExecutionEnvironment.StoreClient && pose.fold === 'partial'
      ? <Host pointerEvents="none" accessibilityElementsHidden importantForAccessibility="no-hide-descendants"
        style={StyleSheet.absoluteFill}>
        <ArrangementView modifiers={[arrangementViewStyle('split', { axes: 'horizontal' }), frame({ maxWidth: Infinity, maxHeight: Infinity })]}>
          <ArrangementView.Primary><RNHostView onLayout={event => {
            const measured = event.nativeEvent.layout;
            if (measured.width > 0 && measured.width < contentWidth) {
              setArrangement(current => current?.x === measured.width && current?.containerWidth === contentWidth
                ? current : { x: measured.width, width: 0, containerWidth: contentWidth });
            }
          }}><View style={styles.root} /></RNHostView></ArrangementView.Primary>
          <ArrangementView.Secondary><RNHostView><View style={styles.root} /></RNHostView></ArrangementView.Secondary>
        </ArrangementView>
      </Host> : null}
    <View accessibilityElementsHidden={!open} importantForAccessibility={open ? 'auto' : 'no-hide-descendants'}
      pointerEvents={open ? 'auto' : 'none'}
      style={[styles.sidebar, { backgroundColor: palette.sidebar, top: -bleed.top, width: geometry.menuWidth + bleed.left + bleed.right,
        left: open ? -bleed.left : -(geometry.menuWidth + bleed.left + bleed.right) }]}>
      <View style={{ flex: 1, paddingTop: bleed.top, paddingLeft: bleed.left, paddingRight: bleed.right }}>
        {sidebar}
      </View>
    </View>
    <View onLayout={event => setViewport(event.nativeEvent.layout)}
      style={[styles.content, { marginLeft: open && !geometry.full ? geometry.menuWidth + geometry.gap : 0 },
        floating && { marginTop: -insets.top }]} accessibilityElementsHidden={open && geometry.full}
      importantForAccessibility={open && geometry.full ? 'no-hide-descendants' : 'auto'}>
      <ShellLayoutContext.Provider value={{ ...viewport, insets: floating ? { ...insets, top: 0 } : insets,
        headerHeight: floating ? searchHeight : 0, onScrollOffset: floating ? onScrollOffset : undefined }}>
        {children}
      </ShellLayoutContext.Provider>
      {floating ? <>
        {scrolled ? <ScrollEdgeBlur color={edgeColor} style={[styles.scrollEdge, { height: searchHeight + 14, left: -insets.left, right: -insets.right }]} /> : null}
        <View pointerEvents="box-none" onLayout={event => setSearchHeight(event.nativeEvent.layout.height)}
          style={[styles.search, horizontalContentPadding(insets, 22), styles.searchOverlay,
            topRow ? topRowPadding(insets, viewport.width || width) : { paddingTop: 25 + insets.top }]}>
          <FloatingSearchContext.Provider value>
            {topRow ? <TopBar variant="app" showMenu showSearch search={search} menuOpen={open}
              onToggleMenu={onToggle} labels={labels} palette={palette} /> : search}
          </FloatingSearchContext.Provider>
        </View>
      </> : null}
    </View>
  </View>;
  // A phone (no rail) gets the PWA's full top bar, menu button then search, above the menu and the page.
  // A rail device keeps the floating search and its separate toolbar menu button.
  return inlineMenu
    ? <View style={styles.column}>
      <View style={[styles.topBar, horizontalContentPadding(insets, 16), { backgroundColor: palette.background }]}>
        <TopBar variant="app" showMenu showSearch search={search} menuOpen={open} onToggleMenu={onToggle}
          labels={labels} palette={palette} />
      </View>
      {layout}
    </View>
    : layout;
}

function MeasuredNativeShell(props) {
  const regions = useReservedRegions();
  const division = regions.find(region => region.kind === 'division'
    && region.frame.height > region.frame.width && region.frame.x > 0);
  const pose = useDevicePose();
  const railEdge = useVerticalBarEdgeIOS();
  const hasRail = Boolean(pose.hasHinge || railEdge);
  return <RailModalProvider enabled={hasRail}>
    <ShellWithRail {...props} division={division} hasRail={hasRail} />
  </RailModalProvider>;
}

function StoreClientNativeShell(props) {
  const pose = useDevicePose();
  const railEdge = useVerticalBarEdgeIOS();
  const hasRail = Boolean(pose.hasHinge || railEdge);
  return <RailModalProvider enabled={hasRail}>
    <ShellWithRail {...props} hasRail={hasRail} />
  </RailModalProvider>;
}

export default function NativeShell(props) {
  return Constants.executionEnvironment === ExecutionEnvironment.StoreClient
    ? <StoreClientNativeShell {...props} />
    : <ReservedRegionsProvider style={styles.root}><MeasuredNativeShell {...props} /></ReservedRegionsProvider>;
}

// A phone has no toolbar Back button; dragging in from the left edge goes back, as on iOS.
function EdgeSwipeBack({ onBack }) {
  const latest = useRef(onBack);
  latest.current = onBack;
  const responder = useRef(PanResponder.create({
    onStartShouldSetPanResponder: () => true,
    onPanResponderRelease: (_, drag) => {
      if (drag.dx > 60 && Math.abs(drag.dy) < drag.dx / 2) latest.current?.();
    },
  })).current;
  return <View {...responder.panHandlers} style={styles.edgeSwipe} />;
}

function ShellWithRail({ open, onToggle, sidebar, search, children, palette, hasRail, canGoBack, onBack, division, labels }) {
  const modal = useRailModal()?.active;
  const insets = useSafeAreaInsets();
  const pose = useDevicePose();
  // A rail dialog is closed from the system bar, so the bar comes back while one is up.
  const topRow = hasRail && !modal && usesTopRow(pose, insets);
  const systemBar = hasRail && !topRow;
  // Carve-out: only a rail draws Back for the page. The top row pose and phones have the edge swipe
  // alone, so pages keep their own button there. A dialog's bar is not the page's, so it is ignored.
  const backShown = Boolean(canGoBack && hasRail && !usesTopRow(pose, insets));
  const shellBack = useMemo(() => ({ shown: backShown, claim: claimBack }), [backShown]);
  const [reduceMotion, setReduceMotion] = useState(false);
  useEffect(() => {
    AccessibilityInfo.isReduceMotionEnabled().then(setReduceMotion).catch(() => {});
    const subscription = AccessibilityInfo.addEventListener('reduceMotionChanged', setReduceMotion);
    return () => subscription.remove();
  }, []);
  // Animate both target frames in the same native transaction.
  const toggle = () => {
    if (!reduceMotion) LayoutAnimation.configureNext({ duration: 220,
      update: { type: LayoutAnimation.Types.easeOut } });
    onToggle();
  };
  const menu = { open, sidebar, search, palette, children, reduceMotion,
    inlineMenu: !hasRail, onToggle: toggle, labels, topRow };
  return <ShellBackContext.Provider value={shellBack}>
    {/* A phone has no toolbar buttons now, so no native header to swallow touches over the top bar. */}
    <Stack.Screen options={{ headerShown: systemBar, headerTransparent: true, headerShadowVisible: false,
      title: '', headerTitle: '', headerTintColor: palette.text, contentStyle: { backgroundColor: palette.background } }} />
    {systemBar ? <Stack.Toolbar placement="right">
      <Stack.Toolbar.Button icon={modal ? 'xmark' : 'line.3.horizontal'} tintColor={palette.text}
        onPress={modal ? modal.onRequestClose : toggle}
        accessibilityLabel={modal ? 'Close dialog' : open ? 'Close navigation' : 'Open navigation'} />
      {canGoBack ? <Stack.Toolbar.Button icon="chevron.left" tintColor={palette.text}
        onPress={modal ? modal.onRequestClose : onBack} accessibilityLabel="Back" separateBackground /> : null}
    </Stack.Toolbar> : null}
    <View style={[styles.root, { paddingTop: insets.top, paddingLeft: insets.left,
      paddingRight: insets.right, paddingBottom: hasRail ? 0 : insets.bottom }]}>
      <View style={styles.root}
        accessibilityElementsHidden={Boolean(modal)}
        importantForAccessibility={modal ? 'no-hide-descendants' : 'auto'}>
      {Constants.executionEnvironment === ExecutionEnvironment.StoreClient
        ? <MenuLayout {...menu} />
        : <MenuLayout {...menu} division={division} />}
      </View>
      <RailModalHost fill />
      {!systemBar && canGoBack ? <EdgeSwipeBack onBack={onBack} /> : null}
    </View>
  </ShellBackContext.Provider>;
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  search: { zIndex: 2, width: '100%', minHeight: 44,
    justifyContent: 'center', paddingTop: 25, paddingBottom: 27 },
  edgeSwipe: { position: 'absolute', left: 0, top: 0, bottom: 0, width: 20, zIndex: 50 },
  column: { flex: 1, minHeight: 0 },
  topBar: { zIndex: 5 },
  searchOverlay: { position: 'absolute', top: 0, left: 0, right: 0 },
  scrollEdge: { position: 'absolute', top: 0, zIndex: 1 },
  // Not clipped: the menu panel extends through the safe-area insets.
  row: { flex: 1, flexDirection: 'row', minHeight: 0 },
  sidebar: { position: 'absolute', left: 0, top: 0, bottom: 0, zIndex: 3, overflow: 'hidden' },
  content: { flex: 1, minWidth: 0, zIndex: 0 },
});
