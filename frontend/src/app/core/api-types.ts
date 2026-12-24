/**
 * What /api/v1 answers, written from the backend's `describe_*` functions
 * (backend/domains/*). Fields the panel does not read are left out.
 */

import { Service } from './generated/stack.v1';

type ServiceRoute = NonNullable<Service['routes']>[number];

export type Role = 'viewer' | 'operator' | 'admin';

export interface Me {
  principal: string;
  role: Role;
  method: 'session' | 'negotiate' | 'token';
  csrf_token?: string;
}

export interface Problem {
  type?: string;
  title: string;
  status: number;
  detail?: string;
  problems?: (string | { path: string; message: string })[];
}

export interface Cluster {
  name: string;
  addresses: string[];
  server_certificate_sha256: string;
  client_certificate_sha256: string;
  domain: string | null;
  stack_pool: string | null;
  stack_network: string | null;
  ingress_tls: 'internal' | null;
  ingress: { http_port: number; https_port: number };
  registered_by: string;
  registered_at: string;
}

export interface Member {
  name: string;
  url: string;
  roles: string[];
  status: string;
  message: string;
  groups: string[];
  architecture: string;
}

/** A member-specific key a new member states: a loop pool's `size`, a pool's `source`. */
export interface MemberKey {
  entity: string;
  name: string;
  key: string;
  description: string;
  default: string;
}

export interface PendingJoin {
  name: string;
  expires_at: string;
  created_at: string;
}

export interface JoinOptions {
  status: 'ok' | 'unknown';
  reason?: string;
  incus_version?: string;
  member_config?: MemberKey[];
  pending?: PendingJoin[];
  script_sha256?: string;
}

/** The token is shown once: corral does not keep it. */
export interface JoinTicket {
  name: string;
  token: string;
  expires_at: string;
  command: string;
  script_sha256: string;
}

export interface Quorum {
  status: string;
  voters: number;
  online_voters: number;
  offline_voters: string[];
  tolerance: number;
  note: string;
}

export interface MembersView {
  status: 'ok' | 'unknown';
  reason?: string;
  members: Member[] | null;
  quorum: Quorum | null;
}

export interface PoolView {
  status: 'ok' | 'unknown';
  reason?: string;
  pool: string;
  member?: string;
  driver?: string;
  kind?: 'loop' | 'disk' | 'dir' | 'other';
  size?: number | null;
  total?: number | null;
  used?: number | null;
  booked?: number | null;
  booked_managed?: number | null;
  booked_unmanaged?: number | null;
  free?: number | null;
  unknown_volumes?: { project: string; type: string; name: string; reason: string }[];
  quota_enforced?: boolean;
  growable?: boolean;
}

export interface PoolsView {
  status: 'ok' | 'unknown';
  reason?: string;
  pools: PoolView[] | null;
}

export interface InventoryInstance {
  project: string;
  name: string;
  member: string;
  type: string;
  status: string;
  image: string | null;
  limits: Record<string, string>;
  stack: string | null;
  managed: boolean;
  /** The networks its NICs join: a managed network, or a host interface (`parent`). */
  networks: string[];
  copy_of: CopyOf | null;
}

/**
 * The stack an object is a temporary copy of, made to verify a backup (ADR 0020). The copy's own
 * `stack` is an id that no listed stack has.
 */
export interface CopyOf {
  id: string;
  name: string;
}

export interface InventoryNetwork {
  name: string;
  type: string;
  managed: boolean;
  ipv4: string | null;
}

export interface InventoryVolume {
  project: string;
  pool: string;
  name: string;
  member: string;
  size: string | null;
  used_by: string[];
  stack: string | null;
  managed: boolean;
  copy_of: CopyOf | null;
}

export interface InventoryView {
  status: 'ok' | 'unknown';
  reason?: string;
  instances: InventoryInstance[] | null;
  volumes: InventoryVolume[] | null;
  networks: InventoryNetwork[] | null;
}

