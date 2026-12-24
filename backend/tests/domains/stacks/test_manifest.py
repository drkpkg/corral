"""The manifest without a database: schema, defaults, references, expressions (ADR 0004)."""

import pathlib

import pytest

from domains.backups import declared
from domains.stacks import interpolation, manifest, names, planner

EXAMPLES = pathlib.Path(__file__).resolve().parents[4] / "examples" / "stacks"

BASE = """\
apiVersion: corral/v1
kind: Stack
metadata: {name: shop, project: default}
spec:
  placement: {member: node01}
  secrets:
    db-password: {generate: {length: 24}}
  volumes:
    pgdata: {size: 2GiB}
  services:
    db:
      image: {oci: docker.io/library/postgres:16}
      resources: {cpu: 1, memory: 512MiB}
      env:
        POSTGRES_PASSWORD: {secret: db-password}
      mounts:
        - {volume: pgdata, path: /var/lib/postgresql/data}
      probes:
        ready: {exec: [pg_isready, -U, postgres], timeout: 90s}
    web:
      image: {oci: docker.io/library/nginx:1.27}
      resources: {cpu: 1, memory: 256MiB}
      env:
        DATABASE_URL: "postgres://postgres:${secret:db-password}@${services.db.host}/shop"
"""


def problems_of(text):
    normalized, problems = manifest.validate(text)
    return normalized, {(p.path, p.message) for p in problems}


def paths_of(text):
    return {path for path, _ in problems_of(text)[1]}


def test_a_valid_manifest_is_normalized_with_the_schema_defaults():
    normalized, problems = problems_of(BASE)
    assert problems == set()
    db = normalized["spec"]["services"]["db"]
    assert db["type"] == "container"
    assert db["update"] == "recreate"
    assert db["resources"]["disk"] == "8GiB"
    assert db["mounts"][0]["readonly"] is False
    assert db["probes"]["ready"]["timeout"] == "90s"
    assert normalized["spec"]["secrets"]["db-password"]["generate"] == {"length": 24,
                                                                        "alphabet": "alnum"}
    assert normalized["spec"]["volumes"]["pgdata"]["backup"] is False


def test_the_digest_follows_the_normalized_form_not_the_spelling():
    respaced = BASE.replace("resources: {cpu: 1, memory: 512MiB}",
                            "resources:\n        cpu: 1\n        memory: 512MiB")
    assert manifest.digest(problems_of(BASE)[0]) == manifest.digest(problems_of(respaced)[0])


def test_the_examples_are_valid():
    found = {path.name: problems_of(path.read_text())[1] for path in EXAMPLES.glob("*.yaml")}
    assert found and all(problems == set() for problems in found.values()), found


def test_the_ingress_template_is_a_valid_manifest():
    from domains.ingress import template
    normalized, problems = problems_of(template.manifest("node01"))
    assert problems == set()
    assert normalized["metadata"]["name"] == "ingress-node01"
    assert normalized["spec"]["placement"] == {"member": "node01"}
    assert template.stack_name("Corral_Lab.1") == "ingress-corral-lab-1"
    assert template.stack_name("x" * 40) is None


def test_a_repeated_key_is_an_error_not_a_silent_overwrite():
    text = BASE.replace("      resources: {cpu: 1, memory: 256MiB}\n",
                        "      resources: {cpu: 1, memory: 256MiB}\n"
                        "      resources: {cpu: 2, memory: 256MiB}\n")
    _, problems = problems_of(text)
    assert any("'resources' appears twice" in message for _, message in problems)


@pytest.mark.parametrize("text,needle", [
    ("[1, 2]", "a YAML mapping"),
    ("a: [", "not valid YAML"),
])
def test_what_is_not_a_mapping_is_refused(text, needle):
    _, problems = problems_of(text)
    assert any(needle in message for _, message in problems)


