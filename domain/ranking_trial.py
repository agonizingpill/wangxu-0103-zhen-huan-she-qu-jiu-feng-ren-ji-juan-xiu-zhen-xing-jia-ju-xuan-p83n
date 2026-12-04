"""Compare the candidate rank arrangement against the legacy one on frozen desk tickets.

A trial enrolls recommendation tickets already opened under one fitting guide.  Each
ticket carries the guide revision, measurement revision, stock snapshot and full rank
routes captured when the desk opened it, so replay is deterministic even while the
bench keeps issuing new recommendations.  A ticket without one available candidate is
recorded as incomparable rather than counted for or against the candidate arrangement.
"""
from hashlib import sha256
import json

from runtime.dispatch import canonical
from runtime.errors import BusinessError

from domain import arrangement, compatibility, kit_ranking, repair_types as data

BATCH = 5


def active_arrangement(conn):
    """The latest signed swap wins; without one the desk stays on the legacy arrangement."""
    row = conn.execute(
        "SELECT candidate,signed_slip FROM arrangement_swap ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return arrangement.LEGACY, None
    return row["candidate"], row["signed_slip"]


def trial(conn, code):
    row = conn.execute("SELECT * FROM ranking_trials WHERE code=?", (code,)).fetchone()
    if row is None:
        raise BusinessError("Ranking comparison trial not recorded", 404)
    return row


def open_trial(conn, body, _role):
    data.shape(body, {"trial"})
    code = data.token(body["trial"], "trial")
    current = compatibility.guide(conn)
    active, _ = active_arrangement(conn)
    if active != arrangement.LEGACY:
        raise BusinessError("The new arrangement is already in force; start a new comparison from it")
    tickets = conn.execute(
        "SELECT code FROM recommendation_notes WHERE guide=? ORDER BY code", (current["code"],),
    ).fetchall()
    if not tickets:
        raise BusinessError("Open at least one recommendation under this guide before a comparison")
    conn.execute(
        "INSERT INTO ranking_trials(code,guide,baseline,candidate,state) VALUES (?,?,?,?,'running')",
        (code, current["code"], arrangement.LEGACY, arrangement.TRIAL_CANDIDATE),
    )
    conn.executemany(
        "INSERT INTO trial_tickets(trial,recommendation,state,comparable) VALUES (?,?,'pending',0)",
        [(code, row["code"]) for row in tickets],
    )
    return note(conn, {"trial": code}, _role)


def frozen_ticket(conn, record):
    stock_row = conn.execute("SELECT inventory FROM recommendation_stock WHERE recommendation=?",
                             (record["code"],)).fetchone()
    if stock_row is None:
        return None, None, None
    inventory = json.loads(stock_row["inventory"])
    routes = {}
    for row in conn.execute(
        "SELECT kit,routes FROM recommendation_route_evidence WHERE recommendation=?", (record["code"],),
    ):
        routes[row["kit"]] = json.loads(row["routes"])
    return inventory, routes, None


def replay(conn, record, trial_row):
    """Replay both arrangements from the frozen evidence captured at recommendation time."""
    inventory, routes, _ = frozen_ticket(conn, record)
    if inventory is None:
        return False, "missing_freeze", None
    revision = conn.execute(
        "SELECT * FROM measured_interfaces WHERE machine=? AND revision=?",
        (record["machine"], record["machine_revision"]),
    ).fetchone()
    if revision is None:
        return False, "missing_freeze", None
    guide = compatibility.guide(conn, record["guide"])
    target = data.MachineFit.from_row(revision)
    eligible, rejected = kit_ranking.gate(conn, guide, target, inventory)
    if not eligible:
        reason = "material_shortage" if any(item["unavailable_units"] for item in rejected) else "no_candidate"
        return False, reason, None
    signals = {name: {} for name in ("wording", "clearance", "known_fit")}
    for kit_row in eligible:
        kit_code = kit_row["code"]
        if kit_code not in routes:
            return False, "missing_freeze", None
        for name, position in routes[kit_code].items():
            signals[name][kit_code] = position
    legacy_order, legacy_points = arrangement.order(signals, trial_row["baseline"])
    candidate_order, candidate_points = arrangement.order(signals, trial_row["candidate"])
    outcome = {
        "recommendation": record["code"],
        "eligible": [item["code"] for item in eligible],
        "baseline": legacy_order,
        "candidate": candidate_order,
        "baseline_top": legacy_order[0],
        "candidate_top": candidate_order[0],
        "agree": legacy_order == candidate_order,
        "scores": {
            trial_row["baseline"]: {key: round(value, 9) for key, value in legacy_points.items()},
            trial_row["candidate"]: dict(candidate_points),
        },
    }
    return True, None, outcome


def process_trial(conn, body, _role):
    data.shape(body, {"trial"}, {"limit"})
    code = data.token(body["trial"], "trial")
    row = trial(conn, code)
    limit = data.count(body.get("limit", BATCH), "limit", 1, 200)
    pending = conn.execute(
        "SELECT recommendation FROM trial_tickets WHERE trial=? AND state='pending' ORDER BY recommendation LIMIT ?",
        (code, limit),
    ).fetchall()
    if not pending:
        # Replaying a finished trial is a safe no-op so interrupted callers can retry freely.
        if row["state"] == "running":
            raise BusinessError("A running comparison must retain at least one pending ticket")
        return note(conn, {"trial": code}, _role)
    if row["state"] != "running":
        raise BusinessError("Only a running comparison can continue processing its tickets")
    for item in pending:
        record = kit_ranking.get(conn, item["recommendation"])
        comparable, reason, outcome = replay(conn, record, row)
        conn.execute(
            "UPDATE trial_tickets SET state='done',comparable=?,reason=?,outcome=? WHERE trial=? AND recommendation=?",
            (int(comparable), reason, canonical(outcome) if outcome else None, code, item["recommendation"]),
        )
    remaining = conn.execute(
        "SELECT count(*) AS n FROM trial_tickets WHERE trial=? AND state='pending'", (code,),
    ).fetchone()["n"]
    if remaining == 0:
        conn.execute("UPDATE ranking_trials SET state='complete',completed_at=CURRENT_TIMESTAMP WHERE code=?", (code,))
    return note(conn, {"trial": code}, _role)


def worker_once(conn):
    """Background hook: advance the oldest running trial by one bounded batch."""
    row = conn.execute(
        "SELECT code FROM ranking_trials WHERE state='running' ORDER BY opened_at,code LIMIT 1"
    ).fetchone()
    if row is not None:
        process_trial(conn, {"trial": row["code"], "limit": BATCH}, "worker")


def digest(conn, code):
    rows = [
        dict(row) for row in conn.execute(
            "SELECT trial,recommendation,state,comparable,reason,outcome FROM trial_tickets "
            "WHERE trial=? ORDER BY recommendation", (code,),
        )
    ]
    return sha256(canonical(rows).encode()).hexdigest()


def sign_trial(conn, body, _role):
    data.shape(body, {"trial", "fingerprint", "slip"})
    code = data.token(body["trial"], "trial")
    stamp = data.token(body["slip"], "slip")
    row = trial(conn, code)
    if row["state"] != "complete":
        raise BusinessError("Only a fully processed comparison can be signed")
    current = compatibility.guide(conn)
    if current["code"] != row["guide"]:
        raise BusinessError("The fitting guide changed before the supervisor signed; this comparison is stale")
    compared = conn.execute(
        "SELECT count(*) AS n FROM trial_tickets WHERE trial=? AND comparable=1", (code,),
    ).fetchone()["n"]
    if compared == 0:
        raise BusinessError("A comparison without one comparable ticket cannot authorize a swap")
    fingerprint = digest(conn, code)
    if fingerprint != body["fingerprint"]:
        raise BusinessError("Signed comparison sheet no longer matches the replayed ticket evidence")
    conn.execute("UPDATE ranking_trials SET state='signed',signed_slip=?,fingerprint=? WHERE code=?",
                 (stamp, fingerprint, code))
    return note(conn, {"trial": code}, _role)


def swap_arrangement(conn, body, _role):
    data.shape(body, {"trial"})
    code = data.token(body["trial"], "trial")
    row = trial(conn, code)
    if row["state"] != "signed":
        raise BusinessError("Activate the new arrangement only from a supervisor-signed comparison")
    current = compatibility.guide(conn)
    if current["code"] != row["guide"]:
        raise BusinessError("The guide used by this comparison is no longer current")
    already = conn.execute("SELECT 1 FROM arrangement_swap WHERE baseline=?", (row["baseline"],)).fetchone()
    if already:
        raise BusinessError("This baseline arrangement has already been swapped out once")
    conn.execute(
        "INSERT INTO arrangement_swap(trial,baseline,candidate,signed_slip) VALUES (?,?,?,?)",
        (code, row["baseline"], row["candidate"], row["signed_slip"]),
    )
    active, slip = active_arrangement(conn)
    return {"trial": code, "active_arrangement": active, "arrangement_slip": slip}


def note(conn, body, _role):
    data.shape(body, {"trial"})
    code = data.token(body["trial"], "trial")
    row = trial(conn, code)
    tickets = conn.execute(
        "SELECT * FROM trial_tickets WHERE trial=? ORDER BY recommendation", (code,),
    ).fetchall()
    comparable = [item for item in tickets if item["comparable"] == 1]
    disagreements = [
        item["recommendation"] for item in comparable
        if json.loads(item["outcome"])["agree"] is False
    ]
    counts = {"total": len(tickets), "pending": 0, "comparable": len(comparable),
              "incomparable": len(tickets) - len(comparable), "disagreements": len(disagreements)}
    reasons = {}
    for item in tickets:
        if item["comparable"] == 0 and item["reason"] is not None:
            reasons[item["reason"]] = reasons.get(item["reason"], 0) + 1
        if item["state"] == "pending":
            counts["pending"] += 1
    active_code, active_slip = active_arrangement(conn)
    return {
        "trial": dict(row),
        "counts": counts,
        "incomparable_reasons": reasons,
        "disagreement_tickets": disagreements,
        "tickets": [dict(item) for item in tickets],
        "active_arrangement": active_code,
        "active_arrangement_slip": active_slip,
    }
