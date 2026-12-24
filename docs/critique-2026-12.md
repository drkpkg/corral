# Product and interface critique, December 2026

Commit `c04f33c`, reviewed on 2026-12-23. The lab was two local VMs (Ubuntu 26.04, Incus 7.8) with
the `.deb` installed, 48 instances and stacks in several states. "Lab" means reproduced there,
"browser" means reproduced in the panel, and "code" means read in the source only.

Interface score: 21/40 on Nielsen's heuristics. Technical score: 13/20.

The core idea holds up. Plans and operations are clear, and `unknown` has its own state everywhere.
The panel is fast at 48 instances. The weak area is failure: corral can call a stack ready when it
is not, and the panel hides or delays bad news.

## Fix first

Fixed on 2026-12-23, after this review, and measured on the same lab (ADR 0014, ADR 0010):
readiness checks run on the stack's own member, a check that has not passed is planned again, and
setup installs the newest tested Incus on offer. A join still needs the cluster's exact version;
when the repository has dropped it, the script now explains how to upgrade the cluster first.

### P0-1. A readiness check can pass against the wrong instance

Lab. `http` and `tcp` probes run on corral's host, and each member has its own bridge with the same
subnet. A stack on `node02` therefore has an address that corral's host cannot reach. Two stacks
placed there ended `unknown` with "No route to host" while their web servers answered on `node02`.

It can also give a wrong answer. With an unrelated instance on `node01` holding the same address,
`lab-shop` was marked ready after that instance answered 200.

- Where: `backend/domains/stacks/actions.py:200` (`_probe_once`). ADR 0014 says that in
  `co-located` mode corral's host is on the bridge, which is true for one member only.
- Fix: run the probe from the member that holds the instance. The ingress on that member is a
  candidate, through the Incus exec API. Until then, refuse the plan when the target is another
  member and the probe is `http` or `tcp`.

### P0-2. A stack that never passed its check becomes `active`

Lab. The stack `broken` answers 404 to its readiness check. Its first apply ended `unknown`. The
next plan held only the two route steps, and applying it marked the stack `active`.

- Where: `backend/domains/stacks/planner.py:373`. The probe is added only when the instance needs
  starting.
- Fix: plan the probe again until its last recorded result is a pass. The operation page promises
  "only what is missing", and the check is still missing.

### P0-3. A new host cannot install corral, and an older cluster cannot grow

Lab for the install, code for the join. `corral-setup` pins Incus
`1:7.5.1-ubuntu26.04-202610120541`. Zabbly's repository now offers 7.7 and 7.8 only, so setup stops
at its second step. The join script asks for the cluster's exact version, so a cluster on 7.5.1 can
no longer add a member.

- Where: `setup/corral_setup/context.py:19`, `backend/domains/cluster/join.sh:142`.
- Fix: accept a tested range of versions and install the newest available one inside it. For joins,
  keep a copy of the packages the cluster runs, or offer to upgrade the cluster first.
- With Incus 7.8 installed by hand, setup, join, ingress and stacks all worked in this lab. The
  recorded fixtures and `make test-lab` were not run against 7.8.

### P1. Interface problems

Items 1 to 6 were fixed on 2026-12-23, after this review. What the panel now does is in
`docs/design.md` ("Dashboard", "Connection", "Forms", "Confirmation"). The fixes have unit tests
and were not looked at again in a browser. Item 7 is open.

| # | Problem | Evidence | Where | Fix |
| --- | --- | --- | --- | --- |
| 1 | The dashboard shows only healthy signals while two stacks are `unknown`. | browser | `dashboard.page.ts:130` checks nodes only | A "Needs attention" list of nodes, stacks and warnings, ordered by severity |
| 2 | With the API down, the instance list still says "updated now" and shows old figures as live. | browser | `cluster.store.ts:126`, `list.page.ts:120`; the `stale` card state exists and no page sets it | One connection banner, a ticking clock for ages, and `stale` from the sample's age |
| 3 | A refused config save erases what was typed. Any other action on the page does the same. | browser; other actions from code | `instance.page.ts:900` and `run()` | Reset a form only after its own success |
| 4 | An error from a dialog appears behind it. | browser | `instance.page.ts:163` | Show the error inside the open dialog |
| 5 | Closing the delete dialog while it works hides the result and blocks later deletes. | browser | `list.page.ts:163`, `dialog.component.ts:39` | A `busy` state that keeps the dialog open |
| 6 | A snapshot is deleted with one click, and a stack's delete plan with one more. An unmanaged instance needs its name typed. | browser | `instance.page.ts:466`, `plan.page.ts:77` | Confirm snapshot and backup deletes; list the data lost and ask for the stack's name |
| 7 | Keyboard use breaks: menus ignore Escape and do not move focus, route changes lose focus, and there is no skip link. | browser | `instance.page.ts:117`, `layout.component.ts:49` | One shared menu, and focus on the page heading after navigation |

