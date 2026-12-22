#!/usr/bin/env python3
"""Trace-driven fault discovery on the owned debug Android checkout fixture."""

import argparse
import collections
import dataclasses
import json
import pathlib
import socket
import sqlite3
import tempfile
import uuid

from android_acceptance import APP, PORT, adb, checkout_with_adb, client_events, require_tools
from network_acceptance import Events, Handler, http_request, now, server

# User-supplied specification of invariants; the explorer does NOT know where the bug is.
MUTATIONS = ("/cart", "/orders", "/receipts")
SPEC = [
    {
        "id": "exactly_one_" + p[1:],
        "metric": "persisted_count",
        "path": p,
        "operator": "eq",
        "expected": 1,
    }
    for p in MUTATIONS
]


@dataclasses.dataclass(frozen=True, order=True)
class Target:
    method: str
    path: str
    occurrence: int

    def as_dict(self):
        return {**dataclasses.asdict(self), "phase": "after_2xx", "action": "withhold_response"}


def backend_handler(db):
    class Backend(Handler):
        def do_POST(self):
            body = self.read_json()
            if self.path == "/test/reset":
                with sqlite3.connect(db) as c:
                    c.execute("DELETE FROM mutations")
                return self.send_json(200, {"reset": True})
            key = self.headers.get("Idempotency-Key")
            intent = body.get("purchase_intent")
            if self.path not in MUTATIONS or not key or not intent:
                return self.send_json(400, {"error": "invalid test request"})
            with sqlite3.connect(db) as c:
                c.execute("BEGIN IMMEDIATE")
                row = c.execute(
                    "SELECT id, intent FROM mutations WHERE path=? AND idem_key=?", (self.path, key)
                ).fetchone()
                if row and row[1] != intent:
                    return self.send_json(409, {"error": "key reused"})
                if row:
                    ident, status = row[0], 200
                else:
                    ident, status = str(uuid.uuid4()), 201
                    c.execute(
                        "INSERT INTO mutations VALUES (?,?,?,?)", (ident, self.path, intent, key)
                    )
            self.send_json(status, {"id": ident})

        def do_GET(self):
            if self.path != "/test/mutations":
                return self.send_json(404, {})
            with sqlite3.connect(db) as c:
                rows = c.execute(
                    "SELECT id,path,intent,idem_key FROM mutations ORDER BY rowid"
                ).fetchall()
            self.send_json(
                200, {"rows": [dict(zip(("id", "path", "intent", "key"), r)) for r in rows]}
            )

    return Backend


def proxy_handler(port, plan, evidence):
    counters = collections.Counter()

    class Proxy(Handler):
        def do_POST(self):
            body = self.read_json()
            key = self.headers.get("Idempotency-Key", "")
            counters[("POST", self.path)] += 1
            occurrence = counters[("POST", self.path)]
            target = Target("POST", self.path, occurrence)
            fields = dict(method="POST", path=self.path, occurrence=occurrence, key=key)
            evidence.log("proxy", "request", **fields)
            status, payload = http_request(port, "POST", self.path, body, {"Idempotency-Key": key})
            evidence.log("proxy", "upstream_response", status=status, **fields)
            if target in plan and 200 <= status < 300:
                evidence.log("proxy", "response_withheld", status=status, **fields)
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
                self.connection.close()
                return
            evidence.log("proxy", "response_forwarded", status=status, **fields)
            self.send_payload(status, payload)

    return Proxy


def read_rows(port):
    code, data = http_request(port, "GET", "/test/mutations")
    if code != 200:
        raise RuntimeError("Backend inspection failed")
    return json.loads(data)["rows"]


def evaluate(spec, rows):
    if rows is None:
        return [{**s, "observed": None, "status": "INCONCLUSIVE"} for s in spec]
    counts = collections.Counter(r["path"] for r in rows)
    if any(
        s["metric"] != "persisted_count"
        or s["operator"] != "eq"
        or type(s["expected"]) is not int
        or s["expected"] < 0
        for s in spec
    ):
        raise ValueError("Unsupported assertion specification")
    return [
        {
            **s,
            "observed": counts[s["path"]],
            "status": "PASSED" if counts[s["path"]] == s["expected"] else "FAILED",
        }
        for s in spec
    ]


