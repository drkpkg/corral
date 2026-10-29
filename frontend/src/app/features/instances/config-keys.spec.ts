import { ConfigKey } from '../../core/api-types';
import { describeKeys } from './config-keys';

function key(name: string, description = name): ConfigKey {
  return { key: name, section: 's', type: 'string', description, default: null, condition: null, live: true };
}

describe('describeKeys', () => {
  const about = describeKeys([
    key('limits.cpu'), key('user.*', 'free'), key('user.user-data', 'cloud-init'),
    key('volatile.<name>.hwaddr'), key('linux.sysctl.*'),
  ]);

  it('finds exact keys before patterns', () => {
    expect(about('limits.cpu')?.key).toBe('limits.cpu');
    expect(about('user.user-data')?.description).toBe('cloud-init');
    expect(about('user.anything.else')?.description).toBe('free');
  });

  it('reads <name> as one segment and * as the rest', () => {
    expect(about('volatile.eth0.hwaddr')?.key).toBe('volatile.<name>.hwaddr');
    expect(about('volatile.eth0.x.hwaddr')).toBeNull();
    expect(about('linux.sysctl.net.ipv4.ip_forward')?.key).toBe('linux.sysctl.*');
  });

  it('knows nothing about a key Incus does not document', () => {
    expect(about('limits.cpux')).toBeNull();
    expect(about('limitsXcpu')).toBeNull();
  });
});
