import { useEffect, useState } from 'react';
import { useColorScheme } from 'react-native';
import { DARK, LIGHT, getTheme, subscribeTheme, translucentOver } from '../themeState';

// How solid the floating search bar is.
const BAR_ALPHA = 0.3;

// The theme's colours as literals, which gradients and mixing need (system
// themes otherwise give dynamic colours).
function useLiteralTokens() {
  const scheme = useColorScheme();
  const [theme, setTheme] = useState(getTheme);
  useEffect(() => subscribeTheme(() => setTheme(getTheme())), []);
  if (theme.theme === 'system') return scheme === 'light' ? LIGHT : DARK;
  return theme.tokens;
}

export function useEdgeColor() {
  return useLiteralTokens().background;
}

export function useFloatingBarColor() {
  const tokens = useLiteralTokens();
  return translucentOver(tokens.surface, tokens.background, BAR_ALPHA);
}
