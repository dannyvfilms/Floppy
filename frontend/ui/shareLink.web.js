// Web: browsers without a share sheet (most desktops) copy the link instead.
export async function shareLink(url) {
  const absolute = new URL(url, window.location.origin).href;
  if (navigator.share) {
    try {
      await navigator.share({ url: absolute });
      return 'shared';
    } catch (error) {
      if (error?.name === 'AbortError') return 'cancelled';
    }
  }
  await navigator.clipboard.writeText(absolute);
  return 'copied';
}
