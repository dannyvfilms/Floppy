// Alpha stops shared by the web and native Media Story backdrops.
// The artwork's downward dissolve is Media Details' curve (DetailBackdrop).
export const ART_FALL = [[0, 1], [0.38, 1], [0.5, 0.85], [0.62, 0.6], [0.74, 0.35], [0.87, 0.15], [1, 0]];
// Wide screens: the artwork eases in from the left, out of the headline column.
export const ART_FEATHER = [[0, 0], [0.08, 0.14], [0.18, 0.55], [0.34, 1], [1, 1]];

// The frame has a hard top edge under the section heading and eases out into the page.
export const FRAME_FALL = [[0, 1], [0.58, 1], [0.75, 0.68], [0.9, 0.25], [1, 0]];
