import React from "react";
import { StyleSheet, View } from "react-native";
import { GlassView, isLiquidGlassAvailable } from "expo-glass-effect";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { FloatingActionButton } from "../../../frontend/ui/FloatingActionButton";

// iOS variant of FloatingActionTrigger: on Liquid Glass systems the
// button itself is transparent and the glass surface behind it is the
// visible disc, matching the Statistics preferences trigger.
export default function FloatingActionTrigger({ palette, icon, label, onPress, testID }) {
  const { bottom } = useSafeAreaInsets();
  const glass = isLiquidGlassAvailable();
  const button = <FloatingActionButton palette={palette} icon={icon} label={label}
    onPress={onPress} testID={testID} glass={glass} />;
  // Screen places floating controls inside NativeShell’s side insets. Only the scroll surface bleeds.
  return <View style={[styles.position, { bottom: Math.max(bottom, 16), right: 16 }]}>
    {glass ? <GlassView isInteractive glassEffectStyle="regular" style={styles.glass}>{button}</GlassView> : button}
  </View>;
}

const styles = StyleSheet.create({
  position: { position: "absolute", zIndex: 10 },
  glass: { borderRadius: 24, overflow: "hidden" },
});
