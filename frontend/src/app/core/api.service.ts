import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { firstValueFrom } from 'rxjs';

import { isUnreachable, markUnansweredChange } from './api-error';
import {
  ActivityEvent,
  AnyPlan,
  Backup,
  BackupTarget,
  BackupsView,
  BackupTargetsView,
  ClearPlan,
  Cluster,
  ConfigKey,
  CreateInstanceResult,
  Hardware,
  InstanceActionResult,
  InstanceDetail,
  ImageActionResult,
  ImagesView,
  InstanceHistoryEntry,
  InventoryView,
  JoinOptions,
  JoinTicket,
  LastBackupLevel,
  MemberChanges,
  MemberDetail,
  MembersView,
  NewBackupTarget,
  NewInstance,
  Operation,
  PathInfo,
  Plan,
  PoolsView,
  PutStackResult,
  RemoteImagesView,
  RestoreOptions,
  RestorePlan,
  RestoreRequest,
  Revision,
  SettingValue,
  Stack,
  StacksView,
  StackRestores,
  TrustView,
  ValidateResult,
  WarningsView,
} from './api-types';

const V1 = '/api/v1';

/** Every call the panel makes, in one place. Each returns a promise; errors are problem+json. */
@Injectable({ providedIn: 'root' })
export class ApiService {
  private readonly http = inject(HttpClient);

  private get<T>(path: string): Promise<T> {
    return firstValueFrom(this.http.get<T>(V1 + path));
  }

  /**
   * A call that changes something. When corral does not answer it, the request may still have
   * arrived, so the failure is marked and its message says the outcome is unknown.
   */
  private send<T>(
    method: 'POST' | 'PUT' | 'PATCH' | 'DELETE',
    path: string,
    body: unknown = {},
  ): Promise<T> {
    return this.ask<T>(method, path, body).catch((error: unknown) => {
      if (isUnreachable(error)) {
        markUnansweredChange(error);
      }
      throw error;
    });
  }

  /** A call with a body that changes nothing, such as a validation. */
  private ask<T>(method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body: unknown = {}): Promise<T> {
    return firstValueFrom(this.http.request<T>(method, V1 + path, { body }));
  }

  cluster = () => this.get<Cluster>('/cluster');
  members = () => this.get<MembersView>('/cluster/members');
  pools = () => this.get<PoolsView>('/cluster/pools');
  inventory = () => this.get<InventoryView>('/cluster/inventory');
  activity = (limit = 100) => this.get<{ events: ActivityEvent[] }>(`/activity?limit=${limit}`);
  growPool = (pool: string, member: string, size: string) =>
    this.send<unknown>('POST', `/cluster/pools/${enc(pool)}/members/${enc(member)}/grow`, { size });
  updateSettings = (changes: {
    stack_pool?: string;
    stack_network?: string;
    ingress_tls?: string;
  }) => this.send<Cluster>('PUT', '/cluster/settings', changes);
  joinOptions = () => this.get<JoinOptions>('/cluster/join');
  addMember = (body: {
    name: string;
    address: string;
    member_config: { entity: string; name: string; key: string; value: string }[];
  }) => this.send<JoinTicket>('POST', '/cluster/join', body);
  revokeJoin = (name: string) => this.send<void>('DELETE', `/cluster/join/${enc(name)}`);
  member = (name: string) => this.get<MemberDetail>(`/cluster/members/${enc(name)}`);
  updateMember = (name: string, changes: MemberChanges) =>
    this.send<MemberDetail>('PATCH', `/cluster/members/${enc(name)}`, changes);
  memberState = (name: string, action: 'evacuate' | 'restore', options: { mode?: string; confirm?: string } = {}) =>
    this.send<InstanceActionResult>('POST', `/cluster/members/${enc(name)}/state`, { action, ...options });
  hardware = (name: string) => this.get<Hardware>(`/cluster/members/${enc(name)}/hardware`);
  certificates = () => this.get<TrustView>('/cluster/certificates');
  images = () => this.get<ImagesView>('/cluster/images');
  remoteImages = (refresh = false) => this.get<RemoteImagesView>(`/cluster/images/remote${refresh ? '?refresh=1' : ''}`);
  pullImage = (project: string, image: { incus: string } | { oci: string }, type: 'container' | 'vm') =>
    this.send<ImageActionResult>('POST', '/cluster/images', { project, image, type });
  deleteImage = (project: string, fingerprint: string) =>
    this.send<ImageActionResult>('DELETE', `/cluster/images/${enc(project)}/${enc(fingerprint)}`);
  warnings = () => this.get<WarningsView>('/cluster/warnings');
  acknowledgeWarning = (uuid: string) =>
    this.send<WarningsView>('POST', `/cluster/warnings/${enc(uuid)}/acknowledge`);
  enableIngress = (member: string) =>
    this.send<Plan>('POST', `/cluster/members/${enc(member)}/ingress`);

