import React from 'react';
import { Pressable, Text } from 'react-native';
import { GlassView } from 'expo-glass-effect';

// Also draws the sheet's Back control (C-SHEET-NAV), which passes its own glyph and name.
export function SheetCloseButton({ onPress, color, children, accessibilityLabel = 'Close sheet' }) {
  // The Duo's native rail controls are 48 points; other platforms keep their own control sizing.
  return <GlassView isInteractive glassEffectStyle="regular" style={{ borderRadius: 24, overflow: 'hidden' }}>
    <Pressable accessibilityRole="button" accessibilityLabel={accessibilityLabel} onPress={onPress}
      style={{ width: 48, height: 48, alignItems: 'center', justifyContent: 'center' }}>
      {children || <Text style={{ color, fontSize: 28, lineHeight: 32 }}>×</Text>}
    </Pressable>
  </GlassView>;
}
