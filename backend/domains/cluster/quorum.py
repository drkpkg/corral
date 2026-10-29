"""
Quorum from the members list (ADR 0001).

Voters are the members holding `database-leader` or `database`. If the API answered, the cluster
had quorum when it answered. What is worth showing is how many voters may still fail
(`tolerance`), and which voters are offline. With one or two voters the tolerance is 0: losing one
member stops the cluster's API. PLAN 0.2 measures that.
"""

VOTER_ROLES = {"database-leader", "database"}


def quorum(members: list[dict]) -> dict:
    voters = [m for m in members if VOTER_ROLES & set(m.get("roles") or [])]
    online = [m for m in voters if m.get("status") == "Online"]
    offline = sorted(m.get("server_name", "?") for m in voters if m not in online)
    tolerance = max((len(voters) - 1) // 2 - len(offline), 0)
    status = "degraded" if offline else "ok"
    note = None
    if (len(voters) - 1) // 2 == 0:
        note = "Losing a voting member stops the cluster's API (ADR 0001)."
    return {"status": status, "voters": len(voters), "online_voters": len(online),
            "offline_voters": offline, "tolerance": tolerance, "note": note}
