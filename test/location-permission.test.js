import assert from 'node:assert/strict';
import test from 'node:test';

import { mayLocateOnOpen } from '../js/location-permission.js';

test('startup locating runs only for an existing grant', async () => {
  const permission = state => ({ query: async () => ({ state }) });

  assert.equal(await mayLocateOnOpen(permission('granted')), true);
  assert.equal(await mayLocateOnOpen(permission('prompt')), false);
  assert.equal(await mayLocateOnOpen(permission('denied')), false);
  assert.equal(await mayLocateOnOpen(null), false);
  assert.equal(await mayLocateOnOpen({ query: async () => { throw new Error('unsupported'); } }), false);
});