@pytest.mark.parametrize("change,path", [
    (("name: shop", "name: Shop_1"), "metadata.name"),
    (("name: shop", "name: " + "s" * 31), "metadata.name"),
    (("docker.io/library/nginx:1.27", "nginx"), "spec.services.web.image.oci"),
    (("memory: 256MiB", "memory: 256M"), "spec.services.web.resources.memory"),
    (("  services:\n    db:", "  services:\n    DB:"), "spec.services"),
])
def test_the_schema_names_where_it_fails(change, path):
    assert path in paths_of(BASE.replace(*change))


def test_undeclared_secrets_volumes_and_services_are_refused():
    text = (BASE.replace("{secret: db-password}", "{secret: nope}")
                .replace("volume: pgdata", "volume: missing")
                .replace("${services.db.host}", "${services.cache.host}"))
    problems = problems_of(text)[1]
    assert ("spec.services.db.env.POSTGRES_PASSWORD", "no secret 'nope' is declared") in problems
    assert ("spec.services.db.mounts.0.volume", "no volume 'missing' is declared") in problems
    assert ("spec.services.web.env.DATABASE_URL",
            "${services.cache.host}: no service 'cache'") in problems


def test_a_secret_outside_env_and_files_is_refused():
    text = BASE.replace("    web:\n", "    web:\n      incus:\n        config:\n"
                                       "          user.note: \"${secret:db-password}\"\n")
    problems = problems_of(text)[1]
    assert ("spec.services.web.incus.config.user.note",
            "${secret:db-password}: secrets are allowed only in env and files") in problems


def test_an_unknown_expression_is_refused():
    assert ("spec.services.web.env.DATABASE_URL", "${cluster.secret_key} is not an expression "
            "corral knows") in problems_of(BASE.replace("${services.db.host}",
                                                        "${cluster.secret_key}"))[1]


def test_a_pinned_address_is_picked_from_the_top_and_never_twice():
    from domains.stacks import addresses
    assert addresses.allocate("10.97.0.1/24", set(), 2) == ["10.97.0.254", "10.97.0.253"]
    taken = {"10.97.0.254", "10.97.0.252"}
    assert addresses.allocate("10.97.0.1/24", taken, 2) == ["10.97.0.253", "10.97.0.251"]
    with pytest.raises(ValueError, match="no free address"):
        addresses.allocate("10.97.0.1/30", {"10.97.0.2"}, 1)   # .1 is the bridge itself
    normalized = problems_of(BASE.replace("${services.db.host}", "${services.db.ipv4}"))[0]
    assert addresses.pinned_services(normalized) == {"db"}


def test_leases_and_other_instances_pins_are_taken():
    from domains.stacks import addresses
    leases = [{"address": "10.97.0.254", "type": "static"}, {"address": "10.97.0.10"}]
    instances = [{"devices": {"eth0": {"ipv4.address": "10.97.0.253"}}}, {"devices": {}}]
    assert addresses.used(leases, instances) == {"10.97.0.254", "10.97.0.10", "10.97.0.253"}


def test_blue_green_with_a_writable_volume_is_refused_by_the_schema():
    text = BASE.replace("      resources: {cpu: 1, memory: 512MiB}\n",
                        "      resources: {cpu: 1, memory: 512MiB}\n      update: blue-green\n")
    assert any(path.startswith("spec.services.db") for path in paths_of(text))
    readonly = text.replace("path: /var/lib/postgresql/data}",
                            "path: /var/lib/postgresql/data, readonly: true}")
    assert not any(path.startswith("spec.services.db") for path in paths_of(readonly))


def test_an_oci_image_cannot_be_a_vm():
    text = BASE.replace("      resources: {cpu: 1, memory: 256MiB}\n",
                        "      resources: {cpu: 1, memory: 256MiB}\n      type: vm\n")
    assert any(path.startswith("spec.services.web") for path in paths_of(text))


@pytest.mark.parametrize("key", ["user.corral.stack", "security.privileged", "environment.X",
                                 "limits.memory", "volatile.eth0.hwaddr"])
