import React from "react";
import FloatingActionTrigger from "./FloatingActionTrigger.ios";
import { actionIcons } from "../../../frontend/ui/actionIcons";

// Statistics keeps its historical trigger name; the placement and glass
// handling now live in the generic FloatingActionTrigger.
export default function StatisticsPreferencesTrigger({ palette, onPress }) {
  return <FloatingActionTrigger palette={palette} icon={actionIcons.verticalSliders}
    label="Statistics preferences" testID="stats-preferences-trigger" onPress={onPress} />;
}
