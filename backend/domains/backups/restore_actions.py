"""
The steps of a restore (ADR 0020, "Restore" and "As built: step 3"). They converge like a
stack's (domains/stacks/actions.py): run again, a step reads what is there and does only what is
missing. Which volume is which, and what a cut can leave, is in domains/backups/swap.py.

What Incus does with an import, a rename and a device was measured on Incus 7.8
(lab/README.md, "Volume import for a restore"):

* An imported volume is listed, with its keys, from the start of the unpack, and a failed one
  until the end. Only the Incus operation says that it is whole, so a volume nobody vouches for
  is deleted and imported again. An import cannot be cancelled, and its operation names the
  volume: one that still runs is waited for, also when no step recorded it.
* A rename is refused while a running instance has the volume, and a stopped instance's device
  follows it. After the two renames the device names the volume that was moved aside.
* A disk device that names a missing volume, set on a running instance, is refused and takes the
  mount away without a trace in the API. So a device is changed only on a stopped instance.
"""

from domains.backups import description, rewrite, swap
from domains.backups.archive import BrokenArchive, Copied
from domains.backups.models import Restore
from domains.backups.port import EngineError
from domains.operations.dispatcher import (
    StepContext,
    StepResult,
    failed,
    outcome_result,
    succeeded,
    unknown,
)
from domains.stacks import actions as stack_actions
from domains.stacks import service as stacks
from domains.stacks.actions import Action
from infrastructure.database import db
from infrastructure.incus import Operation as IncusOperation
from infrastructure.incus import Outcome, Owner
from infrastructure.incus.ownership import REVISION_KEY

_CHUNK = 1 << 20
KEPT, LEFT = "kept", "left"         # what a clear deletes: a replaced volume, or an incoming one


def _restore(ctx: StepContext) -> Restore:
    return db.session.get(Restore, ctx.extras["restore"])


def _volume(ctx: StepContext) -> dict:
    return _restore(ctx).volumes[ctx.step.params["index"]]


def _scope(ctx: StepContext, project: str, member: str):
    cache = ctx.extras.setdefault("scopes", {})
    if (project, member) not in cache:
        cache[(project, member)] = ctx.incus.scope(project, target=member)
    return cache[(project, member)]


def set_by(restore: str) -> str:
    """Who a secret says set it, when a restore did."""
    return f"restore {restore}"


def _mark(restore: Restore, index: int, **values) -> None:
    volumes = [dict(v) for v in restore.volumes]    # a new list: JSON columns are not watched
    volumes[index].update(values)
    restore.volumes = volumes
    db.session.commit()


# -- importing ------------------------------------------------------------------------------------

def _archive(repository, volume: dict, timeout: float):
    """What the client sends as the import's body, once it says which keys the volume gets.

    Incus takes the end of the request for the end of the archive, so the last piece (the
    archive's end, which `rewrite.stream` gives only for the bytes that were stored) is sent
    only after the backup's tool has ended well too. Anything else raises here, and the request
    is never finished."""
    def body(keys: dict):
        def change(text: bytes) -> bytes:
            return rewrite.index(text, name=volume["incoming"], keys=keys, size=volume["size"],
                                 idmap=volume["idmap"])
        held, broken = None, None
        with repository.read(volume["stored"], f"{volume['from']}.tar", timeout) as stream:
            try:
                for piece in rewrite.stream(iter(lambda: stream.read(_CHUNK), b""), change,
                                            Copied(volume["bytes"], volume["sha256"])):
                    if held is not None:
                        yield held
                    held = piece
            except BrokenArchive as error:
                if stream.read(1):
                    raise           # more was coming: it is the archive that is wrong
                broken = error      # nothing more came, and the tool may say why as it ends
        if broken is not None:
            raise broken
        if held is not None:
            yield held
    return body