export interface StackSecret {
  name: string;
  source: 'generate' | 'provided';
  set: boolean;
  set_by: string | null;
  set_at: string | null;
}

export interface Route {
  host: string;
  url: string;
  service: string;
  port?: number;
  /** The display protocol the route serves (ADR 0018). */
  display?: DisplayProtocol | null;
}

export type DisplayProtocol = NonNullable<ServiceRoute['display']>;

/** A route with a display protocol of the instance's service (ADR 0018). */
export interface InstanceDisplay {
  protocol: DisplayProtocol;
  url: string;
  host: string;
}

/** A member's GPU as /1.0/resources reports it, with the instances that hold it (ADR 0018). */
export interface HardwareGpu {
  pci: string | null;
  vendor: string | null;
  product: string | null;
  driver: string | null;
  /** The DRM render node, which native-context needs. */
  render: string | null;
  sriov: { enabled: number; maximum: number } | null;
  mdev: Record<string, { available: number; description: string }>;
  /** null when the instances could not be read: unknown, not free. */
  holders: { instance: string; kind: 'vm' | 'container'; type: string; running: boolean }[] | null;
}

/** `restoring`: an operation of a restore holds the stack (ADR 0020). */
export type StackStatus = 'new' | 'applying' | 'active' | 'failed' | 'unknown' | 'deleting' | 'deleted' | 'restoring';

export interface Stack {
  id: string;
  name: string;
  project: string;
  member: string | null;
  role: 'ingress' | null;
  status: StackStatus;
  latest_revision: number;
  applied_revision: number | null;
  created_by: string;
  created_at: string;
  secrets?: StackSecret[];
  last_operation?: Operation | null;
  routes?: Route[];
  /** In the list only: the applied revision's services, for the map (docs/design.md, "Mapa"). */
  services?: StackService[];
  /** In the list only. null: its applied revision declares no `backups`. */
  backups?: StackBackupState | null;
  /** One stack's only: its last deletion, while it runs or when it did not end well. */
  deletion?: StackDeletion | null;
}

/** How far a backup is taken: `verified` restores it to an isolated copy, `readable` reads it back. */
export type BackupLevel = 'verified' | 'readable' | 'stored';

/** `none`: no last backup is taken. */
export type LastBackupLevel = BackupLevel | 'none';