def evidence_verdict(events, device, rows, plan, ui_ok, run_id, spec):
    requests = [e for e in events if e["kind"] == "request"]
    attempts = [e for e in device if e["kind"] == "attempt"]
    # Pair in order, including retry keys; a withheld HTTP response must correspond to a
    # client transport error at that exact attempt, not merely an arbitrary error.
    attributed = bool(requests) and [(e["path"], e["key"]) for e in requests] == [
        (e["path"], e["key"]) for e in attempts
    ]
    faults = [e for e in events if e["kind"] == "response_withheld"]
    fired = {Target(e["method"], e["path"], e["occurrence"]) for e in faults}
    outputs = [
        e
        for e in device
        if e["kind"] in ("transport_error", "response_received", "unexpected_error")
    ]
    withheld = {(e["path"], e["occurrence"]) for e in faults}
    forwarded = {
        (e["path"], e["occurrence"]): e["status"]
        for e in events
        if e["kind"] == "response_forwarded"
    }
    per_path = collections.Counter()
    coherent = attributed and len(outputs) == len(attempts)
    if coherent:
        for attempt, outcome in zip(attempts, outputs):
            path = attempt["path"]
            per_path[path] += 1
            token = (path, per_path[path])
            coherent &= (attempt["path"], attempt["key"], attempt["number"]) == (
                outcome["path"],
                outcome["key"],
                outcome["number"],
            )
            if token in withheld:
                coherent &= outcome["kind"] == "transport_error"
            else:
                coherent &= (
                    outcome["kind"] == "response_received"
                    and str(forwarded.get(token)) == outcome["detail"]
                )
    inspected = rows is not None and all(r["intent"] == run_id for r in rows)
    assertions = evaluate(spec, rows if inspected else None)
    complete = bool(
        coherent and fired == set(plan) and len(faults) == len(plan) and ui_ok and inspected
    )
    if not complete:
        assertions = [{**a, "status": "INCONCLUSIVE"} for a in assertions]
    failed = [a["id"] for a in assertions if a["status"] == "FAILED"]
    return dict(
        status="FAILED" if failed else "PASSED" if complete else "INCONCLUSIVE",
        failure_signature=failed,
        assertions=assertions,
        fault_fired=[t.as_dict() for t in sorted(fired)],
        evidence_complete=complete,
        attribution_verified=bool(coherent),
        ui_confirmed=ui_ok,
    )


def execute(serial, backend, plan, build, purpose, inspect=True):
    events = Events()
    rid = str(uuid.uuid4())
    code, _ = http_request(backend, "POST", "/test/reset", {})
    if code != 200 or read_rows(backend):
        raise RuntimeError("Reset failed")
    events.log("runner", "reset_verified", persisted_count=0)
    if "Success" not in adb(serial, "shell", "pm", "clear", APP).stdout:
        raise RuntimeError("App reset failed")
    with server(proxy_handler(backend, set(plan), events), PORT):
        adb(
            serial,
            "shell",
            "am",
            "start",
            "-W",
            "-n",
            APP + "/.JourneyActivity",
            "--es",
            "run_id",
            rid,
        )
        ui_ok, ui_log = checkout_with_adb(serial)
        device = client_events(
            adb(serial, "logcat", "-d", "-v", "raw", "-s", "SyncLabJourney:I", "*:S").stdout, rid
        )
    rows = read_rows(backend) if inspect else None
    if rows is not None:
        events.log("backend", "mutation_rows_observed", count=len(rows))
    v = evidence_verdict(events.events, device, rows, plan, ui_ok, rid, SPEC)
    return dict(
        run_id=rid,
        build=build,
        purpose=purpose,
        target_plan=[t.as_dict() for t in plan],
        **v,
        rows=rows,
        host_events=events.events,
        device_events=device,
        ui_log=ui_log,
        timebase_note="Separate host/device monotonic clocks, correlated by route, attempt and key.",
    )


def candidates(baseline):
    if baseline["status"] != "PASSED" or baseline["target_plan"]:
        raise ValueError("Clean passing baseline required")
    return tuple(
        Target(e["method"], e["path"], e["occurrence"])
        for e in baseline["host_events"]
        if e["kind"] == "upstream_response"
        and e["method"] in ("POST", "PUT", "PATCH", "DELETE")
        and 200 <= e["status"] < 300
    )


def minimize(plan, signature, reproduces):
    # Re-run every deletion repeatedly; only accept a same-signature failure.
    # Result is 1-minimal for tested single deletions, not a global optimum.
    current = tuple(plan)
    while current:
        shortened = False
        for i in range(len(current)):
            proposal = current[:i] + current[i + 1 :]
            if reproduces(proposal, signature):
                current = proposal
                shortened = True
                break
        if not shortened:
            return current
    return current


