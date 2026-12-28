import React, { useContext, useEffect } from 'react';
import { ShellLayoutContext } from '../surfaces/shellContext';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { ShellBackContext } from '../../../frontend/ui/PageBack';
import { Title } from '../../../frontend/ui/Title';
import { palette, spacing } from '../theme';

// `onScroll` and `onContentSizeChange` pass through to the scrolling body (Home
// uses them to load shelves near the screen).
// `renderScroll(scrollProps)`: a page whose list scrolls itself (the native
// Library's windowed grid) draws the body with the props this ScrollView would
// have had, so its padding, safe-area and side-rail handling are the same.
export function Screen({ title, subtitle, children, scroll = true, onBack, chrome = true, contentStyle, scrollStyle, floating, artworkBleed = false, onScroll, onContentSizeChange, onScrollLayout, scrollRef, renderScroll, topInset = 0 }) {
  // `topInset` is the height of a floating search bar: the page starts below it and then scrolls
  // underneath. The heading scrolls with the page so nothing is cut off at the bar.
  // A floating search bar's shell wants to know when the page has moved off its top.
  const report = useContext(ShellLayoutContext)?.onScrollOffset;
  useEffect(() => { report?.(0); }, [report]);
  const handleScroll = report || onScroll ? event => {
    report?.(event?.nativeEvent?.contentOffset?.y || 0);
    onScroll?.(event);
  } : undefined;
  const flat = topInset ? StyleSheet.flatten([styles.content, contentStyle]) : null;
  const scrollProps = {
    style: [artworkBleed ? styles.bleed : null, scrollStyle],
    contentContainerStyle: [styles.content, contentStyle,
      topInset ? { paddingTop: topInset + (flat.paddingTop ?? flat.paddingVertical ?? flat.padding ?? 0) } : null],
    scrollIndicatorInsets: topInset ? { top: topInset } : undefined,
    keyboardShouldPersistTaps: 'handled',
    ...(report ? { onScroll: handleScroll, scrollEventThrottle: 48 } : null),
  };
  // The Duo's rail already shows Back, so the header does not repeat it (L-NAV.2).
  const showBack = Boolean(onBack && !useContext(ShellBackContext)?.shown);
  const headerInside = Boolean(topInset && scroll && !renderScroll);
  const header = chrome && (title || subtitle || showBack) ? <View style={[styles.header, headerInside && styles.headerInside]}>
    {showBack ? <Pressable accessibilityRole="button" accessibilityLabel="Back" onPress={onBack} style={styles.back}>
      <Text style={[styles.backText, { color: palette.accent }]}>Back</Text>
    </Pressable> : null}
    {title || subtitle ? <View style={styles.heading}>
      {title ? <Title size="page" level={1} color={palette.text}>{title}</Title> : null}
      {subtitle ? <Text style={[styles.subtitle, { color: palette.textMuted }]}>{subtitle}</Text> : null}
    </View> : null}
  </View> : null;
  const body = renderScroll
    ? renderScroll(scrollProps)
    : scroll
      ? <ScrollView {...scrollProps} ref={scrollRef} onLayout={onScrollLayout} onScroll={handleScroll} scrollEventThrottle={report ? 48 : onScroll ? 100 : undefined}
        onContentSizeChange={onContentSizeChange}>{headerInside ? header : null}{children}</ScrollView>
      : <View style={scrollProps.contentContainerStyle}>{children}</View>;
  return <View style={[styles.screen, artworkBleed && styles.bleed]}>
    {headerInside ? null : header}
    {body}
    {floating || null}
  </View>;
}

const styles = StyleSheet.create({
  screen: { flex: 1, minHeight: 0 },
  bleed: { overflow: 'visible' },
  header: { paddingHorizontal: spacing.lg, paddingTop: spacing.sm, paddingBottom: spacing.md, gap: spacing.sm },
  headerInside: { paddingHorizontal: 0, paddingTop: 0, paddingBottom: 0 },
  heading: { gap: 2 },
  subtitle: { color: palette.textMuted, fontSize: 13 },
  back: { alignSelf: 'flex-start', paddingVertical: 4, paddingRight: 8 },
  backText: { color: palette.accent, fontSize: 14, fontWeight: '600' },
  content: { paddingHorizontal: spacing.lg, paddingBottom: spacing.xl, gap: spacing.lg },
  section: { gap: spacing.sm },
  sectionTitle: { color: palette.text, fontSize: 17, fontWeight: '600' },
  sectionCopy: { color: palette.textMuted, fontSize: 12 },
});

export function Section({ title, copy, children }) {
  return <View style={styles.section}>
    <Text style={[styles.sectionTitle, { color: palette.text }]}>{title}</Text>
    {copy ? <Text style={[styles.sectionCopy, { color: palette.textMuted }]}>{copy}</Text> : null}
    {children}
  </View>;
}
