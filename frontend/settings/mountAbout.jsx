import React, { useEffect } from 'react';
import { mountRoot } from './root';

const SEEN_RELEASE_KEY = 'floppy_seen_release';
const BANNER_AUTO_HIDE_MS = 8000;

function initialBannerVisible(tag) {
  try {
    const seen = localStorage.getItem(SEEN_RELEASE_KEY);
    if (seen === tag) return false;
    // Announce a release once: remember it as soon as it is shown, so no other
    // page or reload shows it again even if it is never dismissed.
    localStorage.setItem(SEEN_RELEASE_KEY, tag || '');
    return seen !== null;
  } catch (error) {
    return false;
  }
}

// The update notice uses the app's shared toast (the same outlet Django messages and
// Statistics use) instead of an on-page element: it shows once per release, then hides.
function UpdateBanner({ props }) {
  useEffect(() => {
    if (!initialBannerVisible(props.releaseTag)) return;
    if (typeof window.showTrackToast !== 'function') return;
    window.showTrackToast({
      message: String(props.labels.updated || '').replace('{tag}', props.releaseTag),
      type: 'info',
      duration: BANNER_AUTO_HIDE_MS,
      action: props.whatsNewUrl ? { label: props.labels.whatsNew, href: props.whatsNewUrl } : null,
    });
  }, [props.releaseTag]);
  return null;
}

export function mountAboutCard(host, props) {
  return mountRoot(host, <UpdateBanner props={props} />);
}