def import_volume(ctx: StepContext) -> StepResult:
    """Read the volume from the backup into a new volume that belongs to this restore."""
    restore, index = _restore(ctx), ctx.step.params["index"]
    volume = restore.volumes[index]
    name, pool = volume["incoming"], volume["pool"]
    what = f"{volume['from']} imported as {name}"
    if volume.get("imported"):
        return succeeded(f"{name} is already imported")
    scope = _scope(ctx, volume["project"], volume["member"])
    owner = swap.incoming(restore.stack_id, restore.revision, restore.id, volume["to"])

    def there() -> bool:
        return ctx.incus.find_volume(scope, pool, name) is not None

    def asked_before(result) -> StepResult | None:
        """How an import that was already asked for ended, or None when nothing vouches for
        what it left."""
        if result.outcome is Outcome.SUCCESS and there():
            # Read after its end: a delete sent meanwhile waits for the import and is then
            # made, so an import can end well and leave no volume (lab, 2026-12-23).
            _mark(restore, index, imported=True)
            return succeeded(what)
        if result.outcome is Outcome.TIMED_OUT:
            return outcome_result(result, what)
        return None

    # An import an earlier run, or an earlier plan's step, asked for: Incus says how it ended.
    recorded = ctx.previous_operation or ctx.step.params.get("waits")
    settled = asked_before(ctx.wait_recorded(recorded)) if recorded else None
    left = settled is None and there()
    if left:
        # Incus may have accepted an import that no step got to record. It cannot be cancelled,
        # and deleting the volume under it is nobody's to try.
        running = ctx.incus.find_volume_import(scope, pool, name)
        if running is not None:
            settled = asked_before(ctx.wait(running))
            left = there()                  # a failed import takes its volume along
    if settled is not None:
        return settled
    if left:
        ctx.incus.delete_volume(scope, owner, pool, name)   # nobody vouches for it
    db.session.commit()                     # no transaction stays open for hours

    try:
        with ctx.extras["repository"]() as repository:
            operation = ctx.incus.import_volume(
                scope, owner, pool, name, _archive(repository, volume, ctx.remaining()))
    except (EngineError, BrokenArchive) as error:
        return failed(f"volume {volume['from']} was not imported, and Incus was left nothing: "
                      f"{error}")
    settled = outcome_result(ctx.wait(operation), what)
    if settled is None:
        return unknown(f"{what}: its Incus operation vanished, and a volume says nothing about "
                       f"being complete")
    if settled.status == "succeeded":
        _mark(restore, index, imported=True)
    return settled


# -- the swap -------------------------------------------------------------------------------------

def _parts(ctx: StepContext, restore: Restore, volume: dict, scope) -> tuple:
    """What N, I and K are now, and K's volume when it is there."""
    found = {name: ctx.incus.find_volume(scope, volume["pool"], name)
             for name in (volume["name"], volume["incoming"], volume["kept"]) if name}

    def what(name):
        resource = found.get(name)
        return swap.part(resource.config if resource else None, restore.stack_id, restore.id,
                         volume["to"])
    return (what(volume["name"]), what(volume["incoming"]), what(volume["kept"]),
            found.get(volume["kept"]))


def _moves(ctx: StepContext) -> tuple:
    """(the restore, the volume, its scope, the moves left or why there are none to make, K)."""
    restore, volume = _restore(ctx), _volume(ctx)
    scope = _scope(ctx, volume["project"], volume["member"])
    if volume.get("placed"):
        # Its swap is over, and what became of the volumes since is not this restore's to
        # judge: what it kept may have been deleted.
        return restore, volume, scope, [], None
    n, i, k, kept = _parts(ctx, restore, volume, scope)
    try:
        moves = swap.left(volume["mode"], n, i, k)
    except swap.Incoherent as error:
        moves = failed(f"volume {volume['to']}: {error}")
    return restore, volume, scope, moves, kept


