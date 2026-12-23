#!/usr/bin/env python3
"""The negative controls of restore (ADR 0020, step 3): each one breaks a guard in the source,
runs the tests that have to fail without it, and puts the source back.

    lab/restore-controls.py [word ...]      only the controls whose label holds one of the words

It prints CAUGHT or NOT CAUGHT for each, and exits 1 when a control was not caught or could not
be run. The tests share one database, so the controls run one after the other, and nothing else
that uses the test database may run meanwhile. A control that is interrupted may leave its edit
in the source: `git diff backend/` shows it.
"""

import os
import pathlib
import subprocess
import sys

BACKEND = pathlib.Path(__file__).resolve().parent.parent / "backend"
LIMIT = 300         # seconds for the tests of one control

CLIENT = "tests/infrastructure/incus/test_volume_restore.py"
API = "tests/domains/backups/test_restore_api.py"
SWAP = "tests/domains/backups/test_swap.py"
REWRITE = "tests/domains/backups/test_rewrite.py"
STACKS = "tests/domains/stacks/test_stacks_api.py"

OWNERSHIP = "infrastructure/incus/ownership.py"
INCUS = "infrastructure/incus/client.py"
ACTIONS = "domains/backups/restore_actions.py"
PLAN = "domains/backups/restore_plan.py"
RESTORE = "domains/backups/restore.py"
RUNNER = "domains/operations/runner.py"
REWRITER = "domains/backups/rewrite.py"
VIEW = "domains/backups/restore_view.py"
DESCRIPTION = "domains/backups/description.py"

