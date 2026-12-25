// Exercise the actual viewer loop with a deterministic clock and a fake CIP bridge.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {setImmediate} from 'node:timers/promises';
import {runInNewContext} from 'node:vm';

const html = readFileSync(new URL('../plcgb/viewer.html', import.meta.url), 'utf8');
const script = html.split('<script>')[1].split('</script>')[0];

test('live display paces fast replies and drops missed deadlines after a stall', async () => {
  const elements = {source: {textContent: 'LIVE CIP'}};
  const rates = Array.from(html.matchAll(/data-rate="(\d+)"/g), ([, rate]) =>
    ({dataset: {rate}, setAttribute() {}}));
  const draws = [], requests = [], timers = [];
  let now = 0;
  const ctx = {
    createImageData: (w, h) => ({data: new Uint8ClampedArray(w * h * 4)}),
    putImageData(image) {
      draws.push(now);
      assert.deepEqual([...image.data.slice(0, 4)], [201, 223, 160, 255]);
      if (draws.length === 5) elements.pause.onclick();
    },
  };
  const delays = [0, 8, 31, 301, 9, 5];
  runInNewContext(script, {
    window: {},
    document: {
      getElementById: id => elements[id] ??= {},
      querySelector: () => ({getContext: () => ctx}),
      querySelectorAll: selector => selector === '[data-rate]' ? rates : [],
    },
    performance: {now: () => now},
    setTimeout: (fn, delay) => timers.push(() => { now += delay; fn(); }),
    localStorage: {getItem: () => '20'},
    async fetch(path, {headers}) {
      assert.equal(headers['If-Match'], requests.length ? String(requests.length * 256) : undefined);
      requests.push(path);
      now += delays.shift();
      return {
        ok: true, arrayBuffer: async () => new ArrayBuffer(160 * 144),
        headers: {get: name => name === 'Command' ? String(requests.length * 256) : '0'},
      };
    },
  });
  async function tick() {
    assert.equal(timers.length, 1);
    timers.shift()();
    await setImmediate();
  }
  await setImmediate();
  assert.deepEqual(requests, ['/snapshot']);
  elements.pause.onclick();
  for (let i = 0; i < 4; i++) await tick();
  // Initial paused poll takes 16 ms. After the stall, allow at most 10% correction.
  assert.deepEqual(draws, [0, 66, 116, 417, 462]);
  assert.equal(elements.state.textContent, 'PAUSED');
  await tick();
  assert.equal(requests.length, 5);
  elements.step.onclick();
  await tick();
  assert.equal(draws.length, 6);
  assert.equal(requests.length, 6);
  assert.equal(elements.state.textContent, 'PAUSED');
});
