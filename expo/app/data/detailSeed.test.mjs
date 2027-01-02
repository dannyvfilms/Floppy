import { strict as assert } from 'node:assert';
import { test } from 'node:test';
import { detailSeed } from './detailSeed.mjs';
import { PENDING, settleWithin } from './settleWithin.mjs';
import { routeCardHref } from './serverCardCore.js';

const card = { href: '/details/tmdb/movie/1/x?next=1', title: 'Arrival', image: { src: 'poster.jpg' } };

test('a card names only its own title page', () => {
  assert.deepEqual(detailSeed(card, '/details/tmdb/movie/1/x'), { title: 'Arrival', image: { src: 'poster.jpg' } });
  assert.equal(detailSeed(card, '/details/tmdb/movie/2/y'), null);
  assert.equal(detailSeed({ href: card.href }, '/details/tmdb/movie/1/x'), null);
});

test('opening a card carries its title and poster, and a different link carries neither', () => {
  const calls = [];
  const navigate = (screen, params) => calls.push(params);
  routeCardHref(card.href, navigate, card);
  routeCardHref('/details/tmdb/tv/9/other', navigate, card);
  assert.equal(calls[0].seed.title, 'Arrival');
  assert.deepEqual(calls[1], { href: '/details/tmdb/tv/9/other' });
});

test('an extra that is late is reported as pending, and one in time is returned', async () => {
  assert.equal(await settleWithin(Promise.resolve('here'), 50), 'here');
  assert.equal(await settleWithin(new Promise(() => {}), 5), PENDING);
});

test('a failed state read is unknown tracking, never an untracked title', async () => {
  const { trackingUnknown } = await import('./detailTransportCore.js');
  const failed = status => ({ status: 'rejected', reason: Object.assign(new Error('x'), status ? { status } : {}) });
  assert.equal(trackingUnknown(failed()), true);
  assert.equal(trackingUnknown(failed(503)), true);
  assert.equal(trackingUnknown(failed(404)), false);
  assert.equal(trackingUnknown({ status: 'fulfilled', value: { tracked: false } }), false);
});
