import { setLang } from '../../core/i18n';
import { appliesTo, emptyAdvanced, incusOf } from './advanced';
import { DESKTOP_SCRIPT, desktopImage, desktopIncus } from './desktop';
import { gpuOf, gpuTypes, imageOf, oneServiceManifest } from './new-instance';

const DRAFT = {
  name: 'wiki', project: 'default', member: 'node01', type: 'container' as const,
  image: 'images:debian/13', cpu: 2, memory: '1GiB', disk: '8GiB',
};

describe('the new-instance form', () => {
  it('writes a one-service manifest', () => {
    expect(oneServiceManifest(DRAFT)).toBe(`apiVersion: corral/v1
kind: Stack
metadata:
  name: wiki
  project: default
spec:
  placement: {member: node01}
  services:
    app:
      type: container
      image: {incus: "images:debian/13"}
      resources: {cpu: 2, memory: 1GiB, disk: 8GiB}
`);
  });

  it('writes the chosen GPU as the manifest\'s gpu field', () => {
    const vm = { ...DRAFT, type: 'vm' as const, gpu: { type: 'mdev' as const, pci: '0000:01:00.0', mdev: 'i915-GVTg_V5_4' } };
    expect(oneServiceManifest(vm)).toContain(
      '      resources: {cpu: 2, memory: 1GiB, disk: 8GiB}\n      gpu: {type: mdev, pci: "0000:01:00.0", mdev: "i915-GVTg_V5_4"}\n');
    expect(oneServiceManifest({ ...DRAFT, gpu: null })).not.toContain('gpu:');
  });

  it('offers a card only as what it and the instance can take', () => {
    const card = { pci: '0000:01:00.0', vendor: null, product: null, driver: 'xe', render: 'renderD128',
                   sriov: { enabled: 0, maximum: 7 }, mdev: {}, holders: [] };
    expect(gpuTypes('vm', card)).toEqual(['physical', 'native-context']);
    expect(gpuTypes('container', card)).toEqual(['physical', 'mig']);
    expect(gpuTypes('vm', null)).toEqual([]);
    const choice = { pci: '0000:01:00.0', type: 'native-context' as const, mdev: 'x', mig: '' };
    expect(gpuOf('vm', choice)).toEqual({ type: 'native-context', pci: '0000:01:00.0' });
    expect(gpuOf('container', choice)).toBeNull();
    expect(gpuOf('vm', { ...choice, pci: '' })).toBeNull();
  });

  it('tells an OCI reference from an Incus one', () => {
    expect(imageOf('docker.io/library/nginx:1.27')).toEqual({ oci: 'docker.io/library/nginx:1.27' });
    expect(imageOf('images:alpine/3.22')).toEqual({ incus: 'images:alpine/3.22' });
    expect(oneServiceManifest({ ...DRAFT, image: 'docker.io/library/nginx:1.27' }))
      .toContain('image: {oci: "docker.io/library/nginx:1.27"}');
  });
});

describe('a desktop in the browser', () => {
  const gpu = { type: 'physical' as const, pci: '0000:01:00.0' };

  it('adds the secret, the script, the route and the ready probe, and opens the GPU to video', () => {
    const manifest = oneServiceManifest({ ...DRAFT, image: 'images:ubuntu/26.04/cloud', gpu, desktop: true });
    expect(manifest).toContain('spec:\n  placement: {member: node01}\n  secrets:\n    desktop-password: {provided: true}\n  services:\n');
    expect(manifest).toContain('      gpu: {type: physical, pci: "0000:01:00.0", gid: 44, mode: "0660"}\n');
    expect(manifest).toContain('        - path: /usr/local/sbin/corral-desktop\n          mode: "0755"\n          content: |\n            #!/bin/sh\n');
    expect(manifest).toContain('content: "${secret:desktop-password}"');
    expect(manifest).toContain('- {host: "wiki.${cluster.domain}", port: 8444, websocket: true, display: kasmvnc}');
    expect(manifest).toContain('ready: {exec: [systemctl, is-active, --quiet, corral-desktop], timeout: 20m}');
    expect(oneServiceManifest({ ...DRAFT, gpu })).not.toContain('gid:');
  });

  it('keeps the script free of the manifest\'s interpolation', () => {
    expect(DESKTOP_SCRIPT).not.toContain('${');
    expect(DESKTOP_SCRIPT).toContain(String.raw`printf '%s\n%s\n'`);
  });

  it('takes the cloud variant of a Debian or Ubuntu image, and nothing else', () => {
    expect(desktopImage('images:ubuntu/26.04')).toBe('images:ubuntu/26.04/cloud');
    expect(desktopImage(' images:debian/13/cloud ')).toBe('images:debian/13/cloud');
    expect(desktopImage('images:alpine/3.22')).toBeNull();
    expect(desktopImage('docker.io/library/nginx:1.27')).toBeNull();
  });

  it('runs the script through cloud-init, and refuses a user-data of the user\'s own', () => {
    expect(desktopIncus({ config: { 'security.nesting': 'true' } })).toEqual({ config: {
      'security.nesting': 'true', 'cloud-init.user-data': '#cloud-config\nruncmd:\n  - [/usr/local/sbin/corral-desktop]\n' } });
    expect(desktopIncus({ config: { 'cloud-init.user-data': '#cloud-config\n' } })).toContain('user-data');
  });
});

