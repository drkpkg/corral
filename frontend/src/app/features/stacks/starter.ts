import { t } from '../../core/i18n';

/** The manifest a new stack starts from: small, valid, and every line worth reading. */
export const starter = (): string => `apiVersion: corral/v1
kind: Stack
metadata:
  name: demo                  # ${t().stacks.editor.starterName}
  project: default
  description: Un servidor web de prueba
spec:
  placement: {group: default}
  services:
    web:
      image: {oci: docker.io/library/nginx:1.27}
      resources: {cpu: 1, memory: 256MiB, disk: 2GiB}
      files:
        - path: /usr/share/nginx/html/index.html
          content: |
            <p>Hola desde \${stack.name} en \${stack.member}</p>
      probes:
        ready: {http: {port: 80, path: /, expect: 200}, timeout: 60s}
`;
