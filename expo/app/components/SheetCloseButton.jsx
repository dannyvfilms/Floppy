import React from 'react';
import { Text, View } from 'react-native';
import { Button } from '../../../frontend/ui/Button';

// Native Liquid Glass is iOS-only; use a conventional surface on Android and web.
// Also draws the sheet's Back control (C-SHEET-NAV), which passes its own glyph and name.
export function SheetCloseButton({ onPress, color, children, accessibilityLabel = 'Close sheet' }) {
  return <View>
    <Button iconOnly diameter={44} tone="surface" palette={{ radius: 22 }}
      accessibilityLabel={accessibilityLabel} onPress={onPress}>
      {children || <Text style={{ color, fontSize: 28, lineHeight: 32 }}>×</Text>}
    </Button>
  </View>;
}
