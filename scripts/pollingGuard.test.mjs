// Every "check again in a while" goes through frontend/ui/poller.mjs, so one
// place decides when a page may send traffic. See docs/architecture/live-updates.md.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import test from 'node:test';

// A repeating timer that is not a server check, or an older checker that
// already has a bound. Give the reason; remove the line when it moves over.
const ALLOWED = {
  'frontend/ui/ArtworkPicker.web.jsx': 'waits for typing to stop',
  'src/templates/app/components/_release_year_fetch_js.html': 'one delayed load, not a loop',
  'src/templates/app/components/role_leaders.html': 'waits for choices to settle',
  'frontend/ui/DateTimePicker.jsx': 'clock on screen, no request',
  'frontend/ui/PlaybackCard.jsx': 'progress bar on screen, no request',
  'frontend/ui/mountHistoryFeed.jsx': 'one delayed refresh, not a loop',
  'frontend/ui/useDeferredYoutubeWatch.js': 'ends after 30 seconds',
  'src/static/js/date-range.js': 'ends with the Statistics refresh',
  'src/templates/app/components/_scrollable_row_js.html': 'progress bar on screen, no request',
  'src/templates/users/components/provider_import.html': 'Storyteller sign-in on the pre-React page',
  'src/templates/users/providers/mal_sync.html': 'ends with the MyAnimeList sync',
};
const LOOPS = [
  /\bsetInterval\(/,
  /hx-trigger=(["'])(?:(?!\1)[\s\S])*\bevery\s+[\d{]/,
  /setTimeout\((?:\(\)\s*=>\s*)?(?:this\.)?(?:poll|load|tick|check|refresh)\w*\b/i,
];

const files = execFileSync('git', ['ls-files', '--cached', '--others', '--exclude-standard', 'frontend', 'expo/app', 'src/static/js', 'src/templates'], { encoding: 'utf8' })
  .split('\n')
  .filter(name => /\.(jsx?|mjs|html)$/.test(name) && !/\.test\.|selfcheck|libraries\/|frontend\/ui\/poller\.mjs/.test(name));

function loopsIn(name) {
  let text;
  try { text = readFileSync(name, 'utf8'); } catch { return false; } // deleted, not yet committed
  return LOOPS.some(pattern => pattern.test(text));
}

test('no page polls with its own timer', () => {
  const found = files.filter(loopsIn);
  assert.deepEqual(found.filter(name => !(name in ALLOWED)), [],
    'use usePoller (React, Expo) or data-live-poll (templates); see docs/architecture/live-updates.md');
  assert.deepEqual(Object.keys(ALLOWED).filter(name => !found.includes(name)), [],
    'these no longer need an exception; remove them from ALLOWED');
});
