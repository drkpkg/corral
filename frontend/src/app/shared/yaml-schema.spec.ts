import schema from '../../../../schema/stack.v1.json';
import { schemaOptions, yamlContext } from './yaml-schema';

const ROOT = schema as Record<string, unknown>;

/** The context at the `¦` in `doc`. */
function at(doc: string) {
  const offset = doc.indexOf('¦');
  return yamlContext(doc.replace('¦', ''), offset);
}

function labels(doc: string): string[] {
  const context = at(doc);
  return context ? schemaOptions(ROOT, context).map((o) => o.label) : [];
}

const HEAD = `apiVersion: corral/v1
kind: Stack
metadata:
  name: demo
  project: default
spec:
  placement: {group: default}
`;

describe('where the cursor is in a manifest', () => {
  it('reads the path of keys and list items above it', () => {
    expect(at(`${HEAD}  services:\n    web:\n      ¦`)).toMatchObject({ path: ['spec', 'services', 'web'], kind: 'key', prefix: '' });
    expect(at(`${HEAD}  services:\n    web:\n      files:\n        - path: /a\n          co¦`)).toMatchObject({
      path: ['spec', 'services', 'web', 'files', 0],
      prefix: 'co',
      siblings: ['path'],
    });
  });

  it('knows a value from a key', () => {
    expect(at(`${HEAD}  services:\n    web:\n      update: bl¦`)).toMatchObject({
      path: ['spec', 'services', 'web'],
      kind: 'value',
      key: 'update',
      prefix: 'bl',
    });
  });

  it('offers nothing inside a block scalar, a comment or a flow collection', () => {
    expect(at(`${HEAD}  services:\n    web:\n      files:\n        - path: /a\n          content: |\n            ¦`)).toBeNull();
    expect(at(`metadata:\n  name: demo # na¦`)).toBeNull();
    expect(at(`spec:\n  placement: {gr¦`)).toBeNull();
  });

  it('skips a block scalar body that looks like keys', () => {
    const doc = `${HEAD}  services:\n    web:\n      files:\n        - path: /a\n          content: |\n            image: x\n      ¦`;
    expect(at(doc)).toMatchObject({ path: ['spec', 'services', 'web'], siblings: ['files'] });
  });

  it('counts keys below the cursor as present, and none from another list item', () => {
    expect(at(`${HEAD}  services:\n    web:\n      ¦\n      image: {oci: a/b:1}\n    db:\n      type: vm`)).toMatchObject({
      siblings: ['image'],
    });
    expect(at(`${HEAD}  services:\n    web:\n      files:\n        - path: /a\n        - ¦`)).toMatchObject({
      path: ['spec', 'services', 'web', 'files', 0],
      siblings: [],
    });
  });
});

describe('what the manifest schema offers there', () => {
  it('offers the top-level keys', () => {
    expect(labels('¦')).toEqual(['apiVersion', 'kind', 'metadata', 'spec']);
    expect(labels('apiVersion: corral/v1\n¦')).toEqual(['kind', 'metadata', 'spec']);
  });

  it('follows $ref and additionalProperties into a service, required keys first', () => {
    const options = schemaOptions(ROOT, at(`${HEAD}  services:\n    web:\n      ¦`)!);
    expect(options.slice(0, 2).map((o) => o.label)).toEqual(['image', 'resources']);
    expect(options.map((o) => o.label)).toContain('probes');
    expect(options.find((o) => o.label === 'resources')).toMatchObject({ shape: 'object', detail: 'live', required: true });
    expect(options.find((o) => o.label === 'routes')).toMatchObject({ shape: 'array' });
    expect(options.find((o) => o.label === 'update')?.info).toMatch(/replace/);
  });

  it('spreads oneOf branches: an image is oci or incus, a probe is http, tcp or exec', () => {
    expect(labels(`${HEAD}  services:\n    web:\n      image:\n        ¦`)).toEqual(['incus', 'oci']);
    expect(labels(`${HEAD}  services:\n    web:\n      probes:\n        ready:\n          ¦`)).toEqual(
      expect.arrayContaining(['http', 'tcp', 'exec', 'timeout', 'every']),
    );
  });

  it('follows list items', () => {
    expect(labels(`${HEAD}  services:\n    web:\n      files:\n        - path: /a\n          ¦`)).toEqual(
      expect.arrayContaining(['content', 'mode', 'reload']),
    );
    expect(labels(`${HEAD}  services:\n    web:\n      files:\n        - path: /a\n          ¦`)).not.toContain('path');
  });

  it('offers enum, const and boolean values', () => {
    expect(labels(`${HEAD}  services:\n    web:\n      update: ¦`)).toEqual(['recreate', 'blue-green', 'in-place']);
    expect(labels('kind: ¦')).toEqual(['Stack']);
    expect(labels(`${HEAD}  volumes:\n    data:\n      backup: ¦`)).toEqual(['true', 'false']);
    expect(labels(`${HEAD}  volumes:\n    data:\n      size: ¦`)).toEqual([]);
  });

  it('offers a service\'s gpu and a route\'s display (ADR 0018)', () => {
    expect(labels(`${HEAD}  services:\n    web:\n      ¦`)).toContain('gpu');
    expect(labels(`${HEAD}  services:\n    web:\n      gpu:\n        ¦`)).toEqual(['pci', 'type', 'gid', 'mdev', 'mig', 'mode']);
    expect(labels(`${HEAD}  services:\n    web:\n      type: vm\n      gpu:\n        ¦`)).toEqual(['pci', 'type', 'mdev', 'mig']);
    // A container (the default type) takes a card whole or as a MIG instance; a VM the rest.
    expect(labels(`${HEAD}  services:\n    web:\n      gpu:\n        type: ¦`)).toEqual(['physical', 'mig']);
    expect(labels(`${HEAD}  services:\n    web:\n      type: vm\n      gpu:\n        type: ¦`))
      .toEqual(['physical', 'native-context', 'sriov', 'mdev']);
    expect(labels(`${HEAD}  services:\n    web:\n      gpu:\n        type: ¦\n      type: "vm"  # below counts too`))
      .toEqual(['physical', 'native-context', 'sriov', 'mdev']);
    expect(labels(`${HEAD}  services:\n    web:\n      gpu:\n        pci: ¦`)).toEqual([]);
    expect(labels(`${HEAD}  services:\n    web:\n      routes:\n        - host: a\n          display: ¦`))
      .toEqual(['kasmvnc', 'selkies', 'moonlight-web', 'novnc', 'guacamole']);
  });

  it('reads a branch only once the value it depends on is written', () => {
    const gpu = `${HEAD}  services:\n    web:\n      type: vm\n      gpu:\n`;
    const required = (doc: string) => {
      const context = at(doc);
      return context ? schemaOptions(ROOT, context).filter((o) => o.required).map((o) => o.label) : [];
    };
    expect(required(`${gpu}        ¦`)).toEqual(['pci', 'type']);
    expect(required(`${gpu}        type: mdev\n        ¦`)).toEqual(['mdev', 'pci']);
    expect(at(`${gpu}        type: mdev\n        ¦`)!.values.at(-2)).toEqual({ type: 'vm' });
  });

  it('offers nothing under a free-form map key', () => {
    expect(labels(`${HEAD}  services:\n    ¦`)).toEqual([]);
  });
});
