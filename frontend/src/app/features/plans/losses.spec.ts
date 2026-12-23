import { PlanAction } from '../../core/api-types';
import { losses } from './losses';

const action = (name: string, target: string, params: PlanAction['params'] = {}): PlanAction =>
  ({ action: name, target, summary: '', timeout: 60, params });

describe('what a delete plan destroys', () => {
  it('is every instance, volume and route it deletes, and none of its other steps', () => {
    expect(losses([
      action('remove-route', 'ingress-gb-caddy-1', { host: 'shop.example.test' }),
      action('stop-instance', 'shop-web-1'),
      action('delete-instance', 'shop-web-1'),
      action('delete-volume', 'shop-data'),
      action('verify-released', 'shop'),
    ])).toEqual([
      { kind: 'instance', name: 'shop-web-1' },
      { kind: 'volume', name: 'shop-data' },
      { kind: 'route', name: 'shop.example.test' },
    ]);
  });

  it('is nothing for a plan that only creates', () => {
    expect(losses([action('create-instance', 'shop-web-1'), action('write-route', 'ingress-gb-caddy-1', { host: 'shop.example.test' })])).toEqual([]);
  });
});
