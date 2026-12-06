import React from "react";
import { StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { StatisticsPreferencesButton } from "../../../frontend/ui/StatisticsPreferences";

export default function StatisticsPreferencesTrigger({ palette, onPress }) {
  const { bottom, right } = useSafeAreaInsets();
  return <View style={[styles.position, { bottom: Math.max(bottom, 16), right: Math.max(right, 16) }]}>
    <StatisticsPreferencesButton palette={palette} onPress={onPress} />
  </View>;
}

const styles = StyleSheet.create({ position: { position: "absolute", zIndex: 10 } });
