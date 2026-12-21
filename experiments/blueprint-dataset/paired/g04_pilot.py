"""Validate a synthetic follow-up against its sealed bilingual parent."""
import jsonpatch

from d01_integrate import digest, verify_inputs
from d01_packet import put, rights
from expansion import WORK, TASKS, views, seal_shard, encode, bp, checked_delta
from g02_export import checked, proof_check
from g02_holds import triage
from g02_pilot import check_conversation
from g04_native import bind

PARENTS = {
    "tfready": ("dialog", "3c74848aee4ab52de150ebfe67e1232fee2ad3a942589140e5c1581d08a83644"),
    "cfnblocked": ("positive", "6286ab4bf3374ed052ef8136f2c3724cc7c26a421a3ba7be2350342c35431135"),
}


def parents(name):
    shard, pin = PARENTS[name]
    rows, decisions = checked("g02_final", shard, pin)
    proof_check("g02_final", shard, rows)
    assert all(d["verdict"] == "PASS" for d in decisions.values())
    return {r["id"]: r for r in rows}


def validate_transition(parent, r):
    assert r["source"] == parent["source"] and r["language"] == parent["language"]
    assert r["id"] != parent["id"] and r["parent_id"] == parent["id"]
    assert digest(parent) == r["parent_record_sha256"]
    assert digest(parent["student"]) == r["parent_input_sha256"]
    assert digest(parent["gold"]) == r["parent_gold_sha256"]
    assert r["student"]["files"] == parent["student"]["files"]
    conv = r["student"]["conversation"]
    history = parent["student"]["conversation"]
    assert conv[:len(history)] == history and len(conv) > len(history)
    assert conv[-1]["role"] == "user"
    g, old = r["gold"], parent["gold"]
    assert g["output_format"] == old["output_format"] and g["ready"] != old["ready"]
    assert g["observed_resources"] == old["observed_resources"]
    assert g["intent"] == old["intent"] and g["ready"] == bool(r["files"]) == bool(r["plan"])
    assert set(views(r)) == set(TASKS)
    if g["ready"]:
        assert g["output_format"] == "terraform" and not g["questions"] and not g["conflicts"]
        assert not g["proposals"] and len(old["questions"]) == 1
        path = old["questions"][0]["path"]
        assert bp.pointer_get(old, path) is None
        assert bp.pointer_get(g, path) is not None
        expected = jsonpatch.apply_patch(old, [{"op":"replace", "path":path, "value":bp.pointer_get(g, path)}])
        for key in ("resources", "constraints", "region"):
            assert encode(g[key]) == encode(expected[key])
        assert any(e["path"] == path and e["source"] == conv[-1]["source_id"] for e in g["evidence"])
    else:
        assert g["output_format"] == "cloudformation"
        assert g["questions"] and all(bp.pointer_get(g,q["path"]) is None for q in g["questions"] if q["blocking"])
        assert not any(k.startswith("native_") for k in r)
        check_conversation(r)
    patch = r["alignment"]["parent_blueprint_delta"]
    assert encode(jsonpatch.apply_patch(old, patch)) == encode(g)


def first(name, rows):
    original = parents(name)
    seeds, _ = verify_inputs()
    grants = rights(seeds)
    held = triage()["sources"]
    assert len(rows) == len(original) == len({r["parent_id"] for r in rows})
    for r in rows:
        parent = original[r["parent_id"]]
        sid = r["source"]
        assert grants[sid]["grant_matched"] and held[sid]["disposition"] == "hold_incomplete_screen"
        assert r["revision"] == 1 and r["origin"].startswith("agent_authored_synthetic")
        r.update(source_sha256=digest(seeds[sid]), parent_record_sha256=digest(parent),
                 parent_input_sha256=digest(parent["student"]), parent_gold_sha256=digest(parent["gold"]))
        r["alignment"]["parent_blueprint_delta"] = checked_delta(parent["gold"], r["gold"])
        validate_transition(parent, r)
    if name == "tfready":
        bind(rows, "g02_first", name)
        proof_check("g02_first", name, rows)
    seal_shard(name, rows, seeds, "g02_first")


def final(name, pin, repairs=None):
    rows, decisions = checked("g02_first", name, pin)
    original = parents(name)
    proof_check("g02_first", name, rows)
    repairs = repairs or {}
    assert set(repairs) <= set(decisions)
    changed = set()
    for r in rows:
        key = r["id"]
        parent = original[r["parent_id"]]
        if key in repairs:
            fix = repairs[key]
            assert fix["reason"].strip() and fix["patch"]
            assert all(op["op"] in ("add","remove","replace") and op["path"].startswith(
                ("/gold/", "/plan/", "/files/", "/alignment/")) for op in fix["patch"])
            jsonpatch.apply_patch(r, fix["patch"], in_place=True)
            r.update(revision=r["revision"]+1, revision_reason=fix["reason"])
            r["alignment"]["parent_blueprint_delta"] = checked_delta(parent["gold"], r["gold"])
            changed.add(r["source"])
        else:
            assert decisions[key]["verdict"] == "PASS"
        validate_transition(parent, r)
    if name == "tfready":
        if changed:
            bind([r for r in rows if r["source"] in changed], "g02_final", name)
        for p in (WORK/"g02_first"/(name+"-proofs")).glob("*.json"):
            if p.stem not in changed and (p.name != "profile.json" or not changed):
                put(WORK/"g02_final"/(name+"-proofs")/p.name, p.read_bytes())
        proof_check("g02_final", name, rows)
    seal_shard(name, rows, verify_inputs()[0], "g02_final")
