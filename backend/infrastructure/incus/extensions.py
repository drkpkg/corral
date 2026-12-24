"""
The API extensions corral relies on (ADR 0002, "Versions"). Incus serves one API, `/1.0`, that
only grows: each addition is a named entry in `api_extensions`. corral asks for names, never
compares version numbers, and refuses a cluster that lacks any of these at registration.

A feature that uses a new endpoint or field adds its extension here.
"""

REQUIRED = frozenset({
    "clustering",
    "clustering_join_token",
    "clustering_evacuation",
    "clustering_evacuation_live",
    "console",
    "backup_compression_algorithm",
    "backup_override_name",
    "console_vga_type",
    "container_backup",
    "container_exec_recording",
    "custom_volume_backup",
    "direct_backup",
    "etag",
    "images_all_projects",
    "instance_all_projects",
    "instance_port_forward",
    "instances_rebuild",
    "metadata_configuration",
    "metrics",
    "network_acl",
    "network_bridge_acl",
    "network_bridge_acl_devices",
    "network_leases",
    "network_state",
    "resources",
    "storage_api_local_volume_handling",
    "storage_api_volume_rename",
    "storage_api_volume_snapshots",
    "storage_volume_state",
    "warnings",
})


def missing(server: dict) -> list[str]:
    """The required extensions a server (`GET /1.0`) does not have."""
    return sorted(REQUIRED - set(server.get("api_extensions") or []))