def test_the_escape_hatch_cannot_reach_what_corral_owns(key):
    text = BASE.replace("    web:\n", f"    web:\n      incus:\n        config:\n"
                                       f"          {key}: \"x\"\n")
    assert any(path.startswith("spec.services.web.incus.config") for path in paths_of(text))


def test_two_parts_that_derive_the_same_name_are_refused():
    # A blue-green `web` takes shop-web-a and shop-web-b; a service named `web-a` takes
    # shop-web-a too.
    text = BASE.replace("    web:\n", "    web-a:\n      image: {oci: docker.io/library/redis:7}"
                                       "\n      resources: {cpu: 1, memory: 128MiB}\n    web:\n")
    text = text.replace("      resources: {cpu: 1, memory: 256MiB}\n",
                        "      resources: {cpu: 1, memory: 256MiB}\n      update: blue-green\n")
    _, problems = problems_of(text)
    assert ("spec.services", "two parts of the stack derive the instance name shop-web-a") \
        in problems


def test_derived_names_include_both_slots():
    normalized = problems_of(BASE.replace(
        "      resources: {cpu: 1, memory: 256MiB}\n",
        "      resources: {cpu: 1, memory: 256MiB}\n      update: blue-green\n"))[0]
    assert names.derived(normalized) == {("volume", "shop-pgdata"), ("instance", "shop-db"),
                                         ("instance", "shop-web-a"), ("instance", "shop-web-b")}


def test_a_service_with_a_route_is_valid():
    assert paths_of(BASE.replace("      resources: {cpu: 1, memory: 256MiB}\n",
                                 "      resources: {cpu: 1, memory: 256MiB}\n"
                                 "      routes: [{host: 'shop.${cluster.domain}', port: 80}]\n"
                                 )) == set()


# -- backups --------------------------------------------------------------------------------------

def _with_backups(rest, marked=True):
    text = BASE.replace("pgdata: {size: 2GiB}", "pgdata: {size: 2GiB, backup: true}")
    return (text if marked else BASE) + f"  backups: {{schedule: '0 3 * * *', target: nas{rest}}}\n"


def test_backups_get_their_defaults():
    normalized, problems = problems_of(_with_backups(", pre: [{service: db, exec: [sync]}]"))
    assert problems == set()
    assert normalized["spec"]["backups"] == {
        "schedule": "0 3 * * *", "target": "nas", "retention": {"daily": 7},
        "verify": {"schedule": "0 5 * * 0"},
        "pre": [{"service": "db", "exec": ["sync"], "timeout": "10m"}]}
    # A retention that is given is what is kept, and nothing is added to it.
    given = problems_of(_with_backups(", retention: {weekly: 4}"))[0]
    assert given["spec"]["backups"]["retention"] == {"weekly": 4}


@pytest.mark.parametrize("rest, path", [
    (", verify: {schedule: '0 0 31 2 *'}", "spec.backups.verify.schedule"),
    (", verify: {schedule: '0 5 * *'}", "spec.backups.verify.schedule"),
    (", verify: {restore: maybe}", "spec.backups.verify.restore"),
    (", verify: {beforeDelete: 1}", "spec.backups.verify.beforeDelete"),
    (", verify: {acceptUnknownSpool: []}", "spec.backups.verify.acceptUnknownSpool"),
    (", pre: [{service: db, exec: [sync]}, {service: nope, exec: [sync]}]",
     "spec.backups.pre.1.service"),
    (", retention: {}", "spec.backups.retention"),
    (", retention: {daily: 0}", "spec.backups.retention.daily"),
])
def test_what_backups_cannot_say(rest, path):
    assert paths_of(_with_backups(rest)) == {path}


