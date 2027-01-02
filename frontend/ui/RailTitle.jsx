import React from 'react';
import { StyleSheet, Text } from 'react-native';

/**
 * The heading every Home row and shelf uses: 18px, 16px on phones.
 * Rail draws its row titles with it; Now Playing uses it for its own heading.
 */
// `plain` leaves the heading role to a wrapper, for a title that is also a button.
export function RailTitle({ children, color, compact = false, plain = false, style }) {
  return <Text role={plain ? undefined : 'heading'} aria-level={plain ? undefined : 3} numberOfLines={1}
    style={[styles.title, compact && styles.compact, { color }, style]}>{children}</Text>;
}

const styles = StyleSheet.create({
  // One-line text is cut at its line box, so the line leaves room for the tails of g, p and y.
  title: { fontSize: 18, fontWeight: '600', lineHeight: 24, flexShrink: 0.2, minWidth: 0 },
  compact: { fontSize: 16, lineHeight: 21.6 },
});
