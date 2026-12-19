import { useEffect } from 'react';
import { ActivityIndicator, View } from 'react-native';
import { router, useLocalSearchParams } from 'expo-router';
import { palette } from '../theme';

export default function NowPlayingLink() {
  const { session } = useLocalSearchParams();
  useEffect(() => {
    router.replace({ pathname: '/', params: { playbackSession: String(session || '') } });
  }, [session]);
  return <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', backgroundColor: palette.background }}>
    <ActivityIndicator color={palette.accentStrong} accessibilityLabel="Opening Now Playing" />
  </View>;
}