def test_what_a_check_and_a_delete_do_is_declared():
    normalized, problems = problems_of(_with_backups(", verify: {restore: true}"))
    assert problems == set() and normalized["spec"]["backups"]["verify"] == {
        "schedule": "0 5 * * 0", "restore": True, "beforeDelete": True,
        "acceptUnknownSpool": False}
    wanted = declared.read(normalized)
    assert (wanted.level, wanted.before_delete, wanted.accept_unknown_spool) == (
        "verified", True, False)
    # One that says nothing of it, or that was stored before it could, gets the same defaults.
    wanted = declared.read(problems_of(_with_backups(""))[0])
    assert (wanted.level, wanted.before_delete, wanted.accept_unknown_spool) == (
        "readable", True, False)


@pytest.mark.parametrize("schedule", ["0 0 31 2 *", "61 * * * *", "@daily", "0 3 * * mon"])
def test_a_schedule_has_to_be_one(schedule):
    text = _with_backups("").replace("'0 3 * * *'", f"'{schedule}'")
    assert paths_of(text) == {"spec.backups.schedule"}


def test_backups_need_a_marked_volume():
    assert paths_of(_with_backups("", marked=False)) == {"spec.backups"}


def test_what_an_instance_is_made_from_leaves_out_backups_and_the_description():
    plain, backed = problems_of(BASE)[0], problems_of(_with_backups(""))[0]
    assert manifest.digest(plain) != manifest.digest(backed)
    assert manifest.built(plain) == manifest.built(backed)
    assert "backups" in backed["spec"]
    other = problems_of(BASE.replace("nginx:1.27", "nginx:1.28"))[0]
    assert manifest.built(plain) != manifest.built(other)


# -- interpolation --------------------------------------------------------------------------------

VALUES = {"stack.name": "shop", "cluster.domain": "home.example", "services.db.host":
          "shop-db.incus"}


def test_a_plan_renders_everything_but_secrets():
    text = "postgres://u:${secret:pw}@${services.db.host}/x"
    planned = interpolation.render(text, VALUES, None)
    assert planned == "postgres://u:${secret:pw}@shop-db.incus/x"
    assert interpolation.render(planned, {}, {"pw": "s3cr3t"}) == "postgres://u:s3cr3t@shop-db.incus/x"


def test_the_escape_survives_the_plan_and_becomes_a_literal_at_the_step():
    planned = interpolation.render("echo $${HOME} ${stack.name}", VALUES, None)
    assert planned == "echo $${HOME} shop"
    assert interpolation.render(planned, {}, {}) == "echo ${HOME} shop"
    assert interpolation.check("echo $${HOME}", secrets_allowed=True, secrets=set(),
                               services=set()) == []


def test_a_missing_value_is_never_rendered_as_empty():
    with pytest.raises(interpolation.InterpolationError, match="cluster.domain"):
        interpolation.render("x.${cluster.domain}", {"cluster.domain": None}, {})
    with pytest.raises(interpolation.InterpolationError, match="no value"):
        interpolation.render("${secret:pw}", {}, {})


def test_services_that_others_name_come_first():
    services = {"web": {"env": {"DB": "${services.db.host}", "C": "${services.cache.host}"}},
                "db": {}, "cache": {"env": {"DB": "${services.db.host}"}}}
    assert planner.service_order(services) == ["db", "cache", "web"]
    cycle = {"a": {"env": {"X": "${services.b.host}"}}, "b": {"env": {"X": "${services.a.host}"}}}
    assert planner.service_order(cycle) == ["a", "b"]


def test_image_sources():
    assert planner.image_source({"oci": "docker.io/library/postgres:16"}) == {
        "type": "image", "protocol": "oci", "server": "https://docker.io",
        "alias": "library/postgres:16"}
    assert planner.image_source({"oci": "ghcr.io/acme/app:1.2"})["server"] == "https://ghcr.io"
    assert planner.image_source({"incus": "images:debian/13"}) == {
        "type": "image", "protocol": "simplestreams",
        "server": "https://images.linuxcontainers.org", "alias": "debian/13"}
