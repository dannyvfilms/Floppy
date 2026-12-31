// Development fixture selection for captures. The controller binds to loopback.
export async function nextComponentPreview(port, platform, visible) {
  const response = await fetch(
    `http://127.0.0.1:${port}/component/${platform}?visible=${encodeURIComponent(visible)}`,
  );
  return response.ok ? response.text() : null;
}
