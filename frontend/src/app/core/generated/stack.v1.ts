/* Generated from schema/stack.v1.json by frontend/scripts/generate-types.mjs.
   Do not edit: change the schema and run `npm run gen:types`. */

export type Service = {
  [k: string]: unknown;
} & {
  type?: 'container' | 'vm';
  image:
    | {
        /**
         * registry/repository:tag, such as docker.io/library/postgres:16.
         */
        oci: string;
      }
    | {
        /**
         * An image from images.linuxcontainers.org, such as images:debian/13.
         */
        incus: string;
      };
  /**
   * How a replace happens (ADR 0006, ADR 0012).
   */
  update?: 'recreate' | 'blue-green' | 'in-place';
  resources: {
    cpu: number;
    /**
     * A hard limit.
     */
    memory: string;
    processes?: number;
    /**
     * The root disk's quota; corral always sets one (ADR 0008). It can grow; a shrink is refused.
     */
    disk?: string;
  };
  env?: {
    [k: string]:
      | string
      | {
          /**
           * A service, volume or secret name: at most 20 characters, so derived names stay valid host names.
           */
          secret: string;
        };
  };
  mounts?: {
    /**
     * A service, volume or secret name: at most 20 characters, so derived names stay valid host names.
     */
    volume: string;
    path: string;
    readonly?: boolean;
  }[];
  files?: {
    path: string;
    mode?: string;
    uid?: number;
    gid?: number;
    content: string;
    /**
     * With reload, a change to this file is class live.
     *
     * @minItems 1
     */
    reload?: [string, ...string[]];
  }[];
  probes?: {
    ready?: Probe;
    live?: Probe1;
  };
  routes?: {
    host: string;
    port: number;
    websocket?: boolean;
    /**
     * The display protocol this route serves; the panel offers it in the instance's screen menu (ADR 0018).
     */
    display?: 'kasmvnc' | 'selkies' | 'moonlight-web' | 'novnc' | 'guacamole';
  }[];
  gpu?: Gpu;
  egress?: {
    allow?: 'internet'[];
  };
  /**
   * The escape hatch: raw instance config and devices.
   */
  incus?: {
    config?: {
      [k: string]: string;
    };
    devices?: {
      [k: string]: {
        [k: string]: string;
      };
    };
  };
};
/**
 * Gates every step that creates, restarts or replaces the service.
 */
export type Probe = {
  http?: {
    port: number;
    path?: string;
    expect?: number;
  };
  tcp?: {
    port: number;
  };
  /**
   * @minItems 1
   */
  exec?: [string, ...string[]];
  /**
   * How long a ready probe may take to pass.
   */
  timeout?: string;
  /**
   * How often a live probe runs.
   */
  every?: string;
} & {
  [k: string]: unknown;
};
/**
 * Monitoring only. It never restarts anything (ADR 0005).
 */
export type Probe1 = {
  http?: {
    port: number;
    path?: string;
    expect?: number;
  };
  tcp?: {
    port: number;
  };
  /**
   * @minItems 1
   */
  exec?: [string, ...string[]];
  /**
   * How long a ready probe may take to pass.
   */
  timeout?: string;
  /**
   * How often a live probe runs.
   */
  every?: string;
} & {
  [k: string]: unknown;
};
/**
 * A GPU of the stack's member (ADR 0018).
 */
export type Gpu = {
  /**
   * Incus's gputype.
   */
  type: 'physical' | 'native-context' | 'sriov' | 'mdev' | 'mig';
  /**
   * The card's PCI address on the member, such as 0000:01:00.0.
   */
  pci: string;
  /**
   * The mdev profile, for type mdev.
   */
  mdev?: string;
  /**
   * The MIG instance's UUID, for type mig.
   */
  mig?: string;
  /**
   * The guest group that owns the card's device nodes, for a container (Incus's default is 0).
   */
  gid?: number;
  /**
   * The device nodes' mode, for a container (Incus's default is 0660).
   */
  mode?: string;
};

/**
 * The single source for validation, change classes and the panel's types (ADR 0004, ADR 0006). Every property names its change class in x-corral-change: live, restart, replace or stack. docs/manifest.md is the prose for it.
 */
export interface CorralStackManifestCorralV1 {
  apiVersion: 'corral/v1';
  kind: 'Stack';
  metadata: {
    /**
     * Derives every name (ADR 0009). A different name is a different stack.
     */
    name: string;
    /**
     * An Incus project that must exist. corral never creates one implicitly.
     */
    project: string;
    description?: string;
  };
  spec: {
    /**
     * Where the stack lives (ADR 0008). With a group, the member is picked once, at create time, and recorded.
     */
    placement:
      | {
          member: string;
        }
      | {
          group: string;
        };
    /**
     * Values are never written here and never part of a revision (ADR 0004).
     */
    secrets?: {
      [k: string]:
        | {
            /**
             * Created once, never rotated by an apply (ADR 0004).
             */
            generate: {
              length?: number;
              alphabet?: 'alnum' | 'hex' | 'base64url';
            };
          }
        | {
            /**
             * Set through the API; apply refuses until it is set.
             */
            provided: true;
          };
    };
    volumes?: {
      [k: string]: Volume;
    };
    services: {
      [k: string]: Service;
    };
    backups?: Backups;
  };
}
export interface Volume {
  /**
   * Optional; the cluster's stack pool when absent.
   */
  pool?: string;
  /**
   * The quota, booked against the pool (ADR 0008). It can grow; a shrink is refused.
   */
  size: string;
  backup?: boolean;
}
export interface Backups {
  /**
   * Five fields: minute, hour, day of the month, month, day of the week (0 and 7 are Sunday), with *, lists, ranges and steps, in the time zone of corral's host.
   */
  schedule: string;
  /**
   * The name of a backup target declared on the cluster.
   */
  target: string;
  /**
   * How many days, weeks and months keep their newest scheduled backup. A key left out keeps none (ADR 0020).
   */
  retention?: {
    daily?: number;
    weekly?: number;
    monthly?: number;
  };
  /**
   * Commands run in order before the volumes are frozen. One that fails, fails the backup.
   *
   * @maxItems 10
   */
  pre?: {
    /**
     * A service, volume or secret name: at most 20 characters, so derived names stay valid host names.
     */
    service: string;
    /**
     * Passed as written: ${...} is the instance's shell's, not corral's.
     *
     * @minItems 1
     */
    exec: [string, ...string[]];
    /**
     * The command is ended when it takes longer.
     */
    timeout?: string;
  }[];
  /**
   * When the newest backup is checked, and how far.
   */
  verify?: {
    /**
     * Five fields: minute, hour, day of the month, month, day of the week (0 and 7 are Sunday), with *, lists, ranges and steps, in the time zone of corral's host.
     */
    schedule?: string;
    /**
     * Start an isolated temporary copy of the stack from it, whose ready probes must pass. Otherwise it is read back and compared with what was stored.
     */
    restore?: boolean;
    /**
     * Take a last backup, checked as the scheduled ones are, before the stack is deleted.
     */
    beforeDelete?: boolean;
    /**
     * Make the copy although Incus does not say how much room its member has to unpack the backup in.
     */
    acceptUnknownSpool?: boolean;
  };
}
