# The panel's design: Corral Design System v2.1

The panel follows "Corral Design System v2.1", a canvas of seven boards: cover and colour,
foundations, domain states, controls and feedback, metrics and inventory, instance detail, and
the cluster dashboard (October 2026). This page is what the code holds of it, and where.
`frontend/src/styles.css` holds the tokens, `frontend/src/app/shared/ui/` the components, and
`frontend/src/app/shared/format.ts` the formats. `make check-frontend-styles` fails on any
class that is not a token.

## Tokens

There are two layers. The primitives (blue-600 `#1769D2`, slate-900 `#172B46`, …) appear once,
as the values of semantic tokens in `@theme`. Components name only the semantic tokens.

| Token (Tailwind name) | Primitive | Use |
| --- | --- | --- |
| `canvas` | slate-50 `#F4F7FB` | application background |
| `surface` | white | cards, panels, tables |
| `sunken` | slate-100 `#EEF2F7` | table headers, wells, skeletons |
| `line` / `line-soft` / `line-strong` | slate-200 / 100 / 400 | borders / inner dividers / dashed "no data" |
| `ink` / `ink-soft` / `muted` / `faint` | slate-900 / 700 / 500 / 400 | text: primary (13.3:1), strong secondary, secondary (5.2:1), disabled |
| `accent`, `accent-strong`, `accent-soft` | blue-600 / 700 / 50 | primary action, link, selection and focus / hover / selected row |
| `brand`, `brand-mid`, `brand-strong` | navy-900 `#0F2747` / 800 / 700 | the sidebar, the mark's back C / the mark's container / the sidebar's active item |
| `mark` | orange `#FF6A00` | the mark's enclosure and the active section's icon. Never text: 3.4:1 on `brand-strong`. |
| `success`, `warning`, `danger`, `info`, `neutral` (+ `-bg`, `-border`) | green-700, amber-700, red-700, info-700, slate-700 | states, each AA on its own background |
| `unknown` (+ `-bg`, `-border`) | slate-700 on white, slate-400 dashed | "Sin datos": corral got no answer |
| `chart-cpu`, `chart-memory`, `chart-storage`, `chart-net`, `chart-net-tx` | blue-600, purple-600, teal-600, orange-600, indigo `#5b5fc7` | data series. Network traffic is a mirrored area chart: received (`chart-net`) above a baseline, sent (`chart-net-tx`) below, on one scale, each with its arrow and word. |

Type uses IBM Plex Sans for words and IBM Plex Mono for machine values (names, keys,
addresses), self-hosted, with tabular figures throughout:
- `text-meta` 12/16;
- `text-small` 13/20 (table cells, code);
- `text-body` 14/20;
- `text-section` 18/26/600;
- `text-metric` 24/32/600;
- `text-title` 28/36/600.

Radii are `rounded-control` 4 (controls, badges), `rounded-card` 8 (cards) and `rounded-panel`
12 (panels, dialogs). Shadows are `shadow-raised` (menus, tooltips, toasts) and `shadow-dialog`.
At rest, elevation is the border.

Focus is a 2 px `accent` outline, offset 2 px, on `:focus-visible` only. Motion is 120 ms
(hover), 200 ms (menus) and 280 ms (dialogs). With `prefers-reduced-motion`, nothing moves.

## Marca

The mark is "the corral C" (board, October 2026): an orange hexagonal C, the enclosure, in front of
a navy one, around a container (a cube). `frontend/src/app/shared/ui/logo.component.ts` draws it
from the tokens, with an `onBrand` variant for the sidebar (white back C and cube);
`frontend/public/favicon.svg` is the same geometry on a 64 grid, switching to that variant under
`prefers-color-scheme: dark`. The wordmark is "corral" in lower case, IBM Plex Sans bold, beside
the mark. Clear space around the mark is the height of the inner C.

## States

Each state Incus or corral reports has one label per language (ADR 0019), one tone and one icon shape, so it
reads without colour (`shared/ui/status-pill.component.ts`).

