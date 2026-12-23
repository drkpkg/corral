import { RestoreTarget, RestoreTargetVolume } from '../../core/api-types';
import {
  complete,
  emptyMap,
  faults,
  fillByName,
  offered,
  orderTargets,
  refused,
  restoreRequest,
  tooFew,
  tooSmall,
  unknownSpool,
} from './restore-map';

const volume = (name: string, size: string): RestoreTargetVolume => ({ name, size, pool: 'corral' });

const SOURCES = [{ name: 'data', size: '2GiB' }, { name: 'cache', size: '512MiB' }];
const VOLUMES = [volume('data', '2GiB'), volume('cache', '1GiB'), volume('media', '10GiB')];

describe('a restore volume map', () => {
  it('starts with no row set, so nothing is replaced by default', () => {
    expect(emptyMap(SOURCES)).toEqual({ data: '', cache: '' });
    expect(complete(SOURCES, VOLUMES, emptyMap(SOURCES))).toBe(false);
  });

  it('fills by name only the unset rows whose volume exists, fits and is free', () => {
    expect(fillByName(SOURCES, VOLUMES, emptyMap(SOURCES))).toEqual({ data: 'data', cache: 'cache' });
    // A row the operator set stays, and the volume it took is not given to its namesake.
    expect(fillByName(SOURCES, VOLUMES, { data: 'cache', cache: '' })).toEqual({ data: 'cache', cache: '' });
    expect(fillByName(SOURCES, [volume('data', '1GiB'), volume('other', '1GiB')], emptyMap(SOURCES)))
      .toEqual({ data: '', cache: '' });
  });

  it('calls a volume too small only when both sizes were read', () => {
    expect(tooSmall(SOURCES[0], volume('data', '1GiB'))).toBe(true);
    expect(tooSmall(SOURCES[0], volume('data', '2048MiB'))).toBe(false);
    expect(tooSmall(SOURCES[0], volume('data', 'some'))).toBe(false);
    expect(tooSmall({ name: 'data', size: '' }, volume('data', '1MiB'))).toBe(false);
  });

  it('names what is wrong with each row', () => {
    expect(faults(SOURCES, VOLUMES, { data: 'media', cache: '' })).toEqual({ data: null, cache: 'unset' });
    expect(faults(SOURCES, VOLUMES, { data: 'media', cache: 'media' })).toEqual({ data: 'shared', cache: 'shared' });
    expect(faults(SOURCES, VOLUMES, { data: 'cache', cache: 'old' })).toEqual({ data: 'small', cache: 'gone' });
  });

  it('is complete only when every volume goes to a different one that holds it', () => {
    expect(complete(SOURCES, VOLUMES, { data: 'media', cache: 'cache' })).toBe(true);
    expect(complete(SOURCES, VOLUMES, { data: 'media', cache: 'media' })).toBe(false);
    expect(complete(SOURCES, VOLUMES, { data: 'cache', cache: 'data' })).toBe(false);
    expect(complete([], VOLUMES, {})).toBe(false);
  });

  it('sends every volume of the backup and nothing else', () => {
    expect(restoreRequest('b1', SOURCES, { data: 'media', cache: 'cache', stale: 'data' }))
      .toEqual({ backup: 'b1', volumes: { data: 'media', cache: 'cache' } });
  });

  it('asks to go on without the spool only when it is told to', () => {
    const request = restoreRequest('b1', SOURCES, { data: 'data', cache: 'cache' });
    expect(request).toEqual({ backup: 'b1', volumes: { data: 'data', cache: 'cache' } });
    expect('accept_unknown_spool' in request).toBe(false);
    expect(restoreRequest('b1', SOURCES, { data: 'data', cache: 'cache' }, true))
      .toEqual({ backup: 'b1', volumes: { data: 'data', cache: 'cache' }, accept_unknown_spool: true });
  });

  it('reads from a refusal that the spool is the unknown, and from nothing else', () => {
    const refusal = (spool: unknown) => ({ status: 409, error: { title: 'Plan refused', problems: ['x'], spool } });
    const unknown = { member: 'node01', volume: null, needed: 4096, free: null, accepted: false };
    expect(unknownSpool(refusal(unknown))).toEqual(unknown);
    expect(unknownSpool(refusal({ ...unknown, volume: 'corral/spool' }))?.volume).toBe('corral/spool');
    // Space that was read and is too small is not something to go past.
    expect(unknownSpool(refusal({ ...unknown, volume: 'corral/spool', free: 1000 }))).toBeNull();
    // Nothing left to import spools nothing.
    expect(unknownSpool(refusal({ ...unknown, needed: 0 }))).toBeNull();
    // A refusal that got no further than the request carries no spool.
    expect(unknownSpool(refusal(undefined))).toBeNull();
    expect(unknownSpool({ status: 409, error: { title: 'Plan refused', problems: ['ask again with accept_unknown_spool'] } }))
      .toBeNull();
    expect(unknownSpool(new Error('network'))).toBeNull();
    expect(unknownSpool(null)).toBeNull();
  });

  it('offers a restore for a backup that is whole on its target, and for no other', () => {
    expect(offered({ status: 'stored' })).toBe(true);
    expect(offered({ status: 'readable' })).toBe(true);
    expect(offered({ status: 'running' })).toBe(false);
    expect(offered({ status: 'failed' })).toBe(false);
    expect(offered({ status: 'unknown' })).toBe(false);
  });

  it('shows no form when the API gives a reason, even for a backup that is restorable', () => {
    // No recovery key: the backup is complete, and the API still says why it cannot be restored.
    expect(refused({ backup: { restorable: true }, refusal: 'This corral has no recovery key.' })).toBe(true);
    expect(refused({ backup: { restorable: false }, refusal: 'It has no id map.' })).toBe(true);
    expect(refused({ backup: { restorable: false }, refusal: null })).toBe(true);
    expect(refused({ backup: { restorable: true }, refusal: null })).toBe(false);
  });

  it('says that a stack with fewer volumes than the backup cannot take it', () => {
    expect(tooFew(SOURCES, [volume('data', '2GiB')])).toBe(true);
    expect(tooFew(SOURCES, [])).toBe(true);
    expect(tooFew(SOURCES, VOLUMES)).toBe(false);
    expect(tooFew(SOURCES, VOLUMES.slice(0, 2))).toBe(false);
  });

  it('lists the stack the backup came from first', () => {
    const target = (stack: string, same = false) => ({ stack, same }) as RestoreTarget;
    expect(orderTargets([target('alpha'), target('shop', true), target('beta')]).map((t) => t.stack))
      .toEqual(['shop', 'alpha', 'beta']);
  });
});