def main(args):
    require_tools(args.serial, [args.buggy, args.fixed], "adb")
    report = {
        "schema_version": "0.2",
        "kind": "android_trace_exploration",
        "scope": "Owned synthetic Android app; localhost only",
        "created_at": now(),
        "assertion_spec": SPEC,
        "partial": True,
        "trials": [],
    }

    def save():
        tmp = args.out.with_suffix(".tmp")
        tmp.write_text(json.dumps(report, indent=2) + "\n")
        tmp.replace(args.out)

    def go(backend, plan, build, purpose, inspect=True):
        if len(report["trials"]) >= args.budget:
            raise RuntimeError("Run budget exhausted; partial report retained")
        row = execute(args.serial, backend, plan, build, purpose, inspect)
        report["trials"].append(row)
        print(
            f"{purpose}: {row['status']}  {[a['observed'] for a in row['assertions']]} faults={len(row['fault_fired'])}",
            flush=True,
        )
        save()
        return row

    with tempfile.TemporaryDirectory(prefix="synclab-explore-") as tmp:
        db = pathlib.Path(tmp) / "mutations.sqlite"
        with sqlite3.connect(db) as c:
            c.execute(
                "CREATE TABLE mutations(id TEXT PRIMARY KEY,path TEXT,intent TEXT,idem_key TEXT, UNIQUE(path,idem_key))"
            )
        with server(backend_handler(db)) as backend:
            adb(args.serial, "install", "-r", str(args.buggy.resolve()))
            baseline = go(backend, (), "buggy", "record_clean_baseline")
            discovered = candidates(baseline)
            if not discovered:
                raise RuntimeError("No candidate faults in baseline")
            report["candidates"] = [t.as_dict() for t in discovered]
            singles = []
            for target in discovered:
                singles.append(go(backend, (target,), "buggy", "explore_single"))
            failures = [row for row in singles if row["status"] == "FAILED"]
            combined = go(backend, discovered, "buggy", "explore_combined")
            if combined["status"] != "FAILED":
                raise RuntimeError("No reproducible combined failure; inspect report")
            sig = combined["failure_signature"]
            cache = {}

            def reproduce(plan, signature):
                rows = [go(backend, plan, "buggy", "minimize_replay") for _ in range(args.repeats)]
                result = all(
                    row["status"] == "FAILED" and row["failure_signature"] == signature
                    for row in rows
                )
                cache[tuple(plan)] = result
                return result

            minimal = minimize(discovered, sig, reproduce)
            reruns = [go(backend, minimal, "buggy", "verify_minimal") for _ in range(args.repeats)]
            rate = sum(r["status"] == "FAILED" and r["failure_signature"] == sig for r in reruns)
            # Explicit negative controls: missing evidence and unmatched fault cannot pass.
            no_evidence = go(backend, minimal, "buggy", "missing_evidence_control", False)
            unmatched = go(
                backend, (Target("POST", "/not-in-trace", 1),), "buggy", "unmatched_control"
            )
            adb(args.serial, "install", "-r", str(args.fixed.resolve()))
            fixed = [go(backend, minimal, "fixed", "verify_fix") for _ in range(args.repeats)]
            report["discovery"] = {
                "single_fault_failures": len(failures),
                "combined_failure_signature": sig,
                "initial_plan": [t.as_dict() for t in discovered],
                "minimal_plan": [t.as_dict() for t in minimal],
                "single_deletion_checks": [
                    {"plan": [t.as_dict() for t in p], "reproduced": ok} for p, ok in cache.items()
                ],
                "minimization_claim": "1-minimal under repeated single-deletion tests, not globally minimum",
                "observed_reproduction": {"same_failure": rate, "trials": len(reruns)},
                "fixed_passes": sum(r["status"] == "PASSED" for r in fixed),
                "fixed_trials": len(fixed),
            }
            report["acceptance_met"] = bool(
                failures
                and len(minimal) < len(discovered)
                and rate == args.repeats
                and all(r["status"] == "PASSED" for r in fixed)
                and no_evidence["status"] == unmatched["status"] == "INCONCLUSIVE"
                and not unmatched["fault_fired"]
            )
            report["partial"] = False
            save()
            print(json.dumps(report["discovery"], indent=2))
            return 0 if report["acceptance_met"] else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--serial", required=True)
    p.add_argument("--buggy", type=pathlib.Path, required=True)
    p.add_argument("--fixed", type=pathlib.Path, required=True)
    p.add_argument("--out", type=pathlib.Path, default=pathlib.Path("exploration-result.json"))
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--budget", type=int, default=50)
    args = p.parse_args()
    if args.repeats < 2 or args.budget < 1:
        p.error("repeats >= 2, budget >= 1")
    raise SystemExit(main(args))