| Kind | States |
| --- | --- |
| Instance | En ejecución (dot) · Detenida (square) · Congelada (pause) · Iniciando… / Deteniendo… / Migrando… (turning ring) · Error (cross) · Sin datos (empty ring, dashed) |
| Node | En línea · Evacuado · Degradado (online with a critical threshold crossed, derived by corral) · Sin conexión · Sin datos |
| Operation | En cola · En curso · Completada · Fallida · Desconocida |
| Scheduled backups of a stack | Programada · En curso · En espera · Copia fallida · No empezó · Sin confirmar · Sin verificar · Queda un clon |
| Backup | En curso · Guardada · Legible · Verificada · Fallida · Desconocida · Eliminando… · No eliminada |
| Scheduled run | Completada · Fallida · No empezó |

Error means Incus reported a failure. Sin datos means corral got no answer. The two never share
a colour or a shape (ADR 0005).

## Components

- **Button** (`corralButton`): primary, secondary, danger, ghost. 36 px high, 44 under a finger.
  Its label is a verb with an object ("Eliminar instancia"). While it runs, `[busy]` is set and
  the label is the gerund ("Eliminando…").
- **MetricCard**: a label and its share, "used of total", a bar coloured at 75 % and 90 %, and a
  line of meta. Its states are loading, partial ("2 de 3 nodos reportando"), stale (greyed, with
  "Última lectura hace 40 s"; see "Connection") and no data (a dash and a striped bar).
- **ResourceUsageBar** (`corral-usage-bar`): the same thresholds. Without a limit it is striped
  and says "sin límite".
- **NodeHealthCard** (`features/nodes/node-card.component.ts`), and the **DataTable** of
  instances (`features/instances/instance-table.component.ts`): search, filter chips, sortable
  headers with `aria-sort`, figures right-aligned. The selected row is blue-50 with a 3 px bar
  (`aria-selected`). 10 rows to a page (`corral-pager`).
- **Tabs**: the instance detail always has eight, in this order. Resumen, Logs, Recursos,
  Almacenamiento, Red, Snapshots, Backups, Actividad. An admin also sees Archivos, before
  Actividad. The three with forms (Recursos, Snapshots, Backups) stay mounted, so a look at
  another tab loses nothing typed. Archivos is mounted at its first visit, because it reads the
  instance's root when it starts, and stays mounted after that.
- **Dialog**: on native `<dialog>`. A destructive one lists what goes and what stays. What it asks
  for is in "Confirmation". While its action runs it is `[busy]` and stays open, and a refusal
  shows inside it, above its buttons. It is busy until the read that follows the action has
  ended, so its button cannot send the action twice.
- **Alert**: info, success and warning are `role="status"`. Danger is `role="alert"` and stays
  until it is resolved.
- **Toast**: bottom left, at most three, gone after 5 s, paused while hovered. A toast is never
  the only way to an action.
- **Sparkline**: a gap where a value is unknown, never a zero.

## Formats (es-BO, or en-US in English)

The examples are es-BO; in English the decimal is a point and the words are English ("2 min ago").

- Numbers use a comma decimal, with one decimal under 100 and none from 100: "4,7 GiB",
  "18,2 %", "310 Mbit/s".
- Memory and disk are in binary units, the network in bits per second, with a thin space before
  the unit.
- Times are relative under 24 h ("hace 2 min") and absolute after ("13/10 18:40"). The tooltip
  always gives the full date and zone. A relative time counts on while it is on screen
  (`core/clock.ts`).
- Unknown is never 0: a dash in tables, "Sin datos" in cards.

## Copy

Every word is a message in `core/i18n/messages/`, in Spanish and English (ADR 0019).

The interface shows; it does not explain itself.
- A page header is a title and its actions. `description` is for a live line of data (quorum,
  counts, last update), never for what the screen is.
- A field's `hint` is a constraint or a consequence the control cannot show (a format, a limit,
  what is lost). A standard control gets none.
- `tip` (page, card, field) holds a definition or a safety fact that is needed rarely: the free
  formula in Almacenamiento, what an unrestricted certificate means.
- An empty list says what is missing ("Sin stacks", "Sin snapshots") and offers the action that
  fills it. `corral-empty-state` takes a `hint` only for a reason the reader could not guess.
- Destructive dialogs keep what is lost and what is kept. Security facts (secrets in backups,
  tokens shown once) stay visible.

## Dashboard

The dashboard opens with "Requiere atención", a list of what someone should look at, worst first
(`features/dashboard/attention.ts`):

