import json

import pytest

from corral_setup import steps
from corral_setup.context import Context
from corral_setup.host import Result
from corral_setup.runner import Action, Finding, Step, run_steps
from corral_setup.ui import Abort, Console


class FakeHost:
    def __init__(self, commands=None, files=None):
        self.commands = commands or {}
        self.files = dict(files or {})
        self.ran = []

    def run(self, argv, *, input=None, check=True, env=None, timeout=600):
        self.ran.append((argv, input))
        for prefix, result in self.commands.items():
            if tuple(argv[:len(prefix)]) == prefix:
                return result
        return Result(0, "", "")

    def which(self, name):
        return f"/usr/bin/{name}"

    def exists(self, path):
        return path in self.files

    def read(self, path):
        return self.files[path]

    def write(self, path, text, mode=0o644, owner="root", group="root"):
        self.files[path] = text

    def package_installed(self, package):
        return False


def console(answers=None, tmp_path=None):
    path = tmp_path / "answers.json"
    path.write_text(json.dumps(answers or {}))
    return Console(str(path))


def ctx_for(host, con, **overrides):
    values = dict(host=host, console=con, domain="home.test", realm="HOME.TEST",
                  admin_user="ana", password_source="a-long-password", member_address="10.0.0.5",
                  member_name="node01", pool={"name": "corral", "kind": "loop", "size": "10GiB"},
                  pam_krb5=True, harden_root=False)
    values.update(overrides)
    return Context(**values)


def test_secrets_are_refused_in_the_answers_file(tmp_path):
    path = tmp_path / "answers.json"
    path.write_text(json.dumps({"admin_password": "nope"}))
    with pytest.raises(Abort, match="CORRAL_SETUP_ADMIN_PASSWORD"):
        Console(str(path))


def test_a_question_without_an_answer_stops_instead_of_guessing(tmp_path):
    with pytest.raises(Abort, match="no answer for 'domain'"):
        console({}, tmp_path).ask("domain", "cluster domain")


class Flaky(Step):
    name = "flaky"

    def __init__(self, converges):
        self.converges, self.applied = converges, 0

    def detect(self, ctx):
        if self.applied and self.converges:
            return Finding("present", "done")
        return Finding("absent", "missing", [Action("fix", self._apply)])

    def _apply(self):
        self.applied += 1


def test_a_step_that_does_not_converge_stops_setup(tmp_path):
    con = console({"apply_flaky": True}, tmp_path)
    run_steps([Flaky(converges=True)], None, con)
    with pytest.raises(Abort, match="still absent after applying"):
        run_steps([Flaky(converges=False)], None, con)


def test_unknown_stops_and_is_never_treated_as_absent(tmp_path):
    class Unknown(Step):
        name = "unknown"

        def detect(self, ctx):
            return Finding("unknown", "could not read", [Action("would destroy", lambda: 1 / 0)])
    with pytest.raises(Abort, match="could not read"):
        run_steps([Unknown()], None, console({}, tmp_path))


def test_a_declined_step_applies_nothing(tmp_path):
    step = Flaky(converges=True)
    with pytest.raises(Abort, match="not applied"):
        run_steps([step], None, console({"apply_flaky": False}, tmp_path))
    assert step.applied == 0


def test_a_disk_with_partitions_is_refused(tmp_path):
    lsblk = json.dumps({"blockdevices": [{"name": "sda", "path": "/dev/sda", "type": "disk",
                                          "fstype": None, "children": [{"name": "sda1"}]}]})
    host = FakeHost({("incus", "query"): Result(1, "", "not found"),
                     ("lsblk",): Result(0, lsblk, "")})
    ctx = ctx_for(host, console({}, tmp_path),
                  pool={"name": "corral", "kind": "disk", "disk": "/dev/sda"})
    finding = steps.StackPool().detect(ctx)
    assert finding.status == "refused" and "partitions" in finding.summary


def test_a_port_held_by_an_instance_is_refused(tmp_path):
    instances = [{"name": "edge", "devices": {"p": {"type": "proxy",
                                                    "listen": "tcp:0.0.0.0:9443"}}}]
    host = FakeHost({("ss",): Result(0, "", ""),
                     ("incus", "query"): Result(0, json.dumps(instances), "")})
    finding = steps.Ports().detect(ctx_for(host, console({}, tmp_path)))
    assert finding.status == "refused" and "held by instance edge" in finding.summary


def test_kadmin_gets_the_password_on_stdin_never_in_argv(tmp_path):
    host = FakeHost()
    ctx = ctx_for(host, console({}, tmp_path))
    steps.Kerberos()._add_admin(ctx)
    argv, given = host.ran[-1]
    assert "a-long-password" not in " ".join(argv)
    assert given == "a-long-password\na-long-password\n"


def test_config_keeps_generated_secrets_on_a_rerun(tmp_path):
    host = FakeHost(files={"/etc/corral/corral.env":
                           "CORRAL_SECRET_KEY=kept\nCORRAL_ENCRYPTION_KEY=also-kept\n"})
    wanted = steps.Config().wanted(ctx_for(host, console({}, tmp_path)),
                                   {"CORRAL_SECRET_KEY": "kept",
                                    "CORRAL_ENCRYPTION_KEY": "also-kept"})
    assert wanted["CORRAL_SECRET_KEY"] == "kept"
    assert wanted["CORRAL_ENCRYPTION_KEY"] == "also-kept"
    assert wanted["CORRAL_LISTEN"] == "10.0.0.5:7443"


def test_a_registration_from_before_phase_2_gets_where_stacks_go(tmp_path):
    shown = {"name": "node01", "domain": "home.test", "backings": {}}
    host = FakeHost({("/usr/sbin/corral-manage", "cluster", "show"):
                     Result(0, json.dumps(shown), "")})
    ctx = ctx_for(host, console({}, tmp_path))
    finding = steps.Register().detect(ctx)
    assert finding.status == "absent"
    assert [a.describe for a in finding.actions] == [
        "record where stacks go: pool corral, network incusbr0"]
    finding.actions[0].apply()
    argv, given = host.ran[-1]
    assert argv == ["/usr/sbin/corral-manage", "cluster", "settings"]
    assert json.loads(given) == {"stack_pool": "corral", "stack_network": "incusbr0"}
    shown.update(stack_pool="corral", stack_network="incusbr0")
    host.commands[("/usr/sbin/corral-manage", "cluster", "show")] = Result(0, json.dumps(shown),
                                                                           "")
    assert steps.Register().detect(ctx).status == "present"


def test_the_service_step_wants_the_worker_too(tmp_path):
    host = FakeHost({("systemctl", "is-active", "corral-worker.service"):
                     Result(3, "inactive\n", "")})
    finding = steps.Service().detect(ctx_for(host, console({}, tmp_path)))
    assert finding.status == "absent"
    assert "corral-worker.service" in finding.summary