def keep_volume(ctx: StepContext) -> StepResult:
    """Move the stack's volume aside, under the name it is kept by. Its keys change later, once
    its replacement is in place, so until then it is still the stack's volume."""
    restore, volume, scope, moves, _ = _moves(ctx)
    if isinstance(moves, StepResult):
        return moves
    if swap.KEEP not in moves:
        return succeeded(f"{volume['kept']} already holds what {volume['name']} was")
    ctx.incus.rename_volume(scope, swap.current(restore.stack_id, restore.revision, volume["to"]),
                            volume["pool"], volume["name"], volume["kept"])
    return succeeded(f"{volume['name']} is kept as {volume['kept']}")


def place_volume(ctx: StepContext) -> StepResult:
    """Give the restored volume the stack's name, then mark the kept one. The volume keeps the
    restore's keys: `mark-placed` makes it the stack's, once the devices and the secrets are
    right, and until then no apply plan takes the stack."""
    restore, volume, scope, moves, kept = _moves(ctx)
    if isinstance(moves, StepResult):
        return moves
    stack, revision, role, pool = restore.stack_id, restore.revision, volume["to"], volume["pool"]
    todo = [move for move in moves if move in (swap.PLACE, swap.MARK_KEPT)]
    if swap.PLACE in todo:
        ctx.incus.rename_volume(scope, swap.incoming(stack, revision, restore.id, role), pool,
                                volume["incoming"], volume["name"])
    if swap.MARK_KEPT in todo:
        # It keeps the revision it was made at.
        made_at = int(kept.config.get(REVISION_KEY) or revision)
        ctx.incus.retag_volume(scope, swap.current(stack, revision, role), pool, volume["kept"],
                               swap.kept(stack, made_at, restore.id, role))
    return succeeded(f"{volume['name']} holds the restored data" if todo
                     else f"{volume['name']} already holds the restored data")


def mark_placed(ctx: StepContext) -> StepResult:
    """Make the restored volume the stack's own: the swap's last write. It is refused while
    anything else of the swap is left, and it alone records the volume as in place."""
    restore, volume, scope, moves, _ = _moves(ctx)
    if isinstance(moves, StepResult):
        return moves
    if moves not in ([], [swap.MARK_PLACED]):
        return failed(f"volume {volume['to']} is not in place yet: {', '.join(moves)} still "
                      f"to do")
    stack, revision, role = restore.stack_id, restore.revision, volume["to"]
    if moves:
        ctx.incus.retag_volume(scope, swap.incoming(stack, revision, restore.id, role),
                               volume["pool"], volume["name"], swap.current(stack, revision, role))
    if not volume.get("placed"):
        _mark(restore, ctx.step.params["index"], placed=True)
    return succeeded(f"{volume['name']} is the stack's volume {role}" if moves
                     else f"{volume['name']} already is the stack's volume {role}")


def point_devices(ctx: StepContext) -> StepResult:
    """Set one instance's disk devices back to the derived names: its device followed the volume
    that was moved aside."""
    params, name = ctx.step.params, ctx.step.params["name"]
    scope = _scope(ctx, params["project"], params["member"])
    owner = Owner(ctx.extras["stack"], ctx.extras["revision"], service=params.get("service"),
                  slot=params.get("slot"))

    def read() -> tuple:
        """(the instance, its devices that do not name what they should)."""
        found = ctx.incus.find_instance(scope, name)
        devices = (found.data.get("devices") or {}) if found else {}
        return found, {device: source for device, source in params["devices"].items()
                       if (devices.get(device) or {}).get("source") != source}

    found, wrong = read()
    if found is None:
        return failed(f"instance {name} does not exist")
    devices = found.data.get("devices") or {}
    gone = sorted(device for device in wrong if device not in devices)
    if gone:
        return failed(f"instance {name} has no device {', '.join(gone)} any more")
    if not wrong:
        return succeeded(f"the devices of {name} already name the stack's volumes")
    # Never on a running instance: one refused change unmounts the volume, and nothing shows it.
    if found.data.get("status") != "Stopped":
        return failed(f"instance {name} is {found.data.get('status')}: a disk device is changed "
                      f"only while its instance is stopped")
    for device, source in sorted(wrong.items()):
        if ctx.incus.find_volume(scope, devices[device].get("pool"), source) is None:
            return failed(f"volume {source}, for device {device} of {name}, does not exist")
    changed = {device: {**devices[device], "source": source} for device, source in wrong.items()}
    what = f"{name}: {', '.join(sorted(changed))} set to the stack's volumes"
    answer = ctx.incus.replace_instance_devices(scope, owner, name, changed, [])
    settled = outcome_result(ctx.wait(answer), what) if isinstance(answer, IncusOperation) \
        else succeeded(what)
    if settled is not None and settled.status != "succeeded":
        return settled
    if read()[1]:
        # Read back: Incus said it was done, or said nothing, and the devices say otherwise.
        return unknown(f"{what}: its Incus operation vanished and the devices still differ") \
            if settled is None else failed(f"{what}: read back, the devices still differ")
    return succeeded(what)