  backupTargets = () => this.get<BackupTargetsView>('/backups/targets');
  createBackupTarget = (body: NewBackupTarget) => this.send<BackupTarget>('POST', '/backups/targets', body);
  updateBackupTarget = (name: string, settings: Record<string, SettingValue>) =>
    this.send<BackupTarget>('PUT', `/backups/targets/${enc(name)}`, { settings });
  checkBackupTarget = (name: string) => this.send<BackupTarget>('POST', `/backups/targets/${enc(name)}/check`);
  deleteBackupTarget = (name: string) => this.send<void>('DELETE', `/backups/targets/${enc(name)}`);
  recoveryKey = () => this.send<{ recovery_key: string }>('POST', '/backups/recovery-key');
  backups = () => this.get<BackupsView>('/backups');
  stackBackups = (stack: string) => this.get<BackupsView>(`/stacks/${enc(stack)}/backups`);
  createStackBackup = (stack: string, target: string) =>
    this.send<Backup>('POST', `/stacks/${enc(stack)}/backups`, { target });
  checkStackBackup = (id: string) => this.send<Backup>('POST', `/backups/${enc(id)}/check`);
  /** `acceptUnknownSpool`: go ahead although nobody can read the space of its `RestoreSpool`. */
  verifyStackBackup = (id: string, acceptUnknownSpool: boolean) =>
    this.send<Backup>('POST', `/backups/${enc(id)}/verify`, acceptUnknownSpool ? { accept_unknown_spool: true } : {});
  /** Forgets one backup and removes its data from the target. */
  deleteStackBackup = (id: string) => this.send<Backup>('DELETE', `/backups/${enc(id)}`);
  restoreOptions = (id: string) => this.get<RestoreOptions>(`/backups/${enc(id)}/restore-options`);
  restorePlan = (stack: string, body: RestoreRequest) =>
    this.send<RestorePlan>('POST', `/stacks/${enc(stack)}/restore-plans`, body);
  stackRestores = (stack: string) => this.get<StackRestores>(`/stacks/${enc(stack)}/restores`);
  restoreClearPlan = (stack: string, restore: string) =>
    this.send<ClearPlan>('POST', `/stacks/${enc(stack)}/restores/${enc(restore)}/delete-plans`);

  stacks = () => this.get<StacksView>('/stacks');
  /** The deleted ones too: a name can be there more than once. */
  allStacks = () => this.get<StacksView>('/stacks?deleted=true');
  stack = (name: string) => this.get<Stack>(`/stacks/${enc(name)}`);
  revisions = (name: string) => this.get<{ revisions: Revision[] }>(`/stacks/${enc(name)}/revisions`);
  revision = (name: string, number: number) =>
    this.get<Revision>(`/stacks/${enc(name)}/revisions/${number}`);
  validate = (manifest: string) => this.ask<ValidateResult>('POST', '/stacks/validate', { manifest });
  putStack = (name: string, manifest: string, message: string | null) =>
    this.send<PutStackResult>('PUT', `/stacks/${enc(name)}`, { manifest, message });
  setSecret = (stack: string, secret: string, value: string) =>
    this.send<unknown>('PUT', `/stacks/${enc(stack)}/secrets/${enc(secret)}`, { value });
  /** `lastBackup` is for a delete only. Left out, the manifest decides. */
  plan = (stack: string, kind: 'apply' | 'delete', lastBackup?: Exclude<LastBackupLevel, 'verified'>) =>
    this.send<Plan>('POST', `/stacks/${enc(stack)}/plans`, lastBackup ? { kind, last_backup: lastBackup } : { kind });
  getPlan = (id: string) => this.get<AnyPlan>(`/plans/${enc(id)}`);
  apply = (planId: string) => this.send<Operation>('POST', `/plans/${enc(planId)}/apply`);
  operation = (id: number) => this.get<Operation>(`/operations/${id}`);
  resume = (id: number) => this.send<Operation>('POST', `/operations/${id}/resume`);