# (label, file, the text to break, what it becomes, the pytest arguments)
CONTROLS = [
    # -- the client's guards ----------------------------------------------------------------
    ("the restore clause of check_owner", OWNERSHIP,
     "if owner.restore and config.get(RESTORE_KEY) != owner.restore:",
     "if False and config.get(RESTORE_KEY) != owner.restore:",
     [CLIENT, "-k", "reaches_only_what_it_imported"]),
    ("the replaced clause of check_owner", OWNERSHIP,
     "if owner.replaced and config.get(REPLACED_KEY) != owner.replaced:",
     "if False and config.get(REPLACED_KEY) != owner.replaced:",
     [CLIENT, "-k", "clear_reaches_only"]),
    ("exact in check_owner", OWNERSHIP,
     "if exact and _roles(config) != _roles(owner.keys()):",
     "if False and _roles(config) != _roles(owner.keys()):",
     [CLIENT, "-k", "act_only_on_the_volume_expected"]),
    ("the owner.restore check in import_volume", INCUS,
     "        if not owner.restore:\n", "        if False:\n",
     [CLIENT, "-k", "nothing_is_imported_as_the_stacks_own"]),
    ("the name check in import_volume", INCUS,
     "        self._refuse_taken(scope, pool, name)\n"
     "        path = f\"{self._volume_path(pool)}/custom\"",
     "        path = f\"{self._volume_path(pool)}/custom\"",
     [CLIENT, "-k", "import_refuses_a_name"]),
    ("the name check in rename_volume", INCUS,
     "        self._refuse_taken(scope, pool, new_name)\n", "",
     [CLIENT, "-k", "rename_refuses_a_name"]),
    ("a name is looked for on every member, not only the one asked", INCUS,
     "        everywhere = Scope(project=scope.project, _token=_MINT)\n        return sorted(",
     "        everywhere = scope\n        return sorted(",
     [CLIENT, "-k", "taken_on_any_member"]),
    ("If-Match in retag_volume", INCUS,
     'json=body, headers={"If-Match": current.etag})', "json=body, headers={})",
     [CLIENT, "-k", "one_with_the_read"]),
    ("retag stays in the stack", INCUS,
     "        if to.stack != owner.stack:\n", "        if False:\n",
     [CLIENT, "-k", "stays_inside_the_stack"]),
    ("retag refuses a volume read without an ETag", INCUS,
     "        if not current.etag:\n            raise IncusError(0, \"the volume came without",
     "        if False:\n            raise IncusError(0, \"the volume came without",
     [CLIENT, "-k", "without_an_etag"]),
    ("retag reads the volume back", INCUS,
     "        self._owned(\"volume\", name, path, scope, to, exact=True)\n", "",
     [CLIENT, "-k", "did_not_apply"]),
    ("a running import: only an import", INCUS,
     "if found.get(\"description\") == _IMPORT and found.get(\"location\") == scope.target",
     "if found.get(\"location\") == scope.target",
     [CLIENT, "-k", "running_import_is_found"]),
    ("a running import: only on the member asked", INCUS,
     "if found.get(\"description\") == _IMPORT and found.get(\"location\") == scope.target",
     "if found.get(\"description\") == _IMPORT",
     [CLIENT, "-k", "running_import_is_found"]),
    ("a running import: only of the volume asked", INCUS,
     "and found.get(\"id\") and resource in (v.partition(\"?\")[0] for v in volumes):",
     "and found.get(\"id\"):",
     [CLIENT, "-k", "running_import_is_found"]),
    ("a running import: not one that has ended", INCUS,
     "        for found in listed.get(\"running\") or []:",
     "        for found in [one for state in listed.values() for one in state]:",
     [CLIENT, "-k", "running_import_is_found"]),

    # -- the archive on its way in ----------------------------------------------------------
    ("the comparison in rewrite.stream", "domains/backups/rewrite.py",
     "    if source.read() != expected:", "    if False:",
     [REWRITE, "-k", "what_differs_from_what_was_stored"]),
    ("the end check in rewrite.stream", "domains/backups/rewrite.py",
     "    if held != _END:", "    if False:",
     [REWRITE, CLIENT, "-k", "stops_early or archive_that_stops"]),
    ("the first block is the index's own header: its name", REWRITER,
     "name == INDEX.encode() and not any(after)", "not any(after)",
     [REWRITE, "-k", "another_file_first or only_python_reads"]),
    ("the first block is the index's own header: nothing after its name", REWRITER,
     "name == INDEX.encode() and not any(after)", "name == INDEX.encode()",
     [REWRITE, "-k", "any_form_incus"]),
    ("the first block is the index's own header: a regular file", REWRITER,
     " and header[156:157] == tarfile.REGTYPE\n", "\n",
     [REWRITE, "-k", "index_that_is_a_link or any_form_incus or only_python_reads"]),
    ("the first block is the index's own header: the ustar magic", REWRITER,
     "             and header[257:265] == tarfile.POSIX_MAGIC and", "             and",
     [REWRITE, "-k", "any_form_incus"]),
    ("the first block is the index's own header: no prefix", REWRITER,
     "and not any(header[345:])\n", "\n",
     [REWRITE, "-k", "any_form_incus"]),
    ("the first block is the index's own header: its size in octal", REWRITER,
     "             and _OCTAL.fullmatch(header[124:136]) is not None and",
     "             and",
     [REWRITE, "-k", "any_form_incus"]),
    ("the first block is the index's own header: its checksum", REWRITER,
     " and _summed(header))", ")",
     [REWRITE, "-k", "another_checksum"]),
    ("a key of the index that is not a name", REWRITER,
     "    if len(names) != len(mapping.value):", "    if False:",
     [REWRITE, "-k", "not_a_name"]),
    ("a key of the index written twice", REWRITER,
     "    if len(set(names)) != len(names):", "    if False:",
     [REWRITE, "-k", "written_twice"]),
    ("the archive's end waits for the engine", ACTIONS,
     "                    if held is not None:\n                        yield held\n"
     "                    held = piece\n",
     "                    yield piece\n",
     [API, "-k", "archives_end_is_sent"]),
    ("an archive the engine gave wrong is never ended", ACTIONS,
     "        if broken is not None:\n            raise broken\n", "",
     [API, "-k", "not_the_one_stored"]),
    ("the engine's verdict comes before the archive's", ACTIONS,
     "                broken = error      # nothing more came, and the tool may say why as it "
     "ends\n",
     "                raise\n",
     [API, "-k", "stops_answering_during_a_volume"]),
    ("the engine's verdict comes before the description is parsed",
     "domains/backups/description.py",
     "        data = stream.read()\n    # Parsed only once the engine has ended well: what a "
     "failed read gave is not a description.\n    described = parse(data, recovery_key)",
     "        described = parse(stream.read(), recovery_key)",
     [API, "-k", "kept_when_the_backup_cannot_be_read"]),

    # -- what may be restored, and into what ------------------------------------------------
    ("only complete backups (status)", "domains/backups/service.py",
     "    if backup.status not in RESTORABLE or not backup.description:", "    if False:",
     [API, "-k", "only_a_complete_backup"]),
    ("only backups with their id map", "domains/backups/service.py",
     '    if not all("idmap" in v for v in backup.volumes):', "    if False:",
     [API, "-k", "only_a_complete_backup"]),
    ("the id map is recorded with the copy", "domains/backups/actions.py",
     ".config.get(IDMAP))", '.config.get("no.such.key"))',
     [API, "-k", "id_map_travels"]),
    ("the copy keeps the source's id map", INCUS,
     'for key in ("size", _IDMAP)', 'for key in ("size",)',
     [API, "-k", "id_map_travels"]),
    ("map: every backup volume is mapped", RESTORE,
     'f"restored" for v in held if v["name"] not in wanted]',
     'f"restored" for v in held if False]',
     [API, "-k", "each_fault_of_a_volume_map"]),
    ("map: no key the backup does not have", RESTORE,
     "                 if name not in names]", "                 if False]",
     [API, "-k", "each_fault_of_a_volume_map"]),
    ("map: every value is a volume of the stack", RESTORE,
     "        if not isinstance(to, str) or to not in declared:", "        if False:",
     [API, "-k", "each_fault_of_a_volume_map"]),
    ("map: the target is not smaller", RESTORE,
     '        if _bytes(declared[to].get("size")) < _bytes(volume.get("size")):',
     "        if False:",
     [API, "-k", "each_fault_of_a_volume_map"]),
    ("map: no two keys share a value", RESTORE,
     "for to, sources in sorted(taken.items()) if len(sources) > 1]",
     "for to, sources in sorted(taken.items()) if False]",
     [API, "-k", "each_fault_of_a_volume_map"]),
    ("no restore into a stack corral runs for itself", RESTORE,
     "    if stack.role:\n", "    if False:\n",
     [API, "-k", "corral_runs_for_itself"]),
    ("no stack corral runs for itself among a restore's targets", VIEW,
     'Stack.status != "deleted", Stack.latest_revision > 0, Stack.role.is_(None))',
     'Stack.status != "deleted", Stack.latest_revision > 0)',
     [API, "-k", "corral_runs_for_itself"]),
    ("a description names the backup's stack", DESCRIPTION,
     'described.backup == backup.id and described.stack.get("id") == backup.stack_id',
     "described.backup == backup.id",
     [API, "-k", "description_of_another_stack"]),
    ("secrets and instances", PLAN,
     "    if to_set and seen.own:", "    if False:",
     [API, "-k", "not_changed_under_instances"]),
    ("another restore's volume refuses a new restore", PLAN,
     "                        - {None, asked.restore}):",
     "                        - {None, asked.restore}) if False else []:",
     [API, "-k", "half_made_volume or would_be_refused_now"]),
    ("held names and foreign mounts refuse the plan", PLAN,
     "                if found not in seen.mine:", "                if False:",
     [API, "-k", "names_are_held"]),
    ("two volumes with one role refuse the plan", PLAN,
     "        if len(holders) > 1:\n", "        if False:\n",
     [API, "-k", "two_volumes_are_the_stacks_same"]),
    ("a volume that is not where its stack is refuses the plan", PLAN,
     "                elif _where(found) != place:", "                elif False:",
     [API, "-k", "not_where_the_stack_is"]),
    ("a restore starts from the stack's own volume or from none", PLAN,
     "        elif (n, k) != (swap.CURRENT if mode == swap.REPLACE else None, None) \\\n"
     "                or i not in (None, swap.INCOMING):",
     "        elif False:",
     [API, "-k", "starts_only_from"]),

    # -- the room where Incus spools the archive --------------------------------------------
    ("spool: room nobody can read refuses the plan", PLAN,
     "    if not accept:\n", "    if False:\n",
     [API, "-k", "room_that_nobody_can_read"]),
    ("spool: a refusal says what was read of the room", RESTORE,
     'problems=error.problems, **({"spool": spool} if spool else {})) from None',
     "problems=error.problems) from None",
     [API, "-k", "room_that_nobody_can_read"]),
    ("spool: only true accepts", RESTORE,
     "    accept = body.get(ACCEPT_SPOOL) is True\n",
     "    accept = bool(body.get(ACCEPT_SPOOL))\n",
     [API, "-k", "room_that_nobody_can_read"]),
    ("spool: a volume without room refuses the plan", PLAN,
     "        if needed <= free:\n", "        if True:\n",
     [API, "-k", "without_room"]),
    ("spool: no use measured is not all of the quota free", PLAN,
     "    return total - used if total and used is not None else None",
     "    return total - (used or 0) if total else None",
     [API, "-k", "room_cannot_be_read"]),
    ("spool: no quota is not a volume without room", PLAN,
     "    return total - used if total and used is not None else None",
     "    return total - used if used is not None else None",
     [API, "-k", "room_cannot_be_read"]),
    ("spool: what is free stays out of the hash", PLAN,
     "    hashed[\"spool\"] = {key: value for key, value in spooled.items() if key != \"free\"}",
     "    hashed[\"spool\"] = spooled",
     [API, "-k", "largest_archive_is_booked"]),
    ("spool: the apply goes on only as its plan did (accepted)", RESTORE,
     "    accept = bool((document.get(\"spool\") or {}).get(\"accepted\"))\n",
     "    accept = False\n",
     [API, "-k", "room_that_nobody_can_read"]),
    ("spool: the apply goes on only as its plan did (not accepted)", RESTORE,
     "    accept = bool((document.get(\"spool\") or {}).get(\"accepted\"))\n",
     "    accept = True\n",
     [API, "-k", "room_that_is_no_longer_known"]),
    ("spool: a plan that continues holds what its restore was allowed", RESTORE,
     "accept_spool=request.accept_spool or accepted), revision",
     "accept_spool=request.accept_spool), revision",
     [API, "-k", "continues_holds_what"]),

    # -- plan, then apply -------------------------------------------------------------------
    ("observed in the restore's hash", PLAN,
     "planner.plan_hash(hashed, seen.observed(), revision.digest,",
     "planner.plan_hash(hashed, [], revision.digest,",
     [API, "-k",
      "stale_once_what_it_read_changed and (resize or repoint or kept_by_another)"]),
    ("the secrets' states in the plan (a changed secret)", PLAN,
     "        elif current.get(name) == held[name]:", "        elif True:",
     [API, "-k", "stale_once_what_it_read_changed and secret"]),
    ("refuse_if_open in restore.apply_plan", RESTORE,
     "    runner.refuse_if_open(stack)\n    clears = plan.kind",
     "    clears = plan.kind",
     [API, "-k", "open_restore_holds_the_stack"]),
    ("a plan of a deleted stack is not applied", RESTORE,
     '    if stack.status == "deleted":\n        raise _refuse("Stack deleted", '
     'f"{stack.name} was deleted.")\n',
     "",
     [API, "-k", "once_its_stack_was_deleted"]),
    ("the hash comparison in restore.apply_plan", RESTORE,
     "    if again.hash != plan.hash:", "    if False:",
     [API, "-k", "stale_once_what_it_read_changed and stop"]),
    ("a backup that could not be read is not a stale plan", RESTORE,
     "        if isinstance(error, ProblemDetailError) and error.status >= 500:\n"
     "            raise                   # the backup could not be read: nothing is concluded\n",
     "",
     [API, "-k", "kept_when_the_backup_cannot_be_read"]),
    ("apply waits for an unfinished restore (plan_apply)", "domains/stacks/planner.py",
     "                           if o[\"kind\"] == names.VOLUME and o[\"restore\"]}):",
     "                           if o[\"kind\"] == names.VOLUME and o[\"restore\"] and False}):",
     [STACKS, "-k", "waits_for_a_restore"]),
    ("kept volumes stay out of plans (observe.observe)", "domains/stacks/observe.py",
     'if described["stack"] == stack_id and described["replaced"]:',
     'if described["stack"] == stack_id and False:',
     [STACKS, "-k", "kept_is_no_plans_business"]),

    # -- the swap ---------------------------------------------------------------------------
    ("nothing moved aside unless its replacement is there (swap.left)",
     "domains/backups/swap.py",
     "        if (n, i) != (CURRENT, INCOMING):\n            raise refused\n", "",
     [API, SWAP, "-k", "moved_aside_unless"]),
    ("nothing placed unless the old one is kept (swap.left)", "domains/backups/swap.py",
     "    if (mode == REPLACE and k not in (CURRENT, KEPT)) or (mode == CREATE and k is not "
     "None):",
     "    if False:",
     [SWAP, "-k", "put_in_place_unless or any_other_state"]),
    ("the volume is made the stack's after the devices and the secrets", PLAN,
     "    actions += [*pointing, *setting, *marking]\n",
     "    actions += [*marking, *pointing, *setting]\n",
     [API, "-k", "fails_at_a_device or fails_at_the_secrets"]),
    ("mark-placed refuses while the swap is not otherwise done", ACTIONS,
     "    if moves not in ([], [swap.MARK_PLACED]):\n", "    if False:\n",
     [API, "-k", "while_the_one_it_replaces_still_is"]),
    ("a volume recorded as in place is not read again (the step)", ACTIONS,
     "    if volume.get(\"placed\"):\n        # Its swap is over",
     "    if False:\n        # Its swap is over",
     [API, "-k", "failed_in_place"]),
    ("a volume recorded as in place is not read again (the plan)", PLAN,
     "        if entry.get(\"placed\"):\n", "        if False:\n",
     [API, "-k", "failed_in_place"]),
    ("a device is never changed on a running instance", ACTIONS,
     '    if found.data.get("status") != "Stopped":', "    if False:",
     [API, "-k", "never_changed_on_a_running"]),
    ("a device is pointed only at a volume that exists", ACTIONS,
     '        if ctx.incus.find_volume(scope, devices[device].get("pool"), source) is None:',
     "        if False:",
     [API, "-k", "pointed_only_at_a_volume_that_exists"]),
    ("a device change is read back", ACTIONS,
     "    if read()[1]:\n", "    if False:\n",
     [API, "-k", "was_not_made_is_not_taken_for_done"]),
    ("a device the instance lost is not made", ACTIONS,
     "    if gone:\n", "    if False:\n",
     [API, "-k", "no_longer_has"]),
    ("a secret the backup lacks is not set", ACTIONS,
     "    if missing:\n", "    if False:\n",
     [API, "-k", "does_not_hold_is_not_set"]),
    ("a new restore owes the start of what an earlier one stopped", RESTORE,
     "notes=_backup_notes(source, stack, revision), resume=_owed(stack.id),",
     "notes=_backup_notes(source, stack, revision),",
     [API, "-k", "starts_what_an_earlier_one_stopped"]),
    ("a plan that continues owes what earlier restores stopped", RESTORE,
     "resume=_stopped(restore_id) | _owed(stack.id),", "resume=_stopped(restore_id),",
     [API, "-k", "owed_until"]),
    ("what an operation started since is owed nothing", RESTORE,
     '        if action == "start-instance" and status == "succeeded":\n'
     "            owed.discard(target)\n        elif ",
     "        if ",
     [API, "-k", "owed_until"]),

    # -- operations, queues and what a cut leaves -------------------------------------------
    ("LONG in the restore-import job", RUNNER,
     '"restore-import": Job(_RESTORE, LONG),', '"restore-import": Job(_RESTORE, OPERATIONS),',
     [API, "-k", "import_is_long_work"]),
    ("a swap nobody queued is handed over", RUNNER,
     "    for operation_id in [*abandoned, *_handed_over(kinds)]:",
     "    for operation_id in abandoned:",
     [API, "-k", "handed_over"]),
    ("handed over only once the operation before it completed", RUNNER,
     "if before is not None and before.status == \"completed\" and before.kind in kinds:",
     "if before is not None and before.kind in kinds:",
     [API, "-k", "handed_over"]),
    ("handed over only by the queue of the operation before it", RUNNER,
     "if before is not None and before.status == \"completed\" and before.kind in kinds:",
     "if before is not None and before.status == \"completed\":",
     [API, "-k", "handed_over"]),
    ("an unknown import deletes nothing (waits on the recorded operation)", ACTIONS,
     "        if result.outcome is Outcome.TIMED_OUT:\n"
     "            return outcome_result(result, what)\n",
     "",
     [API, "-k", "still_runs_is_never_deleted"]),
    ("an import nobody recorded is looked for before its volume is deleted", ACTIONS,
     "        running = ctx.incus.find_volume_import(scope, pool, name)\n",
     "        running = None\n",
     [API, "-k", "nobody_recorded"]),
    ("an import that ended well counts once its volume is read", ACTIONS,
     "        if result.outcome is Outcome.SUCCESS and there():",
     "        if result.outcome is Outcome.SUCCESS:",
     [API, "-k", "ended_well_and_left_no_volume"]),
    ("a found import that failed is read again before a delete", ACTIONS,
     "            left = there()                  # a failed import takes its volume along\n",
     "",
     [API, "-k", "nobody_recorded_that_fails"]),
    ("an import deletes at its name only what its restore imported", ACTIONS,
     "        ctx.incus.delete_volume(scope, owner, pool, name)   # nobody vouches for it",
     "        ctx.incus.delete_volume(scope, Owner(restore.stack_id, 0), pool, name)",
     [API, "-k", "deletes_at_its_name_only"]),
    ("nothing of the backup is read once its description could not be", RESTORE,
     '                extras["repository"] = _unread(error)\n', "                pass\n",
     [API, "-k", "secrets_cannot_be_hidden"]),
    ("an imported volume is not imported twice", ACTIONS,
     '    if volume.get("imported"):\n        return succeeded(f"{name} is already imported")\n',
     "",
     [API, "-k", "died_after_noting"]),
    ("a failed import puts the stack's status back", RESTORE,
     "    stack.status = restore.status_at_apply\n", "    stack.status = operation.status\n",
     [API, "-k", "incus_fails_leaves_nothing"]),
    ("a failed import puts back the status of that plan's apply, not the restore's first", RESTORE,
     "    stack.status = restore.status_at_apply\n", "    stack.status = restore.status_before\n",
     [API, "-k", "failed_import_leaves_the_stack"]),
    ("a restore's operation blocks deleting its target", "domains/backups/targets.py",
     "    if busy is None:\n", "    if False:\n",
     [API, "-k", "open_restore_holds_the_stack"]),

    # -- continuing and clearing ------------------------------------------------------------
    ("continue only an unfinished restore", RESTORE,
     "    if restore.status not in UNFINISHED or open_operation(restore_id) is not None:",
     "    if False:",
     [API, "-k", "continued_only_by_its_stack"]),
    ("continue only the stack's own restore", RESTORE,
     "    if restore.stack_id != stack.id:", "    if False:",
     [API, "-k", "continued_only_by_its_stack"]),
    ("continue only while the stack's volumes are the map's", RESTORE,
     '    if problems:\n        raise _refuse("Invalid volume map", "The stack\'s volumes changed',
     '    if False:\n        raise _refuse("Invalid volume map", "The stack\'s volumes changed',
     [API, "-k", "once_the_stacks_volumes_changed"]),
    ("continue reads no backup whose record is gone", RESTORE,
     '        if backup is None:\n            raise _refuse("Not a complete backup", f"The record',
     '        if False:\n            raise _refuse("Not a complete backup", f"The record',
     [API, "-k", "record_is_gone_is_refused"]),
    ("continue reads the backup only for a secret still to set", RESTORE,
     'if s["state"] == SET and s["name"] not in done]', 'if s["state"] == SET]',
     [API, "-k", "secrets_are_set_is_finished_without"]),
    ("a secret set by hand since is still to set", RESTORE,
     "            if row.set_by == restore_actions.set_by(restore_id)}", "            if True}",
     [API, "-k", "changed_since_the_restore_set_it"]),
    ("continue only the stack's latest restore", RESTORE,
     "    if newest.id != restore.id:\n", "    if False:\n",
     [API, "-k", "only_a_stacks_latest"]),
    ("only the latest restore is listed as continuable", RESTORE,
     "    return (restore.status in UNFINISHED and newest.id == restore.id\n",
     "    return (restore.status in UNFINISHED\n",
     [API, "-k", "only_a_stacks_latest"]),
    ("no discard after the swap began", PLAN,
     "                for name in seen.swapping(stack_name, restore)]",
     "                for name in []]",
     [API, "-k", "swap_cut_after_any"]),
    ("no discard of a volume that has the stack's name and not yet its keys", PLAN,
     "            if moved_aside or in_place_unmarked:", "            if moved_aside:",
     [API, "-k", "swap_cut_after_any or fails_at_the_secrets"]),
    ("a volume imported and never renamed is no swap that began", PLAN,
     "                kind == LEFT and v[\"name\"] == name\n", "                kind == LEFT\n",
     [API, "-k", "failed_import_left_in_a_new_stack or discarded_before_its_swap"]),
    ("no discard while the latest restore has not recorded a volume as in place", PLAN,
     "    if any(kind == KEPT for _, kind in found):\n", "    if False:\n",
     [API, "-k", "swap_cut_after_any"]),
    ("what an older restore kept waits for nothing", RESTORE,
     "    if newest is None or newest.id != restore_id:\n", "    if newest is None:\n",
     [API, "-k", "earlier_restore_kept"]),
    ("no discard under a running import (the plan)", PLAN,
     '        if volume["name"] in seen.importing:\n', "        if False:\n",
     [API, "-k", "still_imports_is_not_offered"]),
    ("no delete under a running import (the step)", ACTIONS,
     '    if existed and params["kind"] == LEFT and ctx.incus.find_volume_import(',
     '    if False and ctx.incus.find_volume_import(',
     [API, "-k", "nothing_under_an_import_that_runs"]),
    ("a clear step hands the guard its restore's key", ACTIONS,
     '    owner = Owner(stack, 0, replaced=restore_id) if params["kind"] == KEPT \\\n'
     "        else Owner(stack, 0, restore=restore_id)\n",
     "    owner = Owner(stack, 0)\n",
     [API, "-k", "still_carries_its_restores_key"]),
    ("no discard of a volume an instance mounts", PLAN,
     "for instance, device in seen.mounting(project, pool, {volume[\"name\"]})]",
     "for instance, device in []]",
     [API, "-k", "deletes_no_volume_an_instance_mounts"]),
]


