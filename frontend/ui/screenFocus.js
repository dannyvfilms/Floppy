import { createContext, useContext } from 'react';

// False inside a screen kept mounted under another one (native retained history).
// Browsers keep pages apart themselves, so the default is always true.
export const ScreenFocusContext = createContext(true);

export function useScreenFocused() {
  return useContext(ScreenFocusContext);
}
