// The manifest's TypeScript types, generated from schema/stack.v1.json, the single source
// (ADR 0004). `npm run gen:types` writes them; `--check` fails when the committed file is not
// what the schema generates today (make check-frontend-types).
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { compile } from 'json-schema-to-typescript';

const here = dirname(fileURLToPath(import.meta.url));
const schemaPath = resolve(here, '../../schema/stack.v1.json');
const outPath = resolve(here, '../src/app/core/generated/stack.v1.ts');

const schema = JSON.parse(readFileSync(schemaPath, 'utf8'));
const banner =
  '/* Generated from schema/stack.v1.json by frontend/scripts/generate-types.mjs.\n' +
  '   Do not edit: change the schema and run `npm run gen:types`. */';
const generated = await compile(schema, 'Stack', {
  bannerComment: banner,
  additionalProperties: false,
  style: { singleQuote: true, printWidth: 100 },
  unknownAny: true,
  // A bounded list is a plain array: a union of one tuple per length is a thousand lines.
  maxItems: -1,
});

if (process.argv.includes('--check')) {
  let committed = '';
  try {
    committed = readFileSync(outPath, 'utf8');
  } catch {
    // missing counts as stale
  }
  if (committed !== generated) {
    console.error(
      'check-frontend-types: frontend/src/app/core/generated/stack.v1.ts is not what ' +
        'schema/stack.v1.json generates; run `npm run gen:types` in frontend/',
    );
    process.exit(1);
  }
  console.log('check-frontend-types: OK');
} else {
  writeFileSync(outPath, generated);
  console.log(`wrote ${outPath}`);
}