def set_secrets(ctx: StepContext) -> StepResult:
    """Give the target's secrets the backup's values. Only their names are in the step."""
    names = ctx.step.params["names"]
    try:
        held = ctx.extras["described"]().secrets
    except EngineError as error:
        return failed(f"the backup's description could not be read: {error}")
    except description.Unusable as error:
        return failed(str(error))
    missing = sorted(name for name in names if name not in held)
    if missing:
        return failed(f"the backup holds no secret {', '.join(missing)}")
    changed = stacks.replace_secret_values(ctx.extras["stack"], {n: held[n] for n in names},
                                           set_by(ctx.extras["restore"]))
    db.session.commit()
    return succeeded(f"set from the backup: {', '.join(changed)}" if changed
                     else "the values were already the backup's")


# -- clearing what a restore left -----------------------------------------------------------------

def delete_restore_volume(ctx: StepContext) -> StepResult:
    """Delete one volume a restore kept, or one it imported and never put in place."""
    params, restore_id = ctx.step.params, ctx.extras["restore"]
    scope = _scope(ctx, params["project"], params["member"])
    stack = ctx.extras["stack"]
    owner = Owner(stack, 0, replaced=restore_id) if params["kind"] == KEPT \
        else Owner(stack, 0, restore=restore_id)
    existed = ctx.incus.find_volume(scope, params["pool"], params["name"]) is not None
    if existed and params["kind"] == LEFT and ctx.incus.find_volume_import(
            scope, params["pool"], params["name"]) is not None:
        return failed(f"Incus is still importing volume {params['name']}, and nothing is "
                      f"deleted under a running import")
    if existed:
        ctx.incus.delete_volume(scope, owner, params["pool"], params["name"])
    restore = _restore(ctx)
    if restore is not None and params["kind"] == LEFT:
        # What a later plan that continues this restore has to import again.
        for index, volume in enumerate(restore.volumes):
            if volume["incoming"] == params["name"] and volume.get("imported"):
                _mark(restore, index, imported=False)
    return succeeded(f"volume {params['name']} deleted" if existed
                     else f"volume {params['name']} is already gone")


_HOURS = 3600
ACTIONS = {action.name: action for action in (
    Action("import-volume", 24 * _HOURS, import_volume),    # the upload and the unpack
    Action("keep-volume", 300, keep_volume),
    Action("place-volume", 300, place_volume),
    Action("mark-placed", 120, mark_placed),
    Action("point-devices", 120, point_devices),
    Action("set-secrets", 900, set_secrets),
    Action("delete-restore-volume", 120, delete_restore_volume),
    # How a service is stopped, started and probed is the stack's to say.
    *(stack_actions.ACTIONS[name] for name in ("stop-instance", "start-instance", "probe-ready")),
)}
