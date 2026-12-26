import React from 'react';
import { CoverEditor } from '../../../frontend/ui/ArtworkPicker.jsx';
import { renderBrowseSheet } from '../components/AdaptivePresentationSheet';
import { pickCoverImage } from '../data/imagePicker';

/** The shared cover editor in the app's sheet, with the device's photo picker. */
export function CoverDialog({ palette, ...props }) {
  return <CoverEditor {...props} renderSheet={renderBrowseSheet} chooseImage={pickCoverImage}
    palette={{ ...palette, radius: 8, radiusSmall: 6, accentText: palette.accentContrast }} />;
}
