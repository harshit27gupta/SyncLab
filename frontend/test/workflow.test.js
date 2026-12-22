import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  DEFAULT_CONFIG,
  imageCoordinates,
  replayConfig,
  traceFor,
  validateApk,
  validateConfig,
} from '../src/lib/workflow.js';

test('accepts only bounded APK files', () => {
  assert.equal(validateApk({ name: 'debug.apk', size: 12 }), null);
  assert.ok(validateApk({ name: 'debug.aab', size: 12 }));
  assert.ok(validateApk({ name: 'debug.apk', size: 0 }));
});

test('rejects proxy conflicts and invalid mutation paths', () => {
  assert.ok(validateConfig({ ...DEFAULT_CONFIG, upstream: '18777' }));
  assert.ok(validateConfig({ ...DEFAULT_CONFIG, method: 'POST', path: '/orders?key=1' }));
  assert.equal(validateConfig({ ...DEFAULT_CONFIG, method: 'POST' }), null);
});

test('historical reports never fall through to live trace', () => {
  const status = { mode: 'manual', events: [{ seq: 10 }], report: { post_events: [{ seq: 1 }] } };
  assert.deepEqual(traceFor(status, 'other', null), []);
  assert.deepEqual(traceFor(status, 'other', { post_events: [{ seq: 2 }] }), [{ seq: 2 }]);
  assert.deepEqual(traceFor(status, '', null), [{ seq: 10 }]);
  assert.deepEqual(traceFor({ ...status, mode: null }, '', null), [{ seq: 1 }]);
});

test('replay requires reset confirmation and a valid fault candidate', () => {
  const journey = { id: 'journey-id', candidates: [{ method: 'POST', path: '/orders' }] };
  assert.throws(() => replayConfig(DEFAULT_CONFIG, journey, 'fault', '0', false));
  assert.throws(() => replayConfig(DEFAULT_CONFIG, journey, 'fault', '1', true));
  assert.equal(replayConfig(DEFAULT_CONFIG, journey, 'fault', '0', true).reset_confirmed, true);
});

test('maps a scaled device image into bounded native coordinates', () => {
  const image = {
    naturalWidth: 1000,
    naturalHeight: 2000,
    getBoundingClientRect: () => ({ left: 100, top: 50, width: 200, height: 400 }),
  };
  assert.deepEqual(imageCoordinates(image, { clientX: 200, clientY: 250 }), { x: 500, y: 1000 });
  assert.deepEqual(imageCoordinates(image, { clientX: 300, clientY: 450 }), { x: 999, y: 1999 });
});