def control(path: str, old: str, new: str, arguments: list[str]) -> tuple[bool, str]:
    """(caught, what pytest said) with `old` replaced by `new` in the file."""
    source = BACKEND / path
    original = source.read_text()
    if original.count(old) != 1:
        return False, f"the text to break occurs {original.count(old)} times in {path}"
    source.write_text(original.replace(old, new))
    try:
        # A file of the same length and second would otherwise run from its stale bytecode.
        done = subprocess.run(      # noqa: S603 - the arguments are the list above
            [".venv/bin/python", "-m", "pytest", "-q", "--no-header", "-p", "no:warnings",
             "-p", "no:cacheprovider", "-x", *arguments],
            cwd=BACKEND, capture_output=True, text=True, timeout=LIMIT,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    except subprocess.TimeoutExpired:
        return False, f"no end after {LIMIT} s"
    finally:
        source.write_text(original)
    said = [line for line in done.stdout.splitlines()
            if line.startswith(("FAILED", "ERROR")) or " passed" in line or " failed" in line]
    return done.returncode == 1, " | ".join(said)[:200]


def main(words: list[str]) -> int:
    missed = 0
    for label, path, old, new, arguments in CONTROLS:
        if words and not any(word in label for word in words):
            continue
        caught, said = control(path, old, new, arguments)
        missed += not caught
        print(f"{'CAUGHT' if caught else 'NOT CAUGHT'} [{label}] {said}", flush=True)
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
