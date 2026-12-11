import React from "react";
import { StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { FloatingActionButton } from "../../../frontend/ui/FloatingActionButton";

// The native corner placement for a FloatingActionButton: clear of the
// home indicator and the side safe area. Pages render it through the
// Screen `floating` slot so it floats over the scroll content; the iOS
// variant adds the Liquid Glass surface.
export default function FloatingActionTrigger({ palette, icon, label, onPress, testID }) {
  const { bottom, right } = useSafeAreaInsets();
  return <View style={[styles.position, { bottom: Math.max(bottom, 16), right: Math.max(right, 16) }]}>
    <FloatingActionButton palette={palette} icon={icon} label={label} onPress={onPress} testID={testID} />
  </View>;
}

const styles = StyleSheet.create({ position: { position: "absolute", zIndex: 10 } });