### P2. Interface problems

- Text is smaller than designed. `styles.css:111` sets the root to 14 px, and the tokens are in
  `rem`. `text-meta`, documented as 12 px, renders at 10.5 px. It caused most of the detector's
  findings. Put the 14 px on `body` and leave the root at 16 px, then recheck spacing.
- Phone layout. Navigation takes about 320 of 844 px on every page. Each instance needs about
  nine labelled lines, and several instance tabs are off-screen with no cue.
- Contrast. Placeholders are 2.9:1 and input borders 1.3:1. The focus ring on the active menu
  item is 1.9:1.
- The stack page leads nowhere. It lists no instances or logs, and old revisions are plain text.
- Placement needs outside knowledge. The node selector shows names without free memory. CPU and
  memory limits are edited as raw keys.
- Instance polling continues after leaving the page when a read was in flight
  (`instance.page.ts:917`). Each such exit adds another loop. Fixed on 2026-12-23 with the P1
  items: a read that ends after the page is gone starts no new one.
- A frozen instance shows "0 / limit" memory (`instance-table.component.ts:279`), against the
  rule that unknown is not zero. Code only.
- A backend restart looks like a sign-out (`auth.service.ts:42`), and an expired session drops
  unsaved work. Code only.
- The name pattern is ignored by Chromium (`new.page.ts:51`), because an unescaped hyphen is
  invalid in the `v` flag. The server still rejects bad names.
- The map is unreadable at 48 instances, which form one long column.

`instance.page.ts` has 1,264 lines and shares one state between nine tabs. P1 items 3 and 4 and the
polling leak come from that. Split it by tab while fixing them. No test covers `ClusterStore`,
`AuthService`, the dialog component or the main pages.

## Scores

| Heuristic | Score | Main reason |
| --- | --- | --- |
| Visibility of status | 2 | Good operations and metrics; unhealthy stacks missing from the dashboard |
| Match with the real world | 3 | Right vocabulary, with some backend text leaking through |
| Control and freedom | 2 | A refused save discards edits; revisions cannot be restored |
| Consistency | 2 | Node and member are mixed; confirmation does not follow the damage |
| Error prevention | 2 | Plans help; snapshot delete is immediate |
| Recognition over recall | 2 | Raw keys, icon-only actions, no instances on the stack page |
| Efficiency | 1 | Delete is the only bulk action, at 10 rows a page |
| Minimalist design | 3 | Clean; minor warnings take the top of the dashboard |
| Error recovery | 2 | Exact manifest errors; network errors give no next step |
| Help | 2 | Good tips; no link to the docs |

| Technical area | Score |
| --- | --- |
| Accessibility | 2/4 |
| Performance | 3/4 |
| Theming | 3/4 |
| Responsive layout | 2/4 |
| Implementation | 3/4 |

Worth keeping: the plan and operation pages, the `unknown` state, and the map with unmanaged
instances hidden. The initial bundle is about 117 kB compressed (estimated), the production CSP is
strict in code, and the panel's own code never injects HTML.

## What the Incus community complains about

Reddit blocked the search, so it is missing here. Most complaints come from one or two people.
Sign-in friction and missing metrics have the widest support. "IUC" is `incus-ui-canonical`.

