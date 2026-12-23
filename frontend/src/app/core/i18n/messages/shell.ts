/** The signed-in shell (layout/) and the sign-in page (features/login/). */
export const es = {
  nav: {
    main: 'Principal',
    dashboard: 'Dashboard',
    map: 'Mapa',
    instances: 'Instancias',
    nodes: 'Nodos',
    storage: 'Almacenamiento',
    backups: 'Copias',
    images: 'Imágenes',
    stacks: 'Stacks',
    activity: 'Actividad',
    settings: 'Ajustes',
  },
  roles: { viewer: 'Lector', operator: 'Operador', admin: 'Administrador' } as Record<string, string>,
  signOut: 'Cerrar sesión',
  signingOut: 'Saliendo…',
  language: 'Idioma',
  connection: {
    lost: 'Sin conexión con corral.',
    detail: (when: string) =>
      `${when ? `Última respuesta: ${when}. ` : ''}Los datos en pantalla son los últimos que se leyeron. Se reintenta cada 5 s.`,
    checking: 'Comprobando…',
  },
  titles: {
    login: 'Entrar', dashboard: 'Dashboard', map: 'Mapa', instances: 'Instancias',
    newInstance: 'Nueva instancia', instance: 'Instancia', nodes: 'Nodos', node: 'Nodo',
    storage: 'Almacenamiento', backups: 'Copias', restore: 'Restaurar copia', images: 'Imágenes', activity: 'Actividad', stacks: 'Stacks',
    newStack: 'Nuevo stack', stack: 'Stack', editStack: 'Editar stack', plan: 'Plan',
    operation: 'Operación', settings: 'Ajustes',
  },
  login: {
    title: 'Iniciar sesión',
    subtitle: 'Con tu usuario de Kerberos.',
    username: 'Usuario',
    password: 'Contraseña',
    submit: 'Entrar',
    submitting: 'Comprobando…',
    failed: 'No se pudo entrar.',
  },
};

export const en: typeof es = {
  nav: {
    main: 'Main',
    dashboard: 'Dashboard',
    map: 'Map',
    instances: 'Instances',
    nodes: 'Nodes',
    storage: 'Storage',
    backups: 'Backups',
    images: 'Images',
    stacks: 'Stacks',
    activity: 'Activity',
    settings: 'Settings',
  },
  roles: { viewer: 'Viewer', operator: 'Operator', admin: 'Administrator' },
  signOut: 'Sign out',
  signingOut: 'Signing out…',
  language: 'Language',
  connection: {
    lost: 'No connection to corral.',
    detail: (when) =>
      `${when ? `Last answer: ${when}. ` : ''}The data on screen is the last that was read. Retrying every 5 s.`,
    checking: 'Checking…',
  },
  titles: {
    login: 'Sign in', dashboard: 'Dashboard', map: 'Map', instances: 'Instances',
    newInstance: 'New instance', instance: 'Instance', nodes: 'Nodes', node: 'Node',
    storage: 'Storage', backups: 'Backups', restore: 'Restore backup', images: 'Images', activity: 'Activity', stacks: 'Stacks',
    newStack: 'New stack', stack: 'Stack', editStack: 'Edit stack', plan: 'Plan',
    operation: 'Operation', settings: 'Settings',
  },
  login: {
    title: 'Sign in',
    subtitle: 'With your Kerberos user.',
    username: 'Username',
    password: 'Password',
    submit: 'Sign in',
    submitting: 'Checking…',
    failed: 'Could not sign in.',
  },
};
