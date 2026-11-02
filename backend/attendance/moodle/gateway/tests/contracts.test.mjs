import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const fixture = name => JSON.parse(readFileSync(new URL(`../../fixtures/contracts/${name}.json`, import.meta.url)));
const valid = fixture('valid');
const invalid = fixture('invalid');
assert.ok(valid.cases.length > 0 && invalid.cases.length > 0, 'fixtures must not be empty');

for (const [group, accepted] of [[valid, true], [invalid, false]]) {
  for (const item of group.cases) {
    test(`${accepted ? 'accept' : 'reject'} ${item.name}`, async () => {
      const contracts = await import('../contracts.mjs');
      assert.equal(contracts.PROTOCOL_VERSION, group.protocol_version);
      const original = structuredClone(item.payload);
      if (accepted) {
        const value = contracts[item.type](item.payload);
        assert.deepEqual(value, original, 'explicit nulls and fields round-trip');
        assert.deepEqual(contracts.validateContract(item.type, value), original);
        value.__mutated = true;
        assert.deepEqual(item.payload, original, 'constructor must not mutate or alias input');
      } else {
        assert.throws(() => contracts[item.type](item.payload), contracts.ContractError);
      }
    });
  }
}