  private instancePath(project: string, name: string): string {
    return `/instances/${enc(project)}/${enc(name)}`;
  }
  createInstance = (body: NewInstance) => this.send<CreateInstanceResult>('POST', '/instances', body);
  configKeys = () => this.get<{ keys: ConfigKey[] }>('/instances/config-keys');
  instance = (project: string, name: string) =>
    this.get<InstanceDetail>(this.instancePath(project, name));
  instanceConsole = (project: string, name: string) =>
    this.get<{ log: string }>(`${this.instancePath(project, name)}/console`);
  instanceLogs = (project: string, name: string) =>
    this.get<{ logs: string[] }>(`${this.instancePath(project, name)}/logs`);
  instanceLog = (project: string, name: string, log: string) =>
    this.get<{ log: string }>(`${this.instancePath(project, name)}/logs/${enc(log)}`);
  instanceHistory = (project: string, name: string) =>
    this.get<{ actions: InstanceHistoryEntry[] }>(`${this.instancePath(project, name)}/history`);
  instanceState = (project: string, name: string, action: string, force = false) =>
    this.send<InstanceActionResult>('POST', `${this.instancePath(project, name)}/state`, {
      action,
      force,
    });
  instanceConfig = (
    project: string,
    name: string,
    changes: { set?: Record<string, string>; unset?: string[] },
  ) => this.send<InstanceActionResult>('PATCH', `${this.instancePath(project, name)}/config`, changes);
  instanceDevices = (
    project: string,
    name: string,
    changes: { set?: Record<string, Record<string, string>>; unset?: string[] },
  ) => this.send<InstanceActionResult>('PATCH', `${this.instancePath(project, name)}/devices`, changes);
  instanceDelete = (project: string, name: string, confirm: string) =>
    this.send<InstanceActionResult>('POST', `${this.instancePath(project, name)}/delete`, {
      confirm,
    });
  instanceRename = (project: string, name: string, newName: string) =>
    this.send<InstanceActionResult>('POST', `${this.instancePath(project, name)}/rename`, { name: newName });
  instanceMove = (project: string, name: string, member: string) =>
    this.send<InstanceActionResult>('POST', `${this.instancePath(project, name)}/move`, { member });
  instanceCopy = (project: string, name: string, newName: string, member: string) =>
    this.send<InstanceActionResult>('POST', `${this.instancePath(project, name)}/copy`, { name: newName, member });
  instanceRebuild = (project: string, name: string, image: { incus: string } | { oci: string }, confirm: string) =>
    this.send<InstanceActionResult>('POST', `${this.instancePath(project, name)}/rebuild`, { image, confirm });
  backupCreate = (project: string, name: string, backup: string, hours: number) =>
    this.send<InstanceActionResult>('POST', `${this.instancePath(project, name)}/backups`, { name: backup, hours });
  backupDelete = (project: string, name: string, backup: string) =>
    this.send<InstanceActionResult>('DELETE', `${this.instancePath(project, name)}/backups/${enc(backup)}`);
  /** A plain link: the browser downloads it with the session cookie. */
  backupExportUrl = (project: string, name: string, backup: string) =>
    `${V1}${this.instancePath(project, name)}/backups/${enc(backup)}/export`;
  fileStat = (project: string, name: string, path: string) =>
    this.get<PathInfo>(`${this.instancePath(project, name)}/files?${new URLSearchParams({ path })}`);
  fileDownloadUrl = (project: string, name: string, path: string) =>
    `${V1}${this.instancePath(project, name)}/files/content?${new URLSearchParams({ path })}`;
  /** A file's bytes, to show it; the same recorded download as the link. */
  fileContent = (project: string, name: string, path: string) =>
    firstValueFrom(this.http.get(this.fileDownloadUrl(project, name, path), { responseType: 'arraybuffer' }));
  fileUpload = (project: string, name: string, path: string, mode: string, content: Blob) =>
    this.send<InstanceActionResult>('PUT', `${this.instancePath(project, name)}/files/content?${new URLSearchParams({ path, mode })}`, content);
  fileDelete = (project: string, name: string, path: string) =>
    this.send<InstanceActionResult>('DELETE', `${this.instancePath(project, name)}/files?${new URLSearchParams({ path })}`);
  snapshotCreate = (project: string, name: string, snapshot: string) =>
    this.send<InstanceActionResult>('POST', `${this.instancePath(project, name)}/snapshots`, {
      name: snapshot,
    });
  snapshotRestore = (project: string, name: string, snapshot: string, confirm: string) =>
    this.send<InstanceActionResult>(
      'POST',
      `${this.instancePath(project, name)}/snapshots/${enc(snapshot)}/restore`,
      { confirm },
    );
  snapshotDelete = (project: string, name: string, snapshot: string) =>
    this.send<InstanceActionResult>(
      'DELETE',
      `${this.instancePath(project, name)}/snapshots/${enc(snapshot)}`,
    );
}

function enc(segment: string): string {
  return encodeURIComponent(segment);
}
