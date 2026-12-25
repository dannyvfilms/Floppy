// Wait for Django's autoreloader before refreshing a page after a Python edit.
(async () => {
  let last;
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  while (true) {
    try {
      const response = await fetch('/__replica/version', { cache: 'no-store' });
      if (!response.ok) return;
      const { id, python } = await response.json();
      if (last && last !== id) {
        if (python) await wait(2000);
        if ((await fetch('/health/', { cache: 'no-store' })).ok) {
          location.reload();
          return;
        }
      } else {
        last = id;
      }
    } catch {
      // Another save can fix a syntax error while the server is restarting.
    }
    await wait(1000);
  }
})();
