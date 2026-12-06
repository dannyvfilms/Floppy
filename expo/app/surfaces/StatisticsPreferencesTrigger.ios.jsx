import React from "react";
import { StyleSheet, View } from "react-native";
import { GlassView, isLiquidGlassAvailable } from "expo-glass-effect";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { StatisticsPreferencesButton } from "../../../frontend/ui/StatisticsPreferences";

export default function StatisticsPreferencesTrigger({ palette, onPress }) {
  const { bottom, right } = useSafeAreaInsets();
  const glass = isLiquidGlassAvailable();
  const button = <StatisticsPreferencesButton palette={palette} onPress={onPress} glass={glass} />;
  return <View style={[styles.position, { bottom: Math.max(bottom, 16), right: Math.max(right, 16) }]}>
    {glass ? <GlassView isInteractive glassEffectStyle="regular" style={styles.glass}>{button}</GlassView> : button}
  </View>;
}

const styles = StyleSheet.create({
  position: { position: "absolute", zIndex: 10 },
  glass: { borderRadius: 24, overflow: "hidden" },
});
