"""Dummy backend storage for the Sentinel Vision wireframe prototype.

The whole prototype state is one small JSON document. On AWS it is kept in a
DynamoDB item (set TABLE_NAME); locally it is a JSON file next to this module.
Nothing here is real evidence: the seed cases are sample data.
"""
import hashlib
import json
import os
import time

TABLE_NAME = os.environ.get("TABLE_NAME")
LOCAL_FILE = os.environ.get("STATE_FILE", os.path.join(os.path.dirname(__file__), "state.local.json"))
STATE_KEY = "state"
STATE_VERSION = 2

_table = None


def _dynamo_table():
    global _table
    if _table is None:
        import boto3  # available in the Lambda runtime

        _table = boto3.resource("dynamodb").Table(TABLE_NAME)
    return _table


def load():
    state = None
    if TABLE_NAME:
        item = _dynamo_table().get_item(Key={"id": STATE_KEY}, ConsistentRead=True).get("Item")
        state = json.loads(item["data"]) if item else None
    elif os.path.exists(LOCAL_FILE):
        with open(LOCAL_FILE) as f:
            state = json.load(f)
    if not state or state.get("version") != STATE_VERSION:
        state = seed()
        save(state)
    return state


def save(state):
    data = json.dumps(state, separators=(",", ":"))
    if TABLE_NAME:
        _dynamo_table().put_item(Item={"id": STATE_KEY, "data": data})
    else:
        with open(LOCAL_FILE, "w") as f:
            f.write(data)


def new_case(cid, title, desc, created, parent=None):
    return {"id": cid, "title": title, "description": desc, "created_at": created, "updated_at": created,
            "closed": False, "final_decision": None, "final_note": "", "decided_at": None, "parent": parent,
            "children": [], "evidence_ids": [], "notes": "", "awaiting": False,
            "history": [{"at": created, "text": f"Child case created from {parent}" if parent else "Case created"}]}


def seed(now=None):
    """Three sample cases: one waiting on review, one closed, one new."""
    now = now or time.time()
    day = 86400
    state = {"version": STATE_VERSION, "next_case": 4, "next_run": 3, "next_ev": 5, "device_free_at": 0,
             "cases": {}, "evidence": {}, "runs": {}}

    def evidence(c, eid, name, size, added, run_id, decision=None, note=""):
        state["evidence"][eid] = {
            "id": eid, "case_id": c["id"], "name": name, "type": "image/jpeg", "size": size,
            "width": 3024, "height": 4032, "sha256": hashlib.sha256((eid + name).encode()).hexdigest(),
            "added_at": added, "run_id": run_id, "analysed_at": added + 30,
            "decision": ({"value": decision, "note": note, "at": added + 3600} if decision else None),
            "request": None,
        }
        c["evidence_ids"].append(eid)
        return eid

    c1 = state["cases"]["CASE-001"] = new_case(
        "CASE-001", "Viral rally photo, Sector 12",
        "Three images shared on social media claiming to show the rally on 14 Dec.", now - 3 * day)
    t1 = now - 3 * day + 600
    ids1 = [evidence(c1, "EV-001", "rally_wide.jpg", 2_340_112, t1, "RUN-0001", "Additional evidence requested",
                     "The submitted image is heavily compressed. An original or uncompressed copy is needed "
                     "before a final decision."),
            evidence(c1, "EV-002", "rally_closeup.jpg", 1_120_554, t1, "RUN-0001", "Refer for examination",
                     "Banner text edges look pasted in."),
            evidence(c1, "EV-003", "rally_banner.jpg", 980_771, t1, "RUN-0001")]
    state["evidence"]["EV-001"]["request"] = {"needs": ["Original file from the source"], "at": t1 + 3600}
    c1["history"] += [{"at": t1, "text": "3 images confirmed (EV-001 to EV-003)"},
                      {"at": t1 + 30, "text": "Screening finished for 3 images"},
                      {"at": t1 + 3600, "text": "Decision on CASE-001 / EV-001: Additional evidence requested"},
                      {"at": t1 + 3700, "text": "Decision on EV-002: Refer for examination"}]
    c1["updated_at"] = t1 + 3700

    c2 = state["cases"]["CASE-002"] = new_case("CASE-002", "Forged identity card scan",
                                               "Scan submitted with a loan application.", now - 6 * day)
    t2 = now - 6 * day + 900
    ids2 = [evidence(c2, "EV-004", "id_front.jpg", 860_204, t2, "RUN-0002", "No Further Action",
                     "No sign of editing; matches the issuing office's template.")]
    c2.update(closed=True, final_decision="No Further Action", final_note="Scan is consistent with the original.",
              decided_at=now - 5 * day, updated_at=now - 5 * day)
    c2["history"] += [{"at": t2, "text": "1 image confirmed (EV-004)"},
                      {"at": t2 + 30, "text": "Screening finished for 1 image"},
                      {"at": now - 5 * day, "text": "Final decision recorded: No Further Action. Case closed"}]

    state["cases"]["CASE-003"] = new_case("CASE-003", "Morphed chat screenshots", "", now - 1 * day)

    for rid, cid, ids, start in (("RUN-0001", "CASE-001", ids1, t1), ("RUN-0002", "CASE-002", ids2, t2)):
        state["runs"][rid] = {"id": rid, "case_id": cid, "evidence_ids": ids, "state": "done",
                              "queued_at": start, "queue_key": [1, start], "start_at": start,
                              "base": len(ids), "pause_at": None, "finished_at": start + 30, "paused_after": None}
    return state