export interface StackDeletion {
  plan: string;
  status: 'running' | 'completed' | 'failed' | 'unknown';
  asked: LastBackupLevel;
  backup: string | null;
  /** False: nothing of the stack has been deleted. */
  destroying: boolean;
  /** The open one, or the last. */
  operation: number | null;
  error: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface StackService {
  name: string;
  /** The instances it may be: both slots of a blue-green service. */
  instances: string[];
  /** The services it names through `${services.<name>.host|ipv4}`. */
  refs: string[];
  routes: Route[];
}

export interface Revision {
  number: number;
  digest: string;
  message: string | null;
  author: string;
  created_at: string;
  manifest?: string;
}

export interface PlanAction {
  action: string;
  target: string;
  summary: string;
  timeout: number;
  /** What the step is run with; its keys depend on the action (backend/domains/stacks/planner.py). */
  params?: Record<string, string | null>;
}

export interface Plan {
  id: string;
  kind: 'apply' | 'delete';
  status: 'ready' | 'applied' | 'stale';
  hash: string;
  member: string;
  revision: number | null;
  from_revision: number | null;
  stack: string;
  project: string;
  created_by: string;
  created_at: string;
  actions: PlanAction[];
  notes: string[];
  routes?: Route[];
  books: Record<string, number>;
  /** null on an apply plan, and on a delete plan made by an older corral. */
  last_backup?: LastBackup | null;
}

export interface LastBackup {
  /**
   * `take`: a backup is taken before anything is deleted. `reuse`: an earlier deletion was cut
   * short and its backup is used. `skipped`: none is taken. `none`: the stack declares no backups.
   */
  state: 'take' | 'reuse' | 'skipped' | 'none';
  asked: LastBackupLevel;
  /** What the manifest asks for when the request says nothing. */
  manifest: 'verified' | 'readable' | 'none';
  /** Who decided `asked`. */
  by: 'manifest' | 'plan';
  target: string | null;
  /** With `reuse`, the backup that is used. */
  backup: string | null;
  volumes: string[];
  /** The stack's volumes this backup does not hold. */
  lost: string[];
  /** How many commands run before the volumes are frozen. */
  pre: number;
}

/** In a refused delete plan, when the last backup is why. */
export interface LastBackupRefusal {
  asked: LastBackupLevel;
  manifest: LastBackup['manifest'];
  /** The lower levels accepted now, highest first. */
  offers: LastBackupLevel[];
}

export interface OperationStep {
  position: number;
  action: string;
  target: string;
  summary: string;
  status: string;
  detail: string | null;
  timeout: number;
  incus_operation: string | null;
  started_at: string | null;
  finished_at: string | null;
}

/**
 * `backup` freezes the volumes, `backup-store` sends them. `restore-import` reads a backup's
 * volumes into new ones while the stack runs, `restore` puts them in place with the services
 * stopped, and `restore-clear` deletes what a restore kept or left. `backup-prune` is the weekly
 * cleanup of a stack's backups, and `backup-forget` deletes one. `backup-verify` restores a backup
 * to a temporary copy and probes it, and `verify-clear` removes the copy (ADR 0020).
 */
export type OperationKind =
  | 'apply' | 'delete' | 'backup' | 'backup-store' | 'backup-check' | 'backup-prune' | 'backup-forget'
  | 'backup-verify' | 'verify-clear' | 'restore-import' | 'restore' | 'restore-clear';

export interface Operation {
  id: number;
  kind: OperationKind;
  status: string;
  /** null for the backup kinds, and for the second operation of a restore. */
  plan: string | null;
  /** The restore it belongs to. */
  restore: string | null;
  /** The delete plan it belongs to: its last backup's operations, and the deletion itself. */
  deletion: string | null;
  /** The verification it belongs to. */
  verification: string | null;
  /** The operation to follow after this one. */
  next: number | null;
  /** This one completed and its deletion could not go on after it: nothing was deleted. */
  stopped?: { status: 'failed' | 'unknown'; error: string | null } | null;
  stack: string | null;
  error: string | null;
  created_by: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  steps?: OperationStep[];
}

export interface ValidateResult {
  valid: boolean;
  name?: string;
  problems: { path: string; message: string }[];
}

export interface PutStackResult {
  stack: Stack;
  revision: Revision;
  created: boolean;
}

export interface InstanceState {
  status: string;
  pid: number | null;
  processes: number | null;
  cpu_usage_ns: number | null;
  memory_usage: number | null;
  memory_peak: number | null;
  memory_total: number | null;
  disk: Record<string, number | null>;
  network: Record<string, InstanceNic>;
}

/** One interface's live state and Incus's counters since it came up. */
export interface InstanceNic {
  addresses: string[];
  host_name: string | null;
  state: string | null;
  mtu: number | null;
  bytes_received: number | null;
  bytes_sent: number | null;
  packets_received: number | null;
  packets_sent: number | null;
  errors_received: number | null;
  errors_sent: number | null;
  packets_dropped_inbound: number | null;
  packets_dropped_outbound: number | null;
}

export interface InstanceDetail {
  project: string;
  name: string;
  type: string;
  status: string;
  member: string;
  description: string;
  created_at: string;
  managed: boolean;
  stack: { id: string; name: string | null } | null;
  image: string | null;
  config: Record<string, string>;
  environment_keys: string[];
  devices: Record<string, Record<string, string>>;
  /** The instance's own devices; the rest come from its profiles. */
  own_devices: string[];
  profiles: string[];
  state: InstanceState;
  snapshots: { name: string; created_at: string; expires_at: string | null; stateful: boolean }[];
  backups: { name: string; created_at: string; expires_at: string | null }[];
  /** Incus's unresolved warnings about this instance; null when they could not be read. */
  warnings: IncusWarning[] | null;
  displays: InstanceDisplay[];
  copy_of: CopyOf | null;
}

/** An instance config key as the running Incus documents it. `<name>` is a placeholder. */
export interface ConfigKey {
  key: string;
  section: string;
  type: string | null;
  description: string;
  default: string | null;
  condition: string | null;
  live: boolean;
}

/** A cached image, in any project. */
export interface CachedImage {
  fingerprint: string;
  project: string;
  description: string | null;
  type: 'container' | 'virtual-machine';
  size: number | null;
  source: string | null;
  cached: boolean;
  auto_update: boolean;
  aliases: string[];
  created_at: string | null;
  last_used_at: string | null;
  made_from: string[];
}

export interface ImageActionResult {
  outcome: 'succeeded' | 'failed' | 'unknown';
  message: string;
}

export interface ImagesView {
  status: 'ok' | 'unknown';
  reason?: string;
  images: CachedImage[];
}

/** A product of the remote catalog (images.linuxcontainers.org), at its latest build. */
export interface RemoteImage {
  alias: string;
  aliases: string[];
  os: string;
  release: string | null;
  release_title: string | null;
  variant: string;
  architecture: string | null;
  serial: string;
  built_at: string | null;
  container_size: number | null;
  vm_size: number | null;
  requirements: Record<string, string>;
  /** The cached images that came from it; null when Incus could not be read. */
  local: { project: string; fingerprint: string; type: 'container' | 'virtual-machine' }[] | null;
}

export interface RemoteImagesView {
  status: 'ok' | 'unknown';
  reason?: string;
  server: string;
  fetched_at?: string;
  /** The members' architectures, as the catalog names them; null when unread. */
  architectures?: string[] | null;
  images: RemoteImage[];
}

/** One entry of the cluster's trust store. */
export interface TrustedCertificate {
  name: string;
  type: 'client' | 'server' | 'metrics';
  fingerprint: string;
  description: string | null;
  restricted: boolean;
  projects: string[];
  expires_at: string | null;
  corral: boolean;
}

export interface TrustView {
  status: 'ok' | 'unknown';
  reason?: string;
  certificates: TrustedCertificate[];
}

/** An item of the live feed of Incus's lifecycle events (domains/monitor/events.py). */
export type LiveEvent =
  | {
      kind: 'event';
      at: string;
      action: string;
      entity: string | null;
      name: string | null;
      project: string | null;
      member: string | null;
      /** `corral`, a trusted certificate's name, or a local user (`root`). */
      by: string | null;
      protocol: string | null;
      context: Record<string, string>;
    }
  | { kind: 'status'; status: 'connected' | 'unknown'; reason?: string };

/** A path inside an instance; a directory lists its entries' names. */
export interface PathInfo {
  path: string;
  type: 'file' | 'directory' | 'symlink';
  mode: string | null;
  uid: string | null;
  gid: string | null;
  modified: string | null;
  size: number | null;
  entries?: string[];
}

/** What Incus noticed itself (`/1.0/warnings`). */
export interface IncusWarning {
  uuid: string;
  type: string;
  message: string;
  severity: 'low' | 'moderate' | 'high';
  status: 'new' | 'acknowledged';
  member: string | null;
  project: string | null;
  entity: { kind: string; name: string; project: string | null } | null;
  count: number;
  first_seen_at: string;
  last_seen_at: string;
}

export interface WarningsView {
  status: 'ok' | 'unknown';
  reason?: string;
  warnings: IncusWarning[];
}

export interface InstanceActionResult {
  action: string;
  outcome: 'succeeded' | 'failed' | 'unknown' | 'refused';
  message: string;
}

export interface InstanceHistoryEntry {
  principal: string;
  action: string;
  detail: string | null;
  outcome: string;
  message: string | null;
  at: string;
}

export interface MonitorInstance {
  project: string;
  name: string;
  member: string;
  type: string | null;
  cpu: number | null;
  cpus: number | null;
  memory_used: number | null;
  memory_total: number | null;
  processes: number | null;
  oom_kills: number | null;
  disk_root: number | null;
  addresses?: string[];
  rx: number | null;
  tx: number | null;
  read: number | null;
  written: number | null;
}

export interface MonitorMember {
  status: 'ok' | 'unknown';
  reason?: string;
  state?: string;
  memory_total?: number | null;
  memory_used?: number | null;
  threads?: number | null;
  instances_cpu?: number | null;
  running?: number;
  network?: Record<string, { rx: number | null; tx: number | null }>;
  pools?: Record<string, { size?: number; used?: number }>;
  gpus?: MonitorGpu[];
}

/**
 * A GPU's sensors, read from the member's sysfs through its ingress (ADR 0018, "As built: GPU
 * sensors"). Each figure is null when the driver does not publish it: Intel cards have no use
 * or VRAM figure, NVIDIA's driver publishes none.
 */
export interface MonitorGpu {
  pci: string;
  product: string | null;
  vendor: string | null;
  driver: string | null;
  status: 'ok' | 'unknown';
  reason?: string;
  /** °C */
  temperature: number | null;
  /** W */
  power: number | null;
  power_max: number | null;
  /** RPM */
  fan: number | null;
  /** MHz */
  frequency: number | null;
  frequency_max: number | null;
  /** % */
  busy: number | null;
  vram_used: number | null;
  vram_total: number | null;
}

export interface MonitorSample {
  at: number;
  status: 'ok' | 'unknown';
  reason?: string;
  interval?: number;
  members: Record<string, MonitorMember>;
  instances: Record<string, MonitorInstance>;
}

export interface ActivityEvent {
  kind: 'instance' | 'operation' | 'member';
  at: string;
  principal?: string;
  project?: string;
  instance?: string;
  member?: string;
  action?: string;
  detail?: string | null;
  outcome?: string;
  message?: string | null;
  id?: number;
  stack?: string | null;
  status?: string;
  operation_kind?: OperationKind;
  created_by?: string;
  error?: string | null;
}

/** One member as GET /cluster/members/<name> answers it. */
export interface MemberDetail {
  name: string;
  description: string;
  roles: string[];
  failure_domain: string;
  groups: string[];
  status: string;
  message: string | null;
  architecture: string;
  url: string;
  scheduler: 'all' | 'manual' | 'group';
  available_groups: string[] | null;
  settable_roles: string[];
  history: InstanceHistoryEntry[];
}

export interface MemberChanges {
  description?: string;
  failure_domain?: string;
  groups?: string[];
  roles?: string[];
  scheduler?: 'all' | 'manual' | 'group';
}

export interface HardwareDisk {
  id: string;
  model: string | null;
  kind: 'nvme' | 'ssd' | 'hdd' | 'removable';
  size: number | null;
  rpm: number | null;
  serial: string | null;
  firmware: string | null;
  read_only: boolean;
  pools: string[];
  partitions: { id: string; size: number | null; pools: string[] }[];
}

/** A member's hardware (/1.0/resources, digested). `unknown` carries the reason. */
export interface Hardware {
  status: 'ok' | 'unknown';
  reason?: string;
  cpu?: {
    architecture: string;
    threads: number | null;
    sockets: {
      name: string;
      vendor: string;
      cores: number;
      threads: number;
      frequency: number | null;
      frequency_turbo: number | null;
      cache: { level: number; type: string; size: number }[];
    }[];
  };
  memory?: { total: number | null; used: number | null; hugepages_total: number | null };
  disks?: HardwareDisk[];
  network?: {
    id: string | null;
    product: string | null;
    vendor: string | null;
    driver: string | null;
    address: string | null;
    link: boolean | null;
    speed: number | null;
    duplex: string | null;
  }[];
  gpus?: HardwareGpu[];
  usb?: { product: string | null; vendor: string | null }[];
  pci_devices?: number | null;
  system?: {
    vendor: string | null;
    product: string | null;
    type: string | null;
    motherboard: string | null;
    firmware: string;
    chassis: string | null;
  };
  load?: { '1m': number | null; '5m': number | null; '15m': number | null; processes: number | null };
}

/** POST /instances: an unmanaged instance (ADR 0017), with the manifest's service fields. */
export interface NewInstance {
  project: string;
  member: string;
  name: string;
  type: 'container' | 'vm';
  image: { oci: string } | { incus: string };
  resources: { cpu: number; memory: string; disk?: string };
  start: boolean;
  incus?: Service['incus'];
  gpu?: Service['gpu'];
}

export interface CreateInstanceResult extends InstanceActionResult {
  project: string;
  name: string;
}

export type SettingValue = string | number | boolean | null;

export interface TargetField {
  name: string;
  type: 'text' | 'number' | 'boolean' | 'pem';
  required: boolean;
  secret: boolean;
  default: SettingValue;
}

export interface TargetKind {
  kind: string;
  fields: TargetField[];
}

export interface BackupTarget {
  name: string;
  kind: string;
  prefix: string;
  encrypted: boolean;
  settings: Record<string, SettingValue>;
  secrets_set: string[];
  /** The connection itself is not encrypted. */
  insecure: boolean;
  checked_at: string | null;
  check_error: string | null;
  created_by: string;
  created_at: string;
  /** The stacks whose applied manifest names it as the target of their backups. */
  used_by: string[];
}

export interface RecoveryKeyState {
  exists: boolean;
  downloaded_at: string | null;
  downloaded_by: string | null;
}

export interface BackupTargetsView {
  targets: BackupTarget[];
  kinds: TargetKind[];
  recovery_key: RecoveryKeyState;
}

export interface NewBackupTarget {
  name: string;
  kind: string;
  prefix: string;
  encrypted: boolean;
  settings: Record<string, SettingValue>;
}

export interface Backup {
  id: string;
  stack: string;
  target: string;
  encrypted: boolean;
  /**
   * `stored`: all of it is on the target. `readable`: corral read it all back and it matched.
   * `verified`: it was restored to a copy of its stack, and the copy's services answered.
   */
  status: 'running' | 'stored' | 'readable' | 'verified' | 'failed' | 'unknown' | 'deleting';
  revision: number;
  /** It has its description, and is complete. */
  restorable: boolean;
  /** `size` is the volume's declared size, `bytes` its archive's. */
  volumes: { name: string; size: string; bytes: number | null; sha256: string | null }[];
  /** The size of the volumes' archives. */
  bytes_read: number | null;
  /** What was sent after deduplication. */
  bytes_added: number | null;
  /**
   * It can have several lines, the output of a `pre` command. On a stored backup it is a later
   * step's failure, and the backup is complete.
   */
  error: string | null;
  check_error: string | null;
  readable_at: string | null;
  /** It is being read back now. Its status stays what it was until that ends. */
  checking: boolean;
  verified_at: string | null;
  /** Why its last verification did not end in `verified`. The backup can still be good. */
  verify_error: string | null;
  /** It is being verified now. Its status stays what it was until that ends. */
  verifying: boolean;
  /** When it was due. null: taken by hand. */
  scheduled_for: string | null;
  /** Its stack is gone, so there is no page to link to. */
  stack_deleted: boolean;
  /** An admin may ask for its deletion now. True on a `deleting` one whose deletion failed. */
  deletable: boolean;
  created_by: string;
  created_at: string;
  finished_at: string | null;
  operation: number | null;
}

/** A scheduled run that ended. `missed`: it never started. */
export interface ScheduledRun {
  due_at: string;
  status: 'completed' | 'failed' | 'missed';
  reason: string | null;
  started_at: string | null;
  finished_at: string | null;
  operation: number | null;
  backup: string | null;
}

/**
 * `not-started`: the run did not start. `unreadable`: the last check could not confirm the backup.
 * `unverified`: the last verification did not. `copy-left`: a temporary copy could not be removed.
 */
export type BackupAttentionKind = 'failed' | 'not-started' | 'unreadable' | 'unverified' | 'copy-left';

/** How a stack's scheduled backups are going. */
export interface StackBackupState {
  /** Five cron fields, in `time_zone`. */
  schedule: string;
  target: string;
  /** The IANA zone of corral's host. */
  time_zone: string;
  next_at: string | null;
  running: { due_at: string; operation: number } | null;
  /** Due and not started. `refused` false: it waits for another operation, which is no fault. */
  waiting: { due_at: string; reason: string | null; refused: boolean; operation: number | null } | null;
  last: ScheduledRun | null;
  attention: { kind: BackupAttentionKind; reason: string; at: string; operation: number | null } | null;
}

export interface StackSchedule extends StackBackupState {
  /** A key left out keeps none. */
  retention: { daily?: number; weekly?: number; monthly?: number };
  pre: { service: string; exec: string[]; timeout: string }[];
  check: { schedule: string; next_at: string | null; last: ScheduledRun | null };
  prune: { next_at: string | null; last: ScheduledRun | null };
  verify: {
    /** What the manifest asks for. */
    level: 'readable' | 'verified';
    before_delete: boolean;
    /** Why this stack cannot be copied. Its backups then stay at `readable`. */
    blocked: string[];
  };
}

/** The temporary copy a verification makes. `left`: its removal failed, and corral tries again. */
export interface StackCopy {
  id: string;
  backup: string | null;
  member: string;
  status: 'running' | 'removing' | 'left';
  since: string;
  error: string | null;
  operation: number | null;
}

/** One of a stack that has no scheduled backups to tell it with: it was deleted, or has none now. */
export interface LeftCopy extends StackCopy {
  stack: string;
  stack_deleted: boolean;
}

export interface StacksView {
  stacks: Stack[];
  copies_left: LeftCopy[];
}

export interface BackupsView {
  backups: Backup[];
  /** Every stack's list only. */
  copies_left?: LeftCopy[];
  /** Every stack's list only. One stack's has it in `schedule`. */
  time_zone?: string;
  /** One stack's list only. null: it is backed up by hand only. */
  schedule?: StackSchedule | null;
  /** One stack's list only: its last scheduled backups that ended, newest first. */
  runs?: ScheduledRun[];
  /** One stack's list only: the volumes its applied revision marks `backup: true`. */
  volumes?: string[];
  /** One stack's list only. null: there is none now. */
  copy?: StackCopy | null;
}

export interface RestoreTargetVolume {
  name: string;
  size: string;
  pool: string;
}

/** A stack a backup can be restored into. */
export interface RestoreTarget {
  stack: string;
  /** The stack the backup was taken from. */
  same: boolean;
  status: StackStatus;
  /** The revision the volume map is read against. */
  revision: number;
  applied: boolean;
  /** An operation holds the stack now. */
  open_operation: number | null;
  /** A restore to continue or discard first. */
  unfinished_restore: string | null;
  volumes: RestoreTargetVolume[];
}

export interface RestoreOptions {
  backup: Backup;
  /** Why it cannot be restored, when `backup.restorable` is false. */
  refusal: string | null;
  targets: RestoreTarget[];
}

/**
 * Every volume of the backup to a volume of the target, or the id of a restore to continue.
 * `accept_unknown_spool` asks for the plan although nobody can read the space of `RestoreSpool`.
 */
export type RestoreRequest =
  | { backup: string; volumes: Record<string, string>; accept_unknown_spool?: true }
  | { continue: string };

/** Where Incus writes each archive whole, on the target member, before it extracts it. */
export interface RestoreSpool {
  member: string;
  /** The member's `storage.backups_volume`, as pool/volume. null: its own disk. */
  volume: string | null;
  /** The largest archive still to import, in bytes. 0: nothing is left to import. */
  needed: number;
  /** null: Incus does not say. */
  free: number | null;
  /** The plan was made without knowing `free`, because its request said so. */
  accepted: boolean;
}

export interface RestorePlanVolume {
  from: string;
  to: string;
  mode: 'replace' | 'create';
  /** The volume in Incus after the restore. */
  name: string;
  pool: string;
  size: string;
  backup_size: string;
  bytes: number;
  /** Its name while it is imported. */
  incoming: string;
  /** The name the replaced volume is kept under. */
  kept: string | null;
  /** True only in a plan that continues a restore. */
  imported: boolean;
}

export type RestoreSecretState = 'same' | 'differs' | 'set' | 'only-in-backup' | 'not-in-backup';

export interface RestorePlanService {
  service: string;
  instance: string;
  status: string;
  stop: boolean;
  start: boolean;
  probe: 'http' | 'tcp' | 'exec' | null;
}

interface PlanBase {
  id: string;
  status: 'ready' | 'applied' | 'stale';
  hash: string;
  stack: string;
  project: string;
  member: string;
  from_revision: number | null;
  created_by: string;
  created_at: string;
  notes: string[];
  books: Record<string, number>;
}

export interface RestorePlan extends PlanBase {
  kind: 'restore';
  revision: number;
  /** Equal to `id` unless the plan continues a restore. */
  restore: string;
  continues: string | null;
  backup: {
    id: string;
    stack: string;
    target: string;
    status: BackupLevel;
    revision: number;
    created_at: string;
    same_stack: boolean;
    description: string;
  };
  volumes: RestorePlanVolume[];
  /** Names only. */
  secrets: { name: string; state: RestoreSecretState }[];
  services: RestorePlanService[];
  space: { pool: string; member: string; needed: number; free: number }[];
  spool: RestoreSpool;
  actions: (PlanAction & { phase: 'import' | 'swap' })[];
}

/** `kept`: a volume a restore replaced. `left`: one an unfinished restore imported. */
export type RestoreVolumeKind = 'kept' | 'left';

export interface ClearPlan extends PlanBase {
  kind: 'restore-clear';
  revision: number | null;
  restore: string;
  volumes: { name: string; role: string; pool: string; size: string; kind: RestoreVolumeKind }[];
  actions: PlanAction[];
}

export type AnyPlan = Plan | RestorePlan | ClearPlan;

/** `used` null: Incus could not say. */
export interface RestoreVolume {
  name: string;
  pool: string;
  member: string | null;
  size: string | null;
  used: number | null;
}

export interface StackRestore {
  id: string;
  /** null: the backup's record is gone. */
  backup: { id: string; stack: string; created_at: string } | null;
  status: 'running' | 'completed' | 'failed' | 'unknown';
  error: string | null;
  created_by: string;
  created_at: string;
  finished_at: string | null;
  /** Its newest operation. */
  operation: number | null;
  continuable: boolean;
  discardable: boolean;
  volumes: {
    /** The stack's volume it is for, or was. */
    role: string;
    from: string;
    /** null: not in Incus, or not known when `incus` is unknown. */
    kept: RestoreVolume | null;
    incoming: RestoreVolume | null;
  }[];
}

export interface UnrecordedRestoreVolume extends RestoreVolume {
  restore: string;
  role: string;
  kind: RestoreVolumeKind;
}

export interface StackRestores {
  /** `unknown`: the volumes could not be read, so none is shown as absent. */
  incus: 'ok' | 'unknown';
  reason: string | null;
  /** Newest first. */
  restores: StackRestore[];
  /** Volumes that carry a restore's keys and have no record. */
  unrecorded: UnrecordedRestoreVolume[];
}
