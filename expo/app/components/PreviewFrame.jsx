import React from 'react';
import { Stack, useLocalSearchParams } from 'expo-router';
import { AppFrame } from '../../App';

// Exercise real native rotation. Never substitute window dimensions or synthetic
// safe areas for a fold. A preview route can pin an orientation for review.
export function PreviewFrame({ children, ...shell }) {
  const { orientation = process.env.EXPO_PUBLIC_PREVIEW_ORIENTATION } = useLocalSearchParams();
  const pinned = ['portrait', 'landscape_left', 'landscape_right'].includes(orientation);
  return <>
    {pinned ? <Stack.Screen options={{ orientation }} /> : null}
    <AppFrame {...shell}>{children}</AppFrame>
  </>;
}
