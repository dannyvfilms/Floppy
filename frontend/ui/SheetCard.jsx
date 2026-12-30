import { uiText } from './uiText';
import React, { useEffect, useLayoutEffect, useRef } from 'react';
import { Animated, Pressable, ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { Icon } from './Icon';
import { SheetBackButton } from './SheetBackButton';
import { Title } from './Title';
import { actionIcons } from './actionIcons';

// The browser's read-only sheet (A-EDITOR, C-SHEET-NAV): a bottom sheet on a phone and a 560 card
// elsewhere. Header = [Back] title / subtitle [Close], then one scrolling body. A sheet that has
// been navigated into passes `back` ({ label, onPress }): this card owns Back and Close, and the
// body returns to the scroll position it had before the drill-in. Presented by `ModalSheet`
// (Modal.jsx), which supplies the platform Modal and its close button.
const MOBILE_MAX_WIDTH = 640;

export function NavigableSheetScrollView({ back, children, ...props }) {
  const scroll = useRef(null);
  const parentOffset = useRef(0);
  const drilled = Boolean(back);
  const wasDrilled = useRef(drilled);
  // Android applies the returning content's height after this effect, so the first scroll is
  // clamped to the shorter drill-in page. Hold the offset until it is reached or the reader
  // takes over.
  const restoring = useRef(null);
  useLayoutEffect(() => {
    if (wasDrilled.current === drilled) return;
    wasDrilled.current = drilled;
    restoring.current = drilled ? null : parentOffset.current || null;
    scroll.current?.scrollTo?.({ y: restoring.current || 0, animated: false });
  }, [drilled]);
  return <ScrollView ref={scroll} {...props} keyboardShouldPersistTaps="handled" scrollEventThrottle={64}
    onContentSizeChange={() => {
      if (restoring.current !== null) scroll.current?.scrollTo?.({ y: restoring.current, animated: false });
    }}
    onScrollBeginDrag={() => { restoring.current = null; }}
    onTouchStart={() => { restoring.current = null; }}
    onScroll={event => {
      const { y } = event.nativeEvent.contentOffset;
      if (restoring.current !== null && Math.abs(y - restoring.current) < 2) restoring.current = null;
      if (!drilled && restoring.current === null) parentOffset.current = y;
    }}>{children}</ScrollView>;
}

export function SheetCard({
  open, title, subtitle, back, closeLabel = uiText('Close'), onClose, palette, fitContent = false, footer, children, CloseButton,
}) {
  const { width, height } = useWindowDimensions();
  const mobile = width < MOBILE_MAX_WIDTH;
  // A phone sheet rises from the bottom edge; the Modal itself only fades.
  const rise = useRef(new Animated.Value(1)).current;
  useEffect(() => {
    if (!mobile || !open) return;
    rise.setValue(1);
    Animated.timing(rise, { toValue: 0, duration: 220, useNativeDriver: true }).start();
  }, [open, mobile, rise]);
  const card = mobile
    ? { width: '100%', maxHeight: '94%', height: fitContent ? undefined : '94%', borderTopLeftRadius: 16, borderTopRightRadius: 16 }
    : { width: Math.min(560, width - 32), maxHeight: Math.min(760, height - 48), borderRadius: 14 };
  return <View style={[styles.root, { justifyContent: mobile ? 'flex-end' : 'center' }]}>
    <Pressable accessible={false} style={StyleSheet.absoluteFill} onPress={onClose}>
      <View style={[StyleSheet.absoluteFill, { backgroundColor: 'rgba(9, 9, 11, 0.72)' }]} />
    </Pressable>
    <Animated.View accessibilityViewIsModal role="dialog" aria-modal accessibilityLabel={title}
      style={[styles.card, card, {
        backgroundColor: palette.surfaceDim || palette.background || palette.surface, borderColor: palette.border,
        transform: [{ translateY: rise.interpolate({ inputRange: [0, 1], outputRange: [0, mobile ? height : 0] }) }],
      }]}>
      <View style={[styles.bar, { borderColor: palette.border }]}>
        {back ? <SheetBackButton label={back.label} onPress={back.onPress} color={palette.textMuted} Control={CloseButton} /> : null}
        <View style={styles.barText}>
          <Title size="bar" numberOfLines={2} color={palette.text}>{title}</Title>
          {subtitle ? <Text style={[styles.subtitle, { color: palette.textMuted }]}>{subtitle}</Text> : null}
        </View>
        <CloseButton accessibilityRole="button" accessibilityLabel={closeLabel} onPress={onClose} style={styles.close}>
          <Icon spec={actionIcons.x} color={palette.textMuted} size={20} />
        </CloseButton>
      </View>
      <NavigableSheetScrollView back={back} style={styles.scroll} contentContainerStyle={styles.body}>
        {children}
      </NavigableSheetScrollView>
      {footer}
    </Animated.View>
  </View>;
}

const styles = StyleSheet.create({
  root: { flex: 1, alignItems: 'center' },
  card: { borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  bar: { flexDirection: 'row', alignItems: 'flex-start', gap: 12, paddingHorizontal: 16, paddingVertical: 14,
    borderBottomWidth: StyleSheet.hairlineWidth },
  barText: { flex: 1, gap: 2 },
  subtitle: { fontSize: 13, lineHeight: 18 },
  close: { padding: 4 },
  scroll: { flexShrink: 1 },
  body: { padding: 16, gap: 16 },
});