1. a node that is offline, a stack whose last operation failed, a stack whose scheduled backups
   need attention, and an Incus warning of high severity;
2. what corral does not know: a node it could not read, a stack whose last operation was not
   confirmed, and the warnings themselves when Incus could not be asked;
3. a degraded node, a stack whose temporary copy could not be deleted, and a warning of moderate
   severity;
4. warnings of low severity, and after them the ones an operator marked as seen.

A stack's scheduled backups need attention when the last one failed, when it did not start, or
when the last check or verification could not confirm the backup (ADR 0020). The API decides that
and gives the reason, and the row shows its first line. A run that waits for another operation is not listed.

Each row says why it is there and links to its node, stack or instance. An operator marks a
warning as seen from the row. The card is hidden while the list is empty. Below it come the
capacity cards, the nodes, and every instance with the selected one's lines.

## Connection

The panel says when what it shows is old.

- When corral does not answer, the shell shows one banner above every page: "Sin conexión con
  corral.", the time of the last answer, and Reintentar. The panel asks corral again every 5 s,
  and the pages read again when it answers. While the banner shows, a page adds no error of its
  own for the same failure (`core/connection.service.ts`).
- "Does not answer" is a request with no response, or a 502, 503 or 504 without a problem body,
  which is a proxy answering for corral. corral's own 502 and 503 carry one (Incus or the KDC did
  not answer) and are shown by the page that asked (`core/api-error.ts`). A download asks for
  bytes, so its problem body arrives as bytes and is read the same way.
- A call that corral did not answer is never reported as a refusal. A read says "corral no
  respondió." A change says that nobody knows whether it was made, because the request may have
  arrived before the connection dropped. `ApiService` marks the calls that change something
  (`core/api.service.ts`). A dialog shows this message itself, since the banner is behind its
  backdrop.
- A monitor sample older than 15 s is stale. The cards that show it turn grey and say "Última
  lectura hace 40 s". The instance table and the node cards drop its figures: a dash, or "Sin
  métricas". The age counts from the sample's arrival, so a browser clock that differs from the
  server's changes nothing (`core/monitor.service.ts`, `core/cluster.store.ts`).

## Forms

- A form resets after its own success and at no other time. A refused save, a poll and any other
  action on the page leave its fields as they are. While nothing was typed, a form follows what
  the server holds (`shared/draft.ts`). The node page's config form follows the same rule:
  evacuate and restore read the member again and leave the form alone.
- A refusal shows next to what caused it: inside the open dialog, or under the form that was
  sent. The alert at the top of a page is for a failed read and for the header's actions.
- On the instance page each tab with a form is a component with its own state
  (`features/instances/resources.component.ts`, `snapshots.component.ts`,
  `backups.component.ts`). They share one runner, `InstanceActions`, which reads the instance
  again after every action and resets nothing.
- The file editor on Archivos keeps an edit until its own save, Descartar, or the delete of that
  file. Opening another file puts the edit aside, and the tree marks the file with a dot. Coming
  back shows the edit from memory, without reading the file again (`files.component.ts`).

## Confirmation

What a delete asks for follows what it destroys.

| What goes | What is asked |
| --- | --- |
| A snapshot, an instance backup, a file, a cached image | One dialog that names it, with a danger button |
| An unmanaged instance or a backup target; restoring a snapshot, rebuilding, evacuating a node | The name typed back |
| A stack's backup | Its stack's name typed back, with a warning when it is the newest complete backup of the stack or the only one |
| A stack, on its delete plan | Whether a last backup is taken and to what level, the list of what is lost for good (instances, volumes, routes), then the stack's name typed back, with a warning beside it when there is no last backup or it is less than the manifest asks |

While a dialog's action runs, Escape, the backdrop and Cancelar do nothing, and the dialog stays
open until the answer is in. A refusal shows inside it and keeps what was typed. Success closes
it.

## Navigation

The sidebar has Dashboard, Mapa, Instancias, Nodos, Almacenamiento, Copias, Imágenes, Stacks,
Actividad and Ajustes. Below 1024 px it stacks above the view. The old addresses `/inventory` and `/monitor`
redirect to Instancias and the Dashboard. Imágenes has a disc icon: an Incus image is an OS image,
not a picture.

## Copias

