import React from 'react';
import { StyleSheet, Text } from 'react-native';
import { titleSizes as SIZES } from './textRoles';

// One title for every sheet, dialog, form bar and page. `size` names the job and
// the platform's text role decides how large and heavy it is (F-TYPE).

/**
 * The title every sheet, dialog and page draws. Presentation only: the caller owns the
 * colour, layout (`style`) and close control.
 */
export function Title({ children, color, size = 'dialog', level = 2, numberOfLines, style }) {
  return <Text role="heading" aria-level={level} numberOfLines={numberOfLines}
    style={[styles.title, SIZES[size], color ? { color } : null, style]}>{children}</Text>;
}

const styles = StyleSheet.create({ title: { fontWeight: '600' } });