describe('the advanced options', () => {
  beforeEach(() => setLang('es'));

  it('go to the manifest as incus config and devices, a script as a block', () => {
    const manifest = oneServiceManifest(DRAFT, {
      config: { 'security.nesting': 'true', 'cloud-init.user-data': '#cloud-config\npackages: [curl]\n' },
      devices: { web: { type: 'proxy', listen: 'tcp:0.0.0.0:8080', connect: 'tcp:127.0.0.1:80' } },
    });
    expect(manifest.endsWith(`      resources: {cpu: 2, memory: 1GiB, disk: 8GiB}
      incus:
        config:
          "security.nesting": "true"
          "cloud-init.user-data": |
            #cloud-config
            packages: [curl]
        devices:
          "web":
            "type": "proxy"
            "listen": "tcp:0.0.0.0:8080"
            "connect": "tcp:127.0.0.1:80"
`)).toBe(true);
  });

  it('keep a literal ${ from being interpolated', () => {
    expect(oneServiceManifest(DRAFT, { config: { 'user.motd': 'hi ${USER}' } })).toContain('"user.motd": "hi $${USER}"');
  });

  it('come only from what the form set, for the chosen type', () => {
    const draft = { ...emptyAdvanced(), nesting: true, secureboot: false };
    expect(incusOf('container', draft)).toEqual({ config: { 'security.nesting': 'true' } });
    expect(incusOf('vm', draft)).toEqual({ config: { 'security.secureboot': 'false' } });
    expect(incusOf('container', emptyAdvanced())).toBeNull();
  });

  it('refuse what the schema refuses, and malformed devices', () => {
    const config = (key: string) => ({ ...emptyAdvanced(), config: [{ key, value: 'x' }] });
    expect(incusOf('container', config('security.privileged'))).toContain('security.privileged');
    expect(incusOf('container', config('limits.memory'))).toContain('limits.memory');
    expect(incusOf('container', config('user.corral.stack'))).toContain('user.corral.stack');
    const device = (name: string, options: string) =>
      ({ ...emptyAdvanced(), devices: [{ name, type: 'disk', options, original: null }] });
    expect(incusOf('container', device('root', 'path=/'))).toContain('root');
    expect(incusOf('container', device('data', 'source /srv'))).toContain('clave=valor');
    expect(incusOf('container', device('data', 'source=/srv\npath=/d'))).toEqual(
      { devices: { data: { type: 'disk', source: '/srv', path: '/d' } } });
  });

  it('show only the keys Incus documents for the type', () => {
    const key = (condition: string | null) =>
      ({ key: 'k', section: '', type: null, description: '', default: null, condition, live: false });
    expect(appliesTo(key('virtual machine'), 'container')).toBe(false);
    expect(appliesTo(key('unprivileged container'), 'vm')).toBe(false);
    expect(appliesTo(key('container or virtual machine'), 'vm')).toBe(true);
    expect(appliesTo(key(null), 'vm')).toBe(true);
  });
});