`/backups` manages backup targets and lists every stack's backups under them (ADR 0020). A stack's
page shows its scheduled backups, lists its own backups, takes one by hand and lists its restores;
an ingress stack has none of these sections.

- Both pages use one list (`features/backups/backup-list.component.ts`): date, target, status, size
  (the volumes' archives), sent (what was new after deduplication), who and the operation, with the
  stack in front on `/backups`. A failed backup shows its error, and a failed check its own. An
  error can carry the output of a `pre` command, so the row shows its first line and links to the
  operation for the rest. A stored backup with an error is complete: the row says so, in amber, with
  the step that failed after it.
- The statuses are En curso, Guardada (all of it is on the target), Legible (corral read it all back
  and it matched), Verificada (corral restored it to an isolated copy of its stack and the copy's
  services answered), Fallida, Desconocida and Eliminando…. The heading's tip defines Guardada,
  Legible and Verificada. A deletion that failed leaves the backup in the API's `deleting` state and lets an admin
  ask again, and the row then says "No eliminada".
- "Quién" says "la programación" for a scheduled backup, with the time it was due in its tooltip.
  Operations and Actividad use the same words (`shared/principal.ts`). A backup whose stack was
  deleted shows the stack's name with a "borrado" badge and no link.
- An operator takes a backup from a dialog that names the volumes and asks for the target. A refusal
  (an open operation, the recovery key not downloaded, no space) is shown there as sent. With no
  volume marked `backup: true` the section says so and has no button; with no target it links to
  `/backups`. The target the manifest declares comes selected and is marked as such, and the dialog
  lists the `pre` commands that run first.
- An operator checks a complete backup (Guardada, Legible or Verificada), which reads it back whole.
  A check that could not confirm it says so in amber while the backup keeps its level, because the
  target may only have been down, and in red once it is Guardada.
- An operator verifies a complete backup from "Verificar…" on its row. The dialog says what corral
  will do (`features/backups/verify-dialog.component.ts`). A refusal is shown there with its
  `problems`. When only the space where Incus writes the archives is unknown, the dialog shows the
  same warning and checkbox as a restore (`features/backups/spool-notice.component.ts`). The row
  keeps its status while it is verified. A verification that did not end well leaves its reason
  there in amber, because the backup can still be good.
- While a verification has a temporary copy of the stack, the stack's page says so above its
  backups, with the member and the operation. A copy that could not be deleted is a warning with
  the reason, and says that corral will try again. When its stack is deleted or declares no backups
  any more, `/backups` and the dashboard say it. In Spanish the panel calls it "clon temporal",
  since "copia" is the word for a backup.
- An admin deletes a backup from "Eliminar…" on its row, when the API says it is `deletable`. The
  dialog says that it cannot be recovered. The API does not refuse the deletion of a stack's newest
  or only complete backup, so the dialog warns about it (`features/backups/backup-rows.ts`).
- The list is read every 1.5 s while a backup is made, checked, verified or deleted, while a
  temporary copy is in use or being deleted, while a scheduled run is going, and while one waits
  for another operation. A deletion that failed, a run that is refused and a copy left behind do
  not end by themselves, so none of them keeps it reading.
- A schedule on screen is read again when the first of its next times passes, and every 5 s for the
  30 s after that, because corral's clock looks every 20 s (`features/backups/due-reads.ts`).
- An operator restores a complete backup from "Restaurar…" on its row, which opens
  `/backups/<id>/restore`. The list does not carry the reason a backup cannot be restored, so
  every such row has the link and the page says whether the backup can be restored.

Scheduled backups (`features/backups/backup-schedule.component.ts`), above the list on the stack's
page when its applied manifest declares `backups`:

- The card shows the schedule as written, the target, what is kept, the check and the weekly
  cleanup with their next and last times, whether the check also verifies, whether deleting the
  stack takes a last backup, and the `pre` commands. When the manifest asks to verify and the stack
  cannot be copied, a warning gives the reasons. It has no form: all of it changes
  in the manifest. A stack without `backups` says "Sin copias programadas."
- Every time on the card is on the clock of corral's host, the zone its schedules are written in,
  and names that zone: "24/12 03:00 (America/La_Paz)". The tooltip has the browser's own time.
- What needs attention is a red alert with the first line of its reason and its operation. A
  temporary copy left behind is amber, and is said once when the page already shows that copy. A run
  that waits for another operation is an information alert, and one that is refused is a warning
  that says corral keeps trying. When the refusal is also what needs attention it is shown once.
- Under it are the last runs that ended, with the time each was due, its status, its reason and its
  operation.
- The stack list has a "Copias" column with one status per stack. A fault comes before what is
  going on, and its reason links to the stack. The list has a dash for a stack with no schedule.
- A revision that changes only `backups` gives a plan with no actions. The plan page says that
  nothing changes in Incus and that applying puts the revision into effect with what its notes say,
  and keeps the apply button.
- The weekly cleanup, the deletion of a backup and the deletion of a temporary copy are operations.
  Their page links to `/backups`, since their stack may be deleted.

A stack's delete and its last backup:

- The delete plan opens with "Última copia" (`features/plans/last-backup.component.ts`): what is
  done before anything is deleted, the target, the volumes in the backup and the ones it does not
  hold. When none is taken it says whether the manifest or the plan decided that. A plan with no
  `last_backup` was made by an older corral, and the card asks to plan again.
- The card has a button for each other last backup the delete could have, up to the level the
  manifest asks for. Each makes a new plan. The warning beside the name field says what this plan
  skips.
- A refused delete plan is shown with its `problems` where it was asked for: the stack's page, the
  dialog in the instance list or the plan (`features/plans/delete-refusal.component.ts`). When the
  refusal carries lower levels in `last_backup.offers`, each is a button. The panel never asks for
  a lower level by itself.
- A delete with a last backup is several operations. The operation page follows them as it does a
  restore's. While the backup is made it says that nothing of the stack is deleted yet, and when one
  of those operations fails or ends unknown, that the delete stopped there and nothing was deleted.
- The stack's page says the same from `deletion` (`features/stacks/deletion.ts`), with the first
  line of the error and a link to the operation. It is read every 5 s while the delete runs, and
  goes to the stack list once the stack is gone.
- A verification outside a delete ends with the deletion of its temporary copy. The page goes on to
  that operation when the verification completes. When it fails the page stays, so its reason can
  be read, and links to the next. A failed deletion of the copy says nothing about the backup, and
  its page says so.

A temporary copy's instances are listed as "clon temporal de" their stack, with a link to it, in the
instance list, on their own page and, for its volumes, in Almacenamiento. They have no checkbox,
delete button, state action, terminal, screen or Archivos tab, and their snapshots and backups can
only be read. corral makes them and deletes them.

Actividad links a stack only while it exists. A deleted one has its name and a "borrado" badge. A
name can be used again, so an event belongs to the last stack of that name made before it
(`features/activity/stack-link.ts`), read from the stack list with the deleted ones. When that list
cannot be read, the names have no link.

Restoring (ADR 0020, "Restore"):

- When the API gives a `refusal`, or the backup is not `restorable`, the page shows "Esta copia no
  se puede restaurar." with the reason as sent, and no form. A backup taken before restores
  existed is in that case, and so is any backup while corral has no recovery key.
- The form (`features/backups/restore.page.ts`) only makes a plan. It asks for the target stack,
  with the backup's own stack first and marked as the same, and then shows one row per volume of
  the backup with a select of the target's volumes. No stack and no volume is chosen beforehand.
  "Asignar por nombre" fills the rows that are not set and whose name the target has, when that
  volume is large enough and no other row took it. A target volume smaller than the backup's is
  disabled and says by how much. Planning needs every row set to a different volume, so a stack
  that declares fewer volumes than the backup has gets a warning that says so. The rules are in
  `restore-map.ts`, and the server checks them again.
- The form says which revision the target's volumes come from. A stack with an open operation gets
  a warning and a link to it. A stack with an unfinished restore cannot be planned on, and the form
  links to its page. A refusal is shown in the form as the API sent it, with its `problems`, and
  what was chosen stays.
- A plan is refused when nobody can read the free space where Incus writes the archives before it
  extracts them (ADR 0020, "As built: step 3"). The form reads that from the refusal's `spool`
  field, because the sentences are the API's to word (ADR 0019). It shows a warning with a
  checkbox, "Planificar sin conocer ese espacio", and with the box ticked the next request
  carries `accept_unknown_spool`. Choosing another stack clears the box. When that was the
  refusal's only problem, the warning stands in for it. The plan page says where the archives are
  written, how much the largest needs and what is free there. When that space is not known, the
  plan's own note says it and the panel adds no line.
- The plan page draws the kinds `restore` and `restore-clear` with
  `features/plans/restore-plan.component.ts`: the backup, each volume (the stack's volume, whether
  it is replaced or created, its name in Incus, its size, the name the current one is kept under),
  the secrets by name with what happens to each, the services with whether they stop, what it
  reserves, and the notes. The actions are under two headings, "Con el stack en marcha" for the
  import and "Con los servicios detenidos" for the rest; when no service stops the second one is
  "Después de importar". A plan that continues a restore says which one.
- Applying either kind asks first. The dialog names the volumes that are replaced and says that
  the current data is kept, names the secrets that take the backup's value and lose their own, and
  names the services that stop. For `restore-clear` it names the volumes and says that the delete
  cannot be undone. It asks for the stack's name. A refused apply is shown inside the dialog, and
  on the page once the dialog is closed. A stale plan says where it is made again: from the
  backup for a new restore, from the stack's page for one that continues and for a delete.
- A restore is two operations. The operation page follows the import and goes on to the next
  operation when the import completes while the page is open. An operation that had ended when it
  was opened stays on screen with a link to the next one. One that failed or ended unknown says
  that the restore is continued from the stack's page.
- The stack's page lists its restores (`features/stacks/stack-restores.component.ts`), newest
  first: date, backup, who, operation and status. Under each are the volumes it left in Incus with
  their declared size and what they use: the previous volume, kept, and any volume that was
  imported and not put in place. "Continuar" makes the plan that continues a restore and "Borrar…"
  the plan that deletes its volumes; each opens its plan, and a refusal shows at that restore.
  Volumes that carry a restore's keys and have no record are listed under that restore's id.
- When Incus cannot be read the section says so with the reason, and a volume it could not see
  shows "Sin datos", never "ya no está en Incus". A stack with no restore and no such volume has
  no section. The list is read every 1.5 s while a restore runs.
- A stack is Restaurando… while an operation of a restore is open. A restore is En curso,
  Completada, Fallida or Desconocida.

- Each target is one row with its name, type, where it points, whether its backups are encrypted,
  and the last check with its time or its error. A connection that is not encrypted, and a target
  without encryption, each carry a warning badge and a line saying who can read what.
- The form is drawn from the API's `kinds`, so a new kind needs only its labels; a field or kind
  without a message shows its raw name. A stored secret is never sent back, and left empty on an
  edit it is kept. Name, type, prefix and encryption are fixed once the target exists. Encryption
  is on by default, and turning it off shows a warning. The server tests a new target before it
  saves it, so the button stays busy meanwhile.
- The recovery key shows a warning until an admin downloads it, then who did and when. The key
  goes straight to a file and is never shown.
- Deleting removes the target from corral, which forgets the backups stored there, and keeps the
  files on it. It names the stacks whose scheduled backups go there and will stop, and asks for the
  target's name.
- A viewer sees the list and the key's state, with no actions.

## Imágenes

Two tabs. **En el clúster** is the image cache of every project, with the instances made from each
image; an admin pulls one by hand or deletes one. **Catálogo remoto** is what
images.linuxcontainers.org offers (`GET /api/v1/cluster/images/remote`).

- **corral's host reads the catalog**, its simplestreams index and product list, over HTTPS
  (`infrastructure/simplestreams.py`). Incus has no endpoint that lists a remote. The backend
  keeps it an hour; "Volver a leer" reads it again, at most once a minute.
- **One row per product at its latest build**: distribution, release, variant, architecture, the
  size of its container and VM images (`no` when the server has none), and when it was built. A
  product whose cached copy is in a project carries `en caché`.
- **Only what a plan accepts.** An alias is offered when it matches the manifest's `image.incus`
  pattern, read from the schema. Searching is client side: every word of the search must be in the
  product's names, and a distribution rail counts each one under the other filters.
- **The member's architecture.** Incus pulls an alias for its own architecture, so a product for an
  architecture no member has is shown but not pulled. A cluster of one architecture opens filtered
  to it. When Incus cannot be read, the architectures and the `en caché` marks are unknown, and the
  rows can still be pulled.
- A row opens the pull dialog with its reference and the types it offers, or the new-instance form
  with the reference filled in.

## Mapa

`/map` draws the cluster from what the panel already reads every 15 s (the inventory, the stacks,
the members) and the live monitor. It shows; it never acts. A click selects; a double click, or
the side panel's button, opens the instance, the stack or the member.

- **Containment, not a graph layout.** A stack lives on one member (ADR 0008), so the map is nested
  boxes: a column per member (by name), inside it the stacks (the ingress first, then by name) and
  last "Sin stack", the instances no stack owns. The layout is a pure function
  (`features/map/map-layout.ts`) with no randomness: a refresh moves nothing that did not change.
  No graph library: each would bring its own styles or a canvas outside the tokens and the CSP.
  A temporary copy is drawn in the stack it copies, after its instances, and says "clon temporal".
- **Edges.** A route runs from its host in the "Entrada" lane through the ingress on the
  service's member to the service's instance; with no ingress there, it is drawn red and dashed. A
  reference (`${services.<name>.host}` or `.ipv4` in a service's `env` or `files`) is a dashed arrow
  between the two services' instances. Both come from the stack's **applied** revision (the
  `services` field of `GET /api/v1/stacks`): the map shows what runs, not what is written. A
  reference is declared, not measured traffic, and the legend says so.
- **Networks** are a list in the side panel, not a line per NIC: the managed networks Incus lists and
  any host interface a NIC takes as `parent` (`networks` in the inventory, read from
  `expanded_devices`, so a profile's NIC counts). Hovering a network lights its instances.
- **Usage on the drawing.** A member's header carries its CPU and RAM shares; each instance card
  carries two bars, CPU and RAM against its own limit, coloured by the 75 % and 90 % thresholds.
  A memory with no limit is striped and one not read is a dashed outline: neither is an empty
  bar. The card's second line is the service and its first IPv4, or its networks when the
  monitor has no address.
- **Side panel.** With nothing selected it holds the summary (members, stacks, instances,
  routes), the legend and the networks. A selection shows what it is and what it touches: an
  instance's member, stack, service, addresses, usage, incoming routes and the references both
  ways; a stack's revision and instances; a member's usage and stacks; a route's URL and
  targets. Each name in it selects that item and brings it into view.
- **Lighting.** Hovering or selecting an item lights it and what it touches and dims the rest;
  a lit route's dashes run from the host towards the service (held still under reduced motion). The
  search lights instances by name, service or stack, and hosts; Enter selects the first and
  centres it.
- **State.** Each box carries its status colour and shape family; "Sin datos" is grey and dashed,
  never "Detenida". A stack whose latest revision is not applied says "por aplicar". An instance on
  a member other than its stack's (an evacuation or a move) is drawn where it runs, with ⚠, and its
  stack's box there is dashed and says "fuera de su nodo".
- **Moving around.** The wheel zooms around the pointer, a drag pans, "Encajar" fits it all.
  Filters: project, member, and whether to show unmanaged instances.

## Where the panel departs from the canvas, and why

- The canvas's network card shows the last hour. The monitor keeps ten minutes in memory
  (ADR 0016), so the card says "10 min".
- The canvas's CPU card reads "4,3 de 24 vCPU". Incus does not report the host's own CPU, so the
  card is the instances' CPU in cores, against the members' threads.
- The canvas's console has Serie/VGA switches. The panel's Logs tab shows the console output or
  an Incus log file, read every 2 s while the instance runs and the tab is open, appending what
  is new. The shell (terminal) and a VM's graphical console (SPICE) open in pages of their own
  from icon buttons in the header (ADR 0015), so the tab has no terminal button.
- Header actions and toolbars are icon buttons; each one's name is its tooltip and its
  accessible name (`corralTooltip`).
- Archivos is a tree beside the selected path. Incus lists names, not kinds, so an entry is a
  folder once its stat says so; a directory of up to 50 entries has them read when it opens. A
  text file up to 1 MiB opens in the editor: read-only on a stack's instance, saved through the
  upload on an unmanaged one. Opening a file is a recorded download.
- A "Stacks" item and a stack badge on rows exist because corral manages stacks. The canvas
  does not show them.
