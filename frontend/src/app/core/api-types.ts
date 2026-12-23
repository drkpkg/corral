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

export interface Stack {
  id: string;
  name: string;
  project: string;
  member: string | null;
  role: 'ingress' | null;
  status: string;
  latest_revision: number;
  applied_revision: number | null;
  created_by: string;
  created_at: string;
  secrets?: StackSecret[];
  last_operation?: Operation | null;
  routes?: Route[];
  /** In the list only: the applied revision's services, for the map (docs/design.md, "Mapa"). */
  services?: StackService[];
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

/** `backup` freezes the volumes, `backup-store` sends them (ADR 0020). */
export type OperationKind = 'apply' | 'delete' | 'backup' | 'backup-store' | 'backup-check';

export interface Operation {
  id: number;
  kind: OperationKind;
  status: string;
  /** null for the backup kinds. */
  plan: string | null;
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
  /** `stored`: all of it is on the target. `readable`: corral read it all back and it matched. */
  status: 'running' | 'stored' | 'readable' | 'failed' | 'unknown';
  revision: number;
  volumes: { name: string; bytes: number | null; sha256: string | null }[];
  /** The size of the volumes' archives. */
  bytes_read: number | null;
  /** What was sent after deduplication. */
  bytes_added: number | null;
  error: string | null;
  check_error: string | null;
  readable_at: string | null;
  /** It is being read back now. Its status stays what it was until that ends. */
  checking: boolean;
  created_by: string;
  created_at: string;
  finished_at: string | null;
  operation: number | null;
}

export interface BackupsView {
  backups: Backup[];
  /** One stack's list only: the volumes its applied revision marks `backup: true`. */
  volumes?: string[];
}
