/** One label per technical state (shared/ui/status-pill.component.ts, docs/design.md). */
export const es = {
  instance: {
    running: 'En ejecución', stopped: 'Detenida', frozen: 'Congelada', starting: 'Iniciando…',
    stopping: 'Deteniendo…', freezing: 'Congelando…', thawed: 'En ejecución', migrating: 'Migrando…',
    restarting: 'Reiniciando…', error: 'Error', unknown: 'Sin datos',
  },
  member: { online: 'En línea', evacuated: 'Evacuado', degraded: 'Degradado', offline: 'Sin conexión', unknown: 'Sin datos' },
  stack: {
    new: 'Nuevo', applying: 'Aplicando…', active: 'Activo', failed: 'Falló', unknown: 'Desconocido',
    deleting: 'Borrando…', deleted: 'Borrado', restoring: 'Restaurando…',
  },
  operation: { pending: 'En cola', running: 'En curso', completed: 'Completada', failed: 'Fallida', unknown: 'Desconocida' },
  step: { pending: 'Pendiente', running: 'En curso', succeeded: 'Hecho', failed: 'Falló', unknown: 'Desconocido', skipped: 'Omitido' },
  plan: { ready: 'Por aplicar', applied: 'Aplicado', stale: 'Caducado' },
  backup: {
    running: 'En curso', stored: 'Guardada', readable: 'Legible', verified: 'Verificada', failed: 'Fallida',
    unknown: 'Desconocida', deleting: 'Eliminando…', 'delete-failed': 'No eliminada',
  },
  schedule: {
    scheduled: 'Programada', running: 'En curso', waiting: 'En espera', failed: 'Copia fallida',
    'not-started': 'No empezó', unreadable: 'Sin confirmar', unverified: 'Sin verificar', 'copy-left': 'Queda un clon',
  },
  run: { completed: 'Completada', failed: 'Fallida', missed: 'No empezó' },
  restore: { running: 'En curso', completed: 'Completada', failed: 'Fallida', unknown: 'Desconocida' },
};

export const en: typeof es = {
  instance: {
    running: 'Running', stopped: 'Stopped', frozen: 'Frozen', starting: 'Starting…',
    stopping: 'Stopping…', freezing: 'Freezing…', thawed: 'Running', migrating: 'Migrating…',
    restarting: 'Restarting…', error: 'Error', unknown: 'No data',
  },
  member: { online: 'Online', evacuated: 'Evacuated', degraded: 'Degraded', offline: 'Offline', unknown: 'No data' },
  stack: {
    new: 'New', applying: 'Applying…', active: 'Active', failed: 'Failed', unknown: 'Unknown',
    deleting: 'Deleting…', deleted: 'Deleted', restoring: 'Restoring…',
  },
  operation: { pending: 'Queued', running: 'Running', completed: 'Completed', failed: 'Failed', unknown: 'Unknown' },
  step: { pending: 'Pending', running: 'Running', succeeded: 'Done', failed: 'Failed', unknown: 'Unknown', skipped: 'Skipped' },
  plan: { ready: 'Ready to apply', applied: 'Applied', stale: 'Stale' },
  backup: {
    running: 'Running', stored: 'Stored', readable: 'Readable', verified: 'Verified', failed: 'Failed',
    unknown: 'Unknown', deleting: 'Deleting…', 'delete-failed': 'Not deleted',
  },
  schedule: {
    scheduled: 'Scheduled', running: 'Running', waiting: 'Waiting', failed: 'Backup failed',
    'not-started': 'Did not start', unreadable: 'Not confirmed', unverified: 'Not verified', 'copy-left': 'Copy left behind',
  },
  run: { completed: 'Completed', failed: 'Failed', missed: 'Did not start' },
  restore: { running: 'Running', completed: 'Completed', failed: 'Failed', unknown: 'Unknown' },
};
