import type { OperationKind } from '../../api-types';

/** An operation (features/operations). */
export const es = {
  heading: (id: number) => `Operación ${id}`,
  eyebrows: {
    apply: (stack: string) => `aplicar ${stack}`,
    delete: (stack: string) => `borrado de ${stack}`,
    backup: (stack: string) => `copia de ${stack}`,
    'backup-store': (stack: string) => `envío de la copia de ${stack}`,
    'backup-check': (stack: string) => `comprobación de una copia de ${stack}`,
    'restore-import': (stack: string) => `importación de una copia en ${stack}`,
    restore: (stack: string) => `restauración de ${stack}`,
    'restore-clear': (stack: string) => `borrado de volúmenes de ${stack}`,
  } satisfies Record<OperationKind, (stack: string) => string>,
  goToStack: 'Ir al stack',
  madeBy: (who: string) => `Hecha por ${who}`,
  finished: (when: string) => `terminó ${when}`,
  progress: 'Progreso',
  progressOf: (id: number) => `Progreso de la operación ${id}`,
  progressLabel: (done: number, total: number, percent: number) => `${done} de ${total} pasos · ${percent} %`,
  now: (step: string) => `Ahora: ${step}`,
  failed: 'La operación falló.',
  unknownResult: 'Resultado desconocido.',
  unknownExplained:
    'Desconocido no es fallido: algo no se pudo confirmar a tiempo. Planifica de nuevo desde el stack: el plan propone solo lo que falta.',
  unknownBackup: 'No se pudo confirmar el resultado a tiempo.',
  unknownRestore:
    'Desconocido no es fallido: algo no se pudo confirmar a tiempo. La restauración se continúa desde la página del stack, y lo ya hecho no se repite.',
  restoreNotFinished: 'La restauración no terminó. Desde la página del stack se continúa, o se borra lo que dejó.',
  nextOperation: (id: number) => `La operación ${id} es la siguiente de esta restauración.`,
  goToNext: (id: number) => `Ir a la operación ${id}`,
  resume: 'Reanudar',
  resumeHint: 'Si el worker murió, retoma donde quedó.',
  readFailed: 'No se pudo leer la operación.',
  resumeFailed: 'No se pudo reanudar.',
};

export const en: typeof es = {
  heading: (id) => `Operation ${id}`,
  eyebrows: {
    apply: (stack) => `apply ${stack}`,
    delete: (stack) => `delete ${stack}`,
    backup: (stack) => `backup of ${stack}`,
    'backup-store': (stack) => `backup upload of ${stack}`,
    'backup-check': (stack) => `backup check of ${stack}`,
    'restore-import': (stack) => `import of a backup into ${stack}`,
    restore: (stack) => `restore of ${stack}`,
    'restore-clear': (stack) => `delete of volumes of ${stack}`,
  },
  goToStack: 'Go to stack',
  madeBy: (who) => `Made by ${who}`,
  finished: (when) => `finished ${when}`,
  progress: 'Progress',
  progressOf: (id) => `Progress of operation ${id}`,
  progressLabel: (done, total, percent) => `${done} of ${total} steps · ${percent} %`,
  now: (step) => `Now: ${step}`,
  failed: 'The operation failed.',
  unknownResult: 'Unknown result.',
  unknownExplained:
    'Unknown is not failed: something could not be confirmed in time. Plan again from the stack: the plan proposes only what is missing.',
  unknownBackup: 'The result could not be confirmed in time.',
  unknownRestore:
    'Unknown is not failed: something could not be confirmed in time. The restore is continued from the stack page, and what is already done is not repeated.',
  restoreNotFinished: 'The restore did not finish. From the stack page it can be continued, or what it left can be deleted.',
  nextOperation: (id) => `Operation ${id} is the next one of this restore.`,
  goToNext: (id) => `Go to operation ${id}`,
  resume: 'Resume',
  resumeHint: 'If the worker died, picks up where it left off.',
  readFailed: 'Could not read the operation.',
  resumeFailed: 'Could not resume.',
};