| Complaint | Source | corral |
| --- | --- | --- |
| Client certificates as the way in; people ask for a password | [forum, 2024](https://discuss.linuxcontainers.org/t/web-ui-for-incus/18198), [2025](https://discuss.linuxcontainers.org/t/24106), [2026](https://discuss.linuxcontainers.org/t/27275) | Solved: Kerberos with a password form |
| Few host and instance metrics | [lxd-ui 928](https://github.com/canonical/lxd-ui/issues/928), [HN](https://news.ycombinator.com/item?id=45986296) | Mostly solved: live, with ten minutes kept |
| No declarative definitions or Compose-like stacks | [HN](https://news.ycombinator.com/item?id=44801816), [incus-ui 32](https://github.com/lxc/incus-ui/issues/32) | Partial: create and delete only until phase 3 |
| Nothing like Proxmox Backup Server | [HN](https://news.ycombinator.com/item?id=45928607), [HN](https://news.ycombinator.com/item?id=45980695) | Missing: phase 6. Manual backups have no restore |
| Reverse proxies break sign-in or writes | [IUC 154](https://github.com/zabbly/incus-ui-canonical/issues/154) | Not tested. There is no certificate to lose, but the Origin check needs the right host |
| Poor on phones | [lxd-ui 2037](https://github.com/canonical/lxd-ui/issues/2037), [IUC 152](https://github.com/zabbly/incus-ui-canonical/issues/152) | Partial: it fits, and it is slow to use |
| Terminal assumes bash | [IUC 21](https://github.com/zabbly/incus-ui-canonical/issues/21) | Solved in code: falls back to `sh` |
| Cannot filter by member | [forum](https://discuss.linuxcontainers.org/t/25843) | Solved |
| No grouping by application | [IUC 151](https://github.com/zabbly/incus-ui-canonical/issues/151) | Partial: stacks group, but the list has no grouping |
| Existing host bridges not offered | [IUC 67](https://github.com/zabbly/incus-ui-canonical/issues/67) | Missing: one managed bridge for everything |
| Importing a qcow2 appliance needs the CLI | [forum](https://discuss.linuxcontainers.org/t/26795) | Missing |
| Cannot manage OCI registries | [IUC 214](https://github.com/zabbly/incus-ui-canonical/issues/214) | Missing: the image is typed in full |
| Restricted users see pages they cannot use | [lxd-ui 2243](https://github.com/canonical/lxd-ui/issues/2243) | Partial: actions follow the role. Not tested with other roles |
| No CLI equivalent shown | [forum](https://discuss.linuxcontainers.org/t/26510) | Missing |
| No view across clusters | [forum](https://discuss.linuxcontainers.org/t/27753) | Out of scope: corral manages one cluster |

I found no user complaint about missing firewall editing. A
[first-party Incus UI](https://discuss.linuxcontainers.org/t/27494) was announced on 2026-11-05. It
will cover plain instance management, so stacks, plans and ingress are where corral differs.

## Features and improvements, in order

Size is relative: S is contained in one area, M crosses the API and the panel, L needs a new design
or a phase of its own.

| Order | Work | Why | Size | Place in PLAN.md and ADRs |
| --- | --- | --- | --- | --- |
| 1 | The three P0 fixes | Ready must mean ready, and installs must work | M | ADR 0014, 0010, 0001 |
| 2 | Honest failure states: P1 items 1 to 6 | The panel must not reassure wrongly or lose work | M | New item in phase 5 |
| 3 | Minimal backups: scheduled volume export, and restore from the panel | The clearest gap against Proxmox, and `gb` has none | L | 6.1 and 6.2, ahead of phase 3 as PLAN.md already advises |
| 4 | Stack updates and "apply revision N" | Without them a stack is deleted and recreated to change it | L | Phase 3, ADR 0006 |
| 5 | Stack page with instances, logs and revision diff | Makes the stack the place to diagnose | M | 3.4 |
| 6 | Bulk start, stop, restart and snapshot; larger pages; filters in the URL | Little work for something operators do every day | S | ADR 0015 |
| 7 | Adoption of unmanaged instances | 41 of the lab's 48 instances were unmanaged, as were the five containers already on `gb` | L | 2.6, ADR 0012 |
| 8 | Capacity in the node selector, and a form for CPU and memory | Placement without leaving the page | S | ADR 0017 |
| 9 | Keyboard, contrast, text size and phone navigation | Accessibility, and use away from the desk | M | docs/design.md |
| 10 | Metrics history, and alerts by webhook or mail | Ten minutes cannot explain last night | M | 5.2 and 5.5; alerts are new |
| 11 | Roles and machine tokens in Settings | The API exists; today it takes `flask` or raw HTTP | S | ADR 0011 |
| 12 | Networks page, read-only first, with a choice of network per instance | Needed for a LAN bridge | M | New; ADR 0014 |
| 13 | Import a qcow2, an ISO or an instance backup | Brings appliances and Proxmox migrants | M | Next to "Custom images" |
| 14 | "Show as CLI or API call" on each action | Asked for once, and it teaches the system | S | New |

I would leave out profiles, multi-cluster views, OVN and storage buckets. They are rejected or
unplanned today, and I found little demand for them in these sources.

## Documentation that disagrees with the code

- CLAUDE.md and ADR 0003 describe Socket.IO. The backend uses plain websockets through `flask-sock`.
- ADR 0003 calls writes idempotent through a decorator that does not exist.
- `docs/manifest.md:39` describes secret rotation, and no such operation exists.
- `docs/manifest.md:80` says outbound port 25 is denied by default. No ACL is created, and a manifest with `egress` is refused.
- ADR 0015 says a restored stack shows as drifted. Nothing detects drift yet.
- CLAUDE.md cites PLAN 1.4.5 for adding a member. It is item 1.5.

## Not verified

Terminal and SPICE sessions, the CSP on a served build, screen readers, real touch devices, viewer
and operator roles, an offline member, GPUs, evacuation and session expiry. The panel ran from the
development server with a machine token.
