"""Append-only, version-scoped SQLite ledger for local research use."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import hashlib
import hmac
import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

from .core import canonical, digest, source_digest, Anchor, resolve_anchor


class StaleHead(RuntimeError):
    pass


class AuthorizationError(RuntimeError):
    pass


class IntegrityError(RuntimeError):
    pass


SCHEMA_VERSION = 3
SCHEMA = """
CREATE TABLE course_heads(course_id TEXT PRIMARY KEY, head_version TEXT NOT NULL,
  revision INTEGER NOT NULL CHECK(revision>=0));
CREATE TABLE authorization_grants(authorization_id TEXT PRIMARY KEY, actor TEXT NOT NULL,
  course_id TEXT NOT NULL, scope TEXT NOT NULL, role TEXT NOT NULL,
  granted_by TEXT NOT NULL, expires_at INTEGER, revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked IN (0,1)),
  signature TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE snapshots(version_id TEXT PRIMARY KEY, course_id TEXT NOT NULL,
  parent_version TEXT, source_hash TEXT NOT NULL, catalogue_hash TEXT NOT NULL,
  payload TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(course_id,version_id), FOREIGN KEY(parent_version) REFERENCES snapshots(version_id));
CREATE TABLE evidence(evidence_id TEXT PRIMARY KEY, course_id TEXT NOT NULL,
  version_id TEXT NOT NULL, selection_version TEXT NOT NULL, fragment_id TEXT NOT NULL,
  resource_id TEXT NOT NULL, competency_id TEXT NOT NULL, source_hash TEXT NOT NULL,
  request_id TEXT NOT NULL, span_id TEXT NOT NULL, start_cp INTEGER NOT NULL CHECK(start_cp>=0),
  end_cp INTEGER NOT NULL CHECK(end_cp>start_cp), quote TEXT NOT NULL CHECK(length(trim(quote))>0),
  prefix TEXT NOT NULL, suffix TEXT NOT NULL,
  provenance TEXT NOT NULL CHECK(provenance IN ('MODEL_VISIBLE','REANCHORED_FROM_VISIBLE','LEGACY_UNKNOWN')),
  payload TEXT NOT NULL, FOREIGN KEY(version_id) REFERENCES snapshots(version_id));
CREATE TABLE decisions(event_id TEXT PRIMARY KEY, course_id TEXT NOT NULL,
  version_id TEXT NOT NULL, association_key TEXT NOT NULL, actor TEXT NOT NULL,
  action TEXT NOT NULL CHECK(action IN ('APPROVE','REJECT','REVOKE','RESTORE')),
  authorization_id TEXT NOT NULL, evidence_id TEXT, target_event_id TEXT,
  signature TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY(version_id) REFERENCES snapshots(version_id),
  FOREIGN KEY(evidence_id) REFERENCES evidence(evidence_id));
CREATE TABLE node_traces(trace_id TEXT PRIMARY KEY, course_id TEXT NOT NULL,
  version_id TEXT NOT NULL, node_id TEXT NOT NULL, node_key TEXT NOT NULL,
  value_hash TEXT NOT NULL, implementation_hash TEXT NOT NULL, config_hash TEXT NOT NULL,
  dependencies TEXT NOT NULL, action TEXT NOT NULL CHECK(action IN ('REUSE','RECOMPUTE','REBIND','REMOVE')),
  reason TEXT NOT NULL, duration_ns INTEGER NOT NULL CHECK(duration_ns>=0),
  request_ids TEXT NOT NULL, payload TEXT NOT NULL,
  FOREIGN KEY(version_id) REFERENCES snapshots(version_id), UNIQUE(version_id,node_id));
CREATE TABLE change_records(version_id TEXT PRIMARY KEY, course_id TEXT NOT NULL,
  parent_version TEXT, record_hash TEXT NOT NULL, payload TEXT NOT NULL,
  FOREIGN KEY(version_id) REFERENCES snapshots(version_id));
CREATE TABLE requests(request_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL,
  logical_job_id TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('RESERVED','SENT','SUCCEEDED','UNCERTAIN','FAILED')),
  request TEXT NOT NULL, response TEXT, error TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TEXT);
CREATE TABLE ledger(event_seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL,
  kind TEXT NOT NULL, actor TEXT NOT NULL, subject_id TEXT, payload TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX ix_evidence_current ON evidence(course_id,resource_id,fragment_id,version_id);
CREATE INDEX ix_decisions_association ON decisions(course_id,association_key,event_id);
CREATE TRIGGER immutable_snapshots_update BEFORE UPDATE ON snapshots
 BEGIN SELECT RAISE(ABORT,'snapshots are immutable'); END;
CREATE TRIGGER immutable_snapshots_delete BEFORE DELETE ON snapshots
 BEGIN SELECT RAISE(ABORT,'snapshots are append-only'); END;
CREATE TRIGGER immutable_evidence_update BEFORE UPDATE ON evidence
 BEGIN SELECT RAISE(ABORT,'evidence is immutable'); END;
CREATE TRIGGER immutable_evidence_delete BEFORE DELETE ON evidence
 BEGIN SELECT RAISE(ABORT,'evidence is append-only'); END;
CREATE TRIGGER immutable_decisions_update BEFORE UPDATE ON decisions
 BEGIN SELECT RAISE(ABORT,'decisions are immutable'); END;
CREATE TRIGGER immutable_decisions_delete BEFORE DELETE ON decisions
 BEGIN SELECT RAISE(ABORT,'decisions are append-only'); END;
CREATE TRIGGER immutable_change_records_update BEFORE UPDATE ON change_records
 BEGIN SELECT RAISE(ABORT,'change records are immutable'); END;
CREATE TRIGGER immutable_change_records_delete BEFORE DELETE ON change_records
 BEGIN SELECT RAISE(ABORT,'change records are append-only'); END;
"""


@contextmanager
def write_transaction(db: sqlite3.Connection, fault_hook=None, label: str = "transaction") -> Iterator[None]:
    """BEGIN IMMEDIATE with rollback for ordinary and BaseException failures."""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        if fault_hook:
            fault_hook(label + ".before_commit", 0)
        db.execute("COMMIT")
        if fault_hook:
            fault_hook(label + ".after_commit", 0)
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def _mac(key: bytes, payload: dict[str, Any]) -> str:
    return hmac.new(key, canonical(payload), hashlib.sha256).hexdigest()


def signed_grant_payload(authorization_id: str, actor: str, course_id: str,
                         scope: str, role: str, expires_at: int | None) -> dict[str, Any]:
    return {"authorization_id": authorization_id, "actor": actor,
            "course_id": course_id, "scope": scope, "role": role,
            "expires_at": expires_at}


def sign_grant(key: bytes, authorization_id: str, actor: str, course_id: str,
               scope: str, role: str, expires_at: int | None = None) -> str:
    return _mac(key, signed_grant_payload(authorization_id, actor, course_id,
                                          scope, role, expires_at))


def decision_signing_body(d: dict[str, Any]) -> dict[str, Any]:
    """Canonical fields an issuer must attest for an immutable review event."""
    names = ("event_id", "association_key", "action", "evidence_id",
             "target_event_id", "actor", "authorization_id", "scope")
    return {name: d.get(name) for name in names}


def sign_decision(key: bytes, decision: dict[str, Any]) -> str:
    return _mac(key, decision_signing_body(decision))


class Ledger:
    """SQLite ledger. Trust keys are supplied by the caller and never persisted."""

    def __init__(self, path: str | Path, *, trust_keys: dict[str, bytes] | None = None,
                 read_only: bool = False, fault_hook=None):
        self.path = str(path)
        self.read_only = read_only
        self.trust_keys = {k: bytes(v) for k, v in (trust_keys or {}).items()}
        self.fault_hook = fault_hook
        if read_only:
            uri = Path(self.path).resolve().as_uri() + "?mode=ro"
            self.db = sqlite3.connect(uri, uri=True, timeout=30, isolation_level=None)
        else:
            self.db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        if read_only:
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION:
                self.db.close()
                raise IntegrityError(f"unsupported schema version {version}; migration required")
        else:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=FULL")
            existing = self.db.execute("PRAGMA user_version").fetchone()[0]
            tables = self.db.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
            if existing == 2:
                # P456 v2 -> v3 is additive: existing immutable snapshots stay
                # byte-identical and are explicitly reported as uncertified.
                with write_transaction(self.db, label="schema_v2_to_v3"):
                    self.db.execute("CREATE TABLE change_records(version_id TEXT PRIMARY KEY, course_id TEXT NOT NULL, parent_version TEXT, record_hash TEXT NOT NULL, payload TEXT NOT NULL, FOREIGN KEY(version_id) REFERENCES snapshots(version_id))")
                    self.db.execute("CREATE TRIGGER immutable_change_records_update BEFORE UPDATE ON change_records BEGIN SELECT RAISE(ABORT,'change records are immutable'); END")
                    self.db.execute("CREATE TRIGGER immutable_change_records_delete BEFORE DELETE ON change_records BEGIN SELECT RAISE(ABORT,'change records are append-only'); END")
                    self.db.execute("PRAGMA user_version=3")
                existing = 3
            if existing not in (0, SCHEMA_VERSION) or (existing == 0 and tables):
                self.db.close()
                raise IntegrityError("legacy/unversioned database is read-only until explicit migration")
            if existing == 0:
                self.db.executescript(SCHEMA)
                self.db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        self._statement_count = 0

    def close(self):
        self.db.close()

    def _after_sql(self, label: str):
        self._statement_count += 1
        if self.fault_hook:
            self.fault_hook(label, self._statement_count)

    @staticmethod
    def grant_signature(key: bytes, authorization_id: str, actor: str,
                        course_id: str, scope: str, role: str,
                        expires_at: int | None = None) -> str:
        return sign_grant(key, authorization_id, actor, course_id, scope, role, expires_at)

    def grant(self, authorization_id: str, actor: str, course_id: str, scope: str,
              *, granted_by: str, role: str = "course_maintainer",
              expires_at: int | None = None, signature: str):
        if self.read_only:
            raise PermissionError("read-only ledger")
        if not all(type(x) is str and x.strip() for x in
                   (authorization_id, actor, course_id, scope, granted_by, role)):
            raise AuthorizationError("grant identity fields are required")
        if role not in {"administrator", "course_maintainer", "reviewer", "auditor"}:
            raise AuthorizationError("unknown role")
        if expires_at is not None and type(expires_at) is not int:
            raise AuthorizationError("grant expiry must be an integer Unix timestamp or null")
        key = self.trust_keys.get(granted_by)
        payload = signed_grant_payload(authorization_id, actor, course_id, scope, role, expires_at)
        if not key or not hmac.compare_digest(_mac(key, payload), signature):
            raise AuthorizationError("grant issuer is not trusted or signature is invalid")
        with write_transaction(self.db, self.fault_hook, "grant"):
            self.db.execute("INSERT INTO authorization_grants VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (authorization_id, actor, course_id, scope, role, granted_by,
                             expires_at, 0, signature, canonical(payload).decode()))
            self._event("AUTHORIZATION_GRANTED", granted_by, authorization_id,
                        {**payload, "signature": signature})
            self._after_sql("grant.commit")

    def revoke_grant(self, authorization_id: str, *, issuer: str, signature: str):
        row = self.db.execute("SELECT * FROM authorization_grants WHERE authorization_id=?",
                              (authorization_id,)).fetchone()
        if row is None:
            raise AuthorizationError("unknown grant")
        key = self.trust_keys.get(issuer)
        body = {"authorization_id": authorization_id, "course_id": row["course_id"],
                "issuer": issuer, "action": "REVOKE_GRANT"}
        if issuer != row["granted_by"] or not key or not hmac.compare_digest(_mac(key, body), signature):
            raise AuthorizationError("grant revocation signature invalid")
        with write_transaction(self.db, self.fault_hook, "grant_revoke"):
            self.db.execute("UPDATE authorization_grants SET revoked=1 WHERE authorization_id=?",
                            (authorization_id,))
            self._event("AUTHORIZATION_REVOKED", issuer, authorization_id, body)
            self._after_sql("grant_revoke.commit")

    def _check_grant(self, authorization_id: str, actor: str, course_id: str,
                     scope: str, allowed_roles: set[str] | None = None):
        row = self.db.execute("SELECT * FROM authorization_grants WHERE authorization_id=?",
                              (authorization_id,)).fetchone()
        if row is None or row["actor"] != actor or row["course_id"] != course_id or row["scope"] != scope:
            raise AuthorizationError("no actor/course/scope-matched grant")
        if row["revoked"] or (row["expires_at"] is not None and row["expires_at"] <= int(time.time())):
            raise AuthorizationError("grant is revoked or expired")
        if allowed_roles and row["role"] not in allowed_roles:
            raise AuthorizationError("grant role is not authorized for this action")
        issuer_key = self.trust_keys.get(row["granted_by"])
        payload = json.loads(row["payload"])
        if not issuer_key or not hmac.compare_digest(_mac(issuer_key, payload), row["signature"]):
            raise AuthorizationError("stored grant signature is invalid")
        return row

    def _validate_snapshot(self, payload: dict[str, Any], evidence: list[dict[str, Any]],
                           source_hash: str, course_id: str, catalogue_hash: str):
        if type(payload) is not dict or type(evidence) is not list:
            raise ValueError("snapshot and evidence must be typed objects/lists")
        if "parent_version" not in payload:
            raise ValueError("snapshot parent_version must be explicit, including initial null")
        allowed_top = {"source_texts", "catalogue_ids", "selections", "visible_spans",
                       "ontology", "tombstones", "parent_version", "source_representation_version",
                       "extractor_version", "profile_version", "node_traces", "request_ids",
                       "maintenance_state"}
        if set(payload) - allowed_top:
            raise ValueError("unknown snapshot fields at persistence boundary")
        if not isinstance(payload.get("source_texts", {}), dict):
            raise ValueError("source_texts must be an explicit mapping")
        if type(payload.get("catalogue_ids")) is not list or any(type(x) is not str or not x.strip() for x in payload["catalogue_ids"]):
            raise ValueError("catalogue_ids must be an explicit typed list")
        if len(payload["catalogue_ids"]) != len(set(payload["catalogue_ids"])):
            raise ValueError("duplicate catalogue ID")
        maintenance_state = payload.get("maintenance_state", {})
        if type(maintenance_state) is not dict or set(maintenance_state) - {
                "schema", "node_states", "support_groups", "review_subjects", "policy_epoch"}:
            raise ValueError("maintenance_state must use the versioned typed contract")
        if maintenance_state:
            if maintenance_state.get("schema") != "aareco-maintenance-state-v1":
                raise ValueError("unknown maintenance-state schema")
            if type(maintenance_state.get("policy_epoch")) is not str or not maintenance_state["policy_epoch"].strip():
                raise ValueError("maintenance policy epoch is required")
            nodes = maintenance_state.get("node_states")
            if type(nodes) is not dict:
                raise ValueError("node_states must be an explicit mapping")
            for node_id, node in nodes.items():
                if type(node_id) is not str or not node_id.strip() or type(node) is not dict or set(node) != {"key", "value", "value_hash"}:
                    raise ValueError("malformed persistent node state")
                if type(node["key"]) is not str or not node["key"].strip() or node["value_hash"] != digest(node["value"]):
                    raise ValueError("persistent node state hash mismatch")
            support_groups = maintenance_state.get("support_groups")
            if type(support_groups) is not dict or any(type(k) is not str or type(v) is not list for k, v in support_groups.items()):
                raise ValueError("support_groups must be an explicit mapping to lists")
            review_subjects = maintenance_state.get("review_subjects")
            if type(review_subjects) is not dict or any(type(k) is not str or type(v) is not str for k, v in review_subjects.items()):
                raise ValueError("review_subjects must map association keys to fingerprint strings")
        texts = payload.get("source_texts", {})
        selections = payload.get("selections", [])
        if type(selections) is not list:
            raise ValueError("selections must be an explicit list")
        by_fragment = {}
        for s in selections:
            required = {"course_id", "resource_id", "fragment_id", "fragment_version",
                        "source_hash", "catalogue_hash", "candidate_ids", "proposal_ids",
                        "selected_ids", "evidence_ids", "policy_version", "selection_version"}
            if type(s) is not dict or not required <= set(s):
                raise ValueError("selection is missing a required typed layer or identity")
            if set(s) - required - {"parent_version", "selection_version", "transition_reason"}:
                raise ValueError("unknown selection fields at persistence boundary")
            if any(type(s[k]) is not str or not s[k].strip() for k in
                   ("course_id", "resource_id", "fragment_id", "fragment_version",
                    "source_hash", "catalogue_hash", "policy_version")):
                raise ValueError("selection identity/version fields must be nonempty strings")
            if s["course_id"] != course_id or s["catalogue_hash"] != catalogue_hash:
                raise ValueError("selection course or catalogue identity mismatch")
            f = s["fragment_id"]
            if f in by_fragment:
                raise ValueError("duplicate fragment identity in selection snapshot")
            if f not in texts or type(texts[f]) is not str:
                raise ValueError("selection fragment has no trusted current source text")
            if s["source_hash"] != source_digest(texts[f]):
                raise ValueError("selection source hash does not match canonical source bytes")
            c, p, selected, eids = (s[k] for k in
                                      ("candidate_ids", "proposal_ids", "selected_ids", "evidence_ids"))
            for key, ids in (("candidate_ids", c), ("proposal_ids", p),
                             ("selected_ids", selected), ("evidence_ids", eids)):
                if type(ids) is not list or any(type(x) is not str or not x.strip() for x in ids):
                    raise ValueError(f"{key} must be an explicit list of nonempty string IDs")
                if len(ids) != len(set(ids)):
                    raise ValueError(f"duplicate ID in {key}")
            catalogue = set(payload["catalogue_ids"])
            if not set(p) <= set(c) or not set(selected) <= set(p):
                raise ValueError("selection layers violate filtered ⊆ proposal ⊆ candidate")
            if not set(c) <= catalogue:
                raise ValueError("candidate ID outside current catalogue")
            if s.get("parent_version") and s["parent_version"] != payload.get("parent_version"):
                raise ValueError("selection parent version mismatch")
            if s.get("transition_reason") not in {None, "INITIAL", "UNCHANGED_REUSE",
                                                    "AUTHORIZED_RESELECTION", "CATALOGUE_RESELECTION",
                                                    "SOURCE_DELETION", "MODEL_CHANGE"}:
                raise ValueError("invalid selection transition reason")
            expected_selection = digest({k: v for k, v in s.items()
                                         if k not in {"selection_version", "evidence_ids", "transition_reason"}})
            if s["selection_version"] != expected_selection:
                raise ValueError("selection version does not match immutable selection contract")
            by_fragment[f] = s

        traces = payload.get("node_traces", [])
        if type(traces) is not list:
            raise ValueError("node_traces must be an explicit list")
        trace_ids = set()
        for trace in traces:
            required_trace = {"trace_id", "node_id", "node_key", "value_hash", "implementation_hash",
                              "config_hash", "dependencies", "action", "reason", "duration_ns", "request_ids"}
            if type(trace) is not dict or not required_trace <= set(trace):
                raise ValueError("malformed durable computation trace")
            if trace["action"] not in {"REUSE", "RECOMPUTE", "REBIND", "REMOVE"}:
                raise ValueError("invalid computation trace action")
            if type(trace["duration_ns"]) is not int or trace["duration_ns"] < 0:
                raise ValueError("invalid computation trace duration")
            if trace["trace_id"] in trace_ids:
                raise ValueError("duplicate computation trace identity")
            trace_ids.add(trace["trace_id"])

        if "visible_spans" in payload and payload["visible_spans"] != []:
            raise ValueError("caller-supplied span maps are not trusted; spans are read from archived requests")
        seen_evidence = set()
        for ev in evidence:
            required = {"evidence_id", "course_id", "resource_id", "fragment_id", "competency_id",
                        "selection_version", "source_hash", "request_id", "span_id", "start", "end",
                        "quote", "provenance"}
            if type(ev) is not dict or not required <= set(ev):
                raise ValueError("evidence missing typed identity, visibility or anchor field")
            if set(ev) - required - {"prefix", "suffix"}:
                raise ValueError("unknown evidence fields at persistence boundary")
            if ev["evidence_id"] in seen_evidence:
                raise ValueError("duplicate evidence identity")
            seen_evidence.add(ev["evidence_id"])
            s = by_fragment.get(ev["fragment_id"])
            if s is None or ev["course_id"] != course_id or ev["resource_id"] != s["resource_id"]:
                raise ValueError("evidence crosses course/resource/fragment identity")
            if ev["competency_id"] not in s["selected_ids"]:
                raise ValueError("evidence competency is outside filtered selection")
            expected_selection = s["selection_version"]
            if ev["selection_version"] != expected_selection:
                raise ValueError("evidence selection version binding mismatch")
            if ev["evidence_id"] not in s["evidence_ids"]:
                raise ValueError("selection does not bind this evidence identity")
            if ev["source_hash"] != s["source_hash"]:
                raise ValueError("evidence source version is stale")
            if ev["provenance"] != "MODEL_VISIBLE":
                raise ValueError("new evidence must be tied to a model-visible request")
            src = texts[ev["fragment_id"]]
            a, b, q = ev["start"], ev["end"], ev["quote"]
            if type(a) is not int or type(b) is not int or type(q) is not str or not q.strip():
                raise ValueError("invalid evidence coordinate or quote type")
            if not 0 <= a < b <= len(src) or src[a:b] != q:
                raise ValueError("evidence quote/position mismatch")
            request_row = self.db.execute("SELECT state,request,response FROM requests WHERE request_id=?",
                                          (ev["request_id"],)).fetchone()
            if request_row is None or request_row["state"] != "SUCCEEDED" or not request_row["response"]:
                raise ValueError("evidence request is not a durably completed successful attempt")
            wire = json.loads(request_row["request"])
            response = json.loads(request_row["response"])
            required_wire = {"course_id", "resource_id", "fragment_id", "source_hash", "source_text",
                             "catalogue_hash", "candidate_ids", "visible_spans"}
            if not required_wire <= set(wire):
                raise ValueError("archived predictor wire lacks source/catalogue/candidate visibility fields")
            if (wire["course_id"] != course_id or wire["resource_id"] != ev["resource_id"]
                    or wire["fragment_id"] != ev["fragment_id"]
                    or wire["source_hash"] != s["source_hash"] or wire["source_text"] != src
                    or wire["catalogue_hash"] != s["catalogue_hash"]
                    or ev["competency_id"] not in wire["candidate_ids"]):
                raise ValueError("evidence does not match complete archived predictor inputs")
            visible_spans = wire["visible_spans"]
            if type(visible_spans) is not list:
                raise ValueError("archived wire visible_spans must be a list")
            matches = [v for v in visible_spans if type(v) is dict and
                       v.get("span_id") == ev["span_id"] and
                       type(v.get("start")) is int and type(v.get("end")) is int and
                       v["start"] <= a < b <= v["end"] and
                       type(v.get("quote")) is str and
                       wire["source_text"][v["start"]:v["end"]] == v["quote"] and
                       wire["source_text"][a:b] == q]
            if len(matches) != 1:
                raise ValueError("evidence span was not present in exact archived predictor wire")
            associations = response.get("associations") if type(response) is dict else None
            if type(associations) is not list or not any(
                    type(x) is dict and x.get("competency_id") == ev["competency_id"]
                    and ev["span_id"] in x.get("span_ids", []) for x in associations):
                raise ValueError("archived parsed response does not contain this competency/span prediction")
        # Empty arrays are valid. Every referenced ID must have one row.
        referenced = {eid for s in selections for eid in s["evidence_ids"]}
        if referenced != {e["evidence_id"] for e in evidence}:
            raise ValueError("orphan or missing selection evidence identity")

    def _event(self, kind: str, actor: str, subject: str | None, payload: dict[str, Any], event_id=None):
        self.db.execute("INSERT INTO ledger(event_id,kind,actor,subject_id,payload) VALUES(?,?,?,?,?)",
                        (event_id or str(uuid.uuid4()), kind, actor, subject, canonical(payload).decode()))
        self._after_sql(f"ledger.{kind}")

    def initialize(self, course_id: str, source_hash: str, catalogue_hash: str,
                   payload: dict, *, actor: str, authorization_id: str,
                   scope: str, evidence: list[dict] | None = None,
                   change_record: dict | None = None) -> str:
        evidence = [] if evidence is None else evidence
        if scope != f"course:{course_id}:initialize":
            raise AuthorizationError("initialization scope mismatch")
        payload = deepcopy(payload)
        if payload.get("parent_version") is not None:
            raise ValueError("initial snapshot parent must be null")
        payload["parent_version"] = None
        self._validate_snapshot(payload, evidence, source_hash, course_id, catalogue_hash)
        grant = self._check_grant(authorization_id, actor, course_id, scope,
                                  {"administrator", "course_maintainer"})
        version_payload = {"course_id": course_id, "source_hash": source_hash,
                           "catalogue_hash": catalogue_hash, "payload": payload, "parent": None,
                           "decisions": [], "evidence_ids": sorted(e["evidence_id"] for e in evidence)}
        version = digest(version_payload)
        with write_transaction(self.db, self.fault_hook, "initialize"):
            self._check_grant(authorization_id, actor, course_id, scope,
                              {"administrator", "course_maintainer"})
            if self.head(course_id) is not None:
                raise StaleHead("course already initialized")
            self.db.execute("INSERT INTO snapshots(version_id,course_id,parent_version,source_hash,catalogue_hash,payload) VALUES(?,?,?,?,?,?)",
                            (version, course_id, None, source_hash, catalogue_hash, canonical(payload).decode()))
            self._after_sql("initialize.snapshot")
            self._insert_traces(version, course_id, payload)
            self.db.execute("INSERT INTO course_heads(course_id,head_version,revision) VALUES(?,?,0)",
                            (course_id, version))
            self._after_sql("initialize.head")
            self._insert_evidence(version, course_id, evidence)
            self._insert_change_record(version, course_id, None, change_record)
            self._event("SNAPSHOT_CREATED", actor, version,
                        {"authorization_id": authorization_id, "scope": scope,
                         "grant_signature": grant["signature"]})
        return version

    def _insert_evidence(self, version: str, course_id: str, evidence: list[dict]):
        for ev in evidence:
            self.db.execute("""INSERT INTO evidence(evidence_id,course_id,version_id,selection_version,
              fragment_id,resource_id,competency_id,source_hash,request_id,span_id,start_cp,end_cp,
              quote,prefix,suffix,provenance,payload) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (ev["evidence_id"], course_id, version, ev["selection_version"], ev["fragment_id"],
               ev["resource_id"], ev["competency_id"], ev["source_hash"], ev["request_id"],
               ev["span_id"], ev["start"], ev["end"], ev["quote"], ev.get("prefix", ""),
               ev.get("suffix", ""), ev["provenance"], canonical(ev).decode()))
            self._after_sql("evidence.insert")

    def _insert_traces(self, version: str, course_id: str, payload: dict):
        for trace in payload.get("node_traces", []):
            self.db.execute("""INSERT INTO node_traces(trace_id,course_id,version_id,node_id,node_key,
              value_hash,implementation_hash,config_hash,dependencies,action,reason,duration_ns,request_ids,payload)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (trace["trace_id"], course_id, version, trace["node_id"], trace["node_key"],
               trace["value_hash"], trace["implementation_hash"], trace["config_hash"],
               canonical(trace["dependencies"]).decode(), trace["action"], trace["reason"],
               trace["duration_ns"], canonical(trace["request_ids"]).decode(), canonical(trace).decode()))
            self._after_sql("node_trace.insert")

    def _insert_change_record(self, version: str, course_id: str,
                              parent_version: str | None, record: dict | None):
        if record is None:
            return
        from .delta import bind_committed_version, verify_change_record
        if not verify_change_record(record):
            raise IntegrityError("change record hash is invalid")
        if record.get("scope") != f"course:{course_id}":
            raise IntegrityError("change record is not bound to committed scope/version")
        if record.get("parent_version") != parent_version:
            raise IntegrityError("change record parent does not match snapshot parent")
        record = bind_committed_version(record, version)
        self.db.execute("INSERT INTO change_records VALUES(?,?,?,?,?)",
                        (version, course_id, parent_version, record["record_hash"], canonical(record).decode()))
        self._after_sql("change_record.insert")

    def change_record(self, version_id: str):
        row = self.db.execute("SELECT * FROM change_records WHERE version_id=?", (version_id,)).fetchone()
        if row is None:
            return None
        from .delta import verify_change_record
        payload = json.loads(row["payload"])
        if not verify_change_record(payload) or payload["record_hash"] != row["record_hash"]:
            raise IntegrityError("stored change record failed independent hash validation")
        return payload

    def head(self, course_id: str):
        row = self.db.execute("SELECT head_version,revision FROM course_heads WHERE course_id=?",
                              (course_id,)).fetchone()
        return None if row is None else (row["head_version"], row["revision"])

    def reserve_request(self, request: dict, *, logical_job_id: str | None = None) -> tuple[str, bool]:
        if self.read_only:
            raise PermissionError("read-only ledger")
        reqhash = hashlib.sha256(canonical(request)).hexdigest()
        rid = str(uuid.uuid4())
        job = logical_job_id or rid
        with write_transaction(self.db, self.fault_hook, "request.reserve"):
            self.db.execute("INSERT INTO requests(request_id,request_hash,logical_job_id,state,request) VALUES(?,?,?,?,?)",
                            (rid, reqhash, job, "RESERVED", canonical(request).decode()))
            self._after_sql("request.reserve")
            self._event("REQUEST_RESERVED", "system", rid,
                        {"request_hash": reqhash, "logical_job_id": job})
        return rid, True

    def mark_request_sent(self, request_id: str):
        with write_transaction(self.db, self.fault_hook, "request.sent"):
            cur = self.db.execute("UPDATE requests SET state='SENT' WHERE request_id=? AND state='RESERVED'",
                                  (request_id,))
            if cur.rowcount != 1:
                raise StaleHead("request is not in RESERVED state")
            self._after_sql("request.sent")
            self._event("REQUEST_SENT", "system", request_id, {})

    def finish_request(self, request_id: str, response: dict | None, *,
                       error: str | None = None, uncertain: bool = False):
        state = "UNCERTAIN" if uncertain else "FAILED" if error else "SUCCEEDED"
        with write_transaction(self.db, self.fault_hook, "request.finish"):
            cur = self.db.execute("UPDATE requests SET state=?,response=?,error=?,completed_at=CURRENT_TIMESTAMP WHERE request_id=? AND state IN ('RESERVED','SENT')",
                                  (state, None if response is None else canonical(response).decode(),
                                   error, request_id))
            if cur.rowcount != 1:
                raise StaleHead("request cannot be completed from its current state")
            self._after_sql("request.finish")
            self._event("REQUEST_" + state, "system", request_id, {"error": error})

    def apply_version(self, course_id: str, expected_head: str, source_hash: str,
                      catalogue_hash: str, payload: dict, *, actor: str,
                      authorization_id: str, scope: str, decisions: list[dict] | None = None,
                      evidence: list[dict] | None = None,
                      change_record: dict | None = None) -> str:
        decisions = [] if decisions is None else decisions
        evidence = [] if evidence is None else evidence
        payload = deepcopy(payload)
        if payload.get("parent_version") not in (None, expected_head):
            raise ValueError("snapshot declares a parent other than the expected current head")
        payload["parent_version"] = expected_head
        if scope != f"course:{course_id}:maintain":
            raise AuthorizationError("maintenance scope mismatch")
        self._validate_snapshot(payload, evidence, source_hash, course_id, catalogue_hash)
        self._check_grant(authorization_id, actor, course_id, scope,
                          {"administrator", "course_maintainer", "reviewer"})
        version_payload = {"course_id": course_id, "source_hash": source_hash,
                           "catalogue_hash": catalogue_hash, "payload": payload,
                           "parent": expected_head, "decisions": decisions,
                           "evidence_ids": sorted(e["evidence_id"] for e in evidence)}
        version = digest(version_payload)
        with write_transaction(self.db, self.fault_hook, "apply"):
            self._check_grant(authorization_id, actor, course_id, scope,
                              {"administrator", "course_maintainer", "reviewer"})
            row = self.db.execute("SELECT head_version,revision FROM course_heads WHERE course_id=?",
                                  (course_id,)).fetchone()
            if row is None or row["head_version"] != expected_head:
                raise StaleHead("compare-and-swap head mismatch")
            self.db.execute("INSERT INTO snapshots(version_id,course_id,parent_version,source_hash,catalogue_hash,payload) VALUES(?,?,?,?,?,?)",
                            (version, course_id, expected_head, source_hash, catalogue_hash,
                             canonical(payload).decode()))
            self._after_sql("apply.snapshot")
            self._insert_traces(version, course_id, payload)
            self._insert_evidence(version, course_id, evidence)
            self._insert_change_record(version, course_id, expected_head, change_record)
            for decision in decisions:
                self._insert_decision(version, course_id, actor, authorization_id,
                                      scope, decision, evidence)
            cur = self.db.execute("UPDATE course_heads SET head_version=?,revision=revision+1 WHERE course_id=? AND head_version=?",
                                  (version, course_id, expected_head))
            if cur.rowcount != 1:
                raise StaleHead("compare-and-swap lost race")
            self._after_sql("apply.head")
            self._event("VERSION_COMMITTED", actor, version,
                        {"parent": expected_head, "authorization_id": authorization_id})
        return version

    def _insert_decision(self, version: str, course_id: str, actor: str,
                         authorization_id: str, scope: str, d: dict,
                         evidence: list[dict]):
        allowed = {"APPROVE", "REJECT", "REVOKE", "RESTORE"}
        if type(d) is not dict or d.get("action") not in allowed:
            raise ValueError("invalid decision action")
        if d.get("actor") != actor or d.get("authorization_id") != authorization_id or d.get("scope") != scope:
            raise AuthorizationError("decision actor/grant/scope binding mismatch")
        action = d["action"]
        self._check_grant(authorization_id, actor, course_id, scope,
                          {"administrator", "reviewer", "course_maintainer"})
        ev_id = d.get("evidence_id")
        event_id = d.get("event_id")
        assoc = d.get("association_key")
        if not isinstance(event_id, str) or not event_id.strip() or not isinstance(assoc, str) or ":" not in assoc:
            raise ValueError("decision event and association identifiers are required")
        fragment, competency = assoc.rsplit(":", 1)
        snap = self.db.execute("SELECT payload FROM snapshots WHERE version_id=?", (version,)).fetchone()
        if not snap:
            raise IntegrityError("decision version snapshot is missing")
        selections = {s["fragment_id"]: s for s in json.loads(snap["payload"]).get("selections", [])}
        selection = selections.get(fragment)
        if not selection or competency not in selection["candidate_ids"]:
            raise ValueError("decision must bind to a candidate association in this snapshot")
        if action == "APPROVE":
            matching = [e for e in evidence if e.get("evidence_id") == ev_id]
            if len(matching) != 1 or matching[0].get("fragment_id") != fragment or matching[0].get("competency_id") != competency:
                raise ValueError("approval requires exact evidence for this association in this version")
        elif action == "REJECT" and ev_id is not None:
            raise ValueError("rejection must not claim supporting evidence")
        target = d.get("target_event_id")
        if action in {"REVOKE", "RESTORE"}:
            if not isinstance(target, str) or not target.strip():
                raise ValueError("revocation/restoration must target a prior event")
            target_row = self.db.execute("SELECT association_key,action,target_event_id FROM decisions WHERE event_id=? AND course_id=?",
                                         (target, course_id)).fetchone()
            if not target_row or target_row["association_key"] != assoc:
                raise ValueError("lifecycle event target is missing or belongs to another association")
            if action == "REVOKE" and target_row["action"] not in {"APPROVE", "REJECT"}:
                raise ValueError("only an approval or rejection can be revoked")
            if action == "RESTORE" and target_row["action"] != "REVOKE":
                raise ValueError("restore must target a revocation event")
        body = decision_signing_body(d)
        signature = d.get("signature")
        issuer_key = self.trust_keys.get(self._check_grant(authorization_id, actor, course_id, scope)["granted_by"])
        if not issuer_key or not isinstance(signature, str) or not hmac.compare_digest(_mac(issuer_key, body), signature):
            raise AuthorizationError("decision event signature invalid")
        self.db.execute("INSERT INTO decisions(event_id,course_id,version_id,association_key,actor,action,authorization_id,evidence_id,target_event_id,signature,payload) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (event_id, course_id, version, d["association_key"], actor, action,
                         authorization_id, ev_id, d.get("target_event_id"), signature,
                         canonical(d).decode()))
        self._after_sql("decision.insert")
        self._event("DECISION_" + action, actor, d["association_key"],
                    {"version_id": version, "authorization_id": authorization_id}, event_id)

    def current_evidence(self, course_id: str, resource_id: str, fragment_id: str):
        """Read evidence from the current head in one SQLite read transaction."""
        if self.db.in_transaction:
            raise RuntimeError("current_evidence requires ownership of its read snapshot")
        self.db.execute("BEGIN")
        try:
            row = self.db.execute("""SELECT s.source_hash,s.catalogue_hash,s.payload,s.version_id FROM course_heads h
              JOIN snapshots s ON s.version_id=h.head_version AND s.course_id=h.course_id
              WHERE h.course_id=?""", (course_id,)).fetchone()
            if row is None:
                self.db.execute("COMMIT")
                return []
            all_rows = self.db.execute("""SELECT e.* FROM course_heads h
              JOIN snapshots s ON s.version_id=h.head_version AND s.course_id=h.course_id
              JOIN evidence e ON e.version_id=s.version_id AND e.course_id=s.course_id
              WHERE h.course_id=?
              ORDER BY e.evidence_id""", (course_id,)).fetchall()
            all_ev = [json.loads(r["payload"]) for r in all_rows]
            self._validate_snapshot(json.loads(row["payload"]), all_ev,
                                    row["source_hash"], course_id, row["catalogue_hash"])
            result = [dict(r) for r in all_rows
                      if r["resource_id"] == resource_id and r["fragment_id"] == fragment_id]
            self.db.execute("COMMIT")
            return result
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def history(self, course_id: str):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM snapshots WHERE course_id=? ORDER BY rowid", (course_id,))]

    def effective_projection(self, course_id: str):
        head = self.head(course_id)
        if head is None:
            return {"head": None, "by_fragment": {}, "reverse": {}}
        # A single read snapshot prevents mixed-head forward/reverse projections.
        self.db.execute("BEGIN")
        try:
            h = self.head(course_id)
            if h is None:
                self.db.execute("COMMIT")
                return {"head": None, "by_fragment": {}, "reverse": {}}
            ver = h[0]
            row = self.db.execute("SELECT source_hash,catalogue_hash,payload FROM snapshots WHERE version_id=? AND course_id=?",
                                  (ver, course_id)).fetchone()
            if row is None:
                raise IntegrityError("head points to missing snapshot")
            payload = json.loads(row["payload"])
            texts = payload.get("source_texts", {})
            selections = {s["fragment_id"]: s for s in payload.get("selections", [])}
            evidence_payloads = [json.loads(r[0]) for r in self.db.execute(
                "SELECT payload FROM evidence WHERE version_id=? AND course_id=? ORDER BY evidence_id",
                (ver, course_id))]
            self._validate_snapshot(payload, evidence_payloads, row["source_hash"],
                                    course_id, row["catalogue_hash"])
            evs = self.db.execute("SELECT * FROM evidence WHERE version_id=? AND course_id=?",
                                  (ver, course_id)).fetchall()
            valid = []
            for ev in evs:
                src = texts.get(ev["fragment_id"])
                if src is None or source_digest(src) != ev["source_hash"]:
                    raise IntegrityError(f"current evidence source hash mismatch: {ev['evidence_id']}")
                anchor = Anchor(ev["source_hash"], ev["start_cp"], ev["end_cp"],
                                ev["quote"], ev["prefix"], ev["suffix"])
                resolve_anchor(src, anchor, current_source_hash=ev["source_hash"])
                valid.append(ev)
            decisions = {}
            revoked = set()
            for d in self.db.execute("SELECT association_key,action,event_id,target_event_id FROM decisions WHERE course_id=? ORDER BY rowid",
                                     (course_id,)):
                if d["action"] == "REVOKE":
                    revoked.add(d["target_event_id"])
                elif d["action"] == "RESTORE":
                    revoke = self.db.execute("SELECT target_event_id FROM decisions WHERE event_id=? AND course_id=?",
                                             (d["target_event_id"], course_id)).fetchone()
                    if revoke:
                        revoked.discard(revoke["target_event_id"])
                else:
                    decisions[d["association_key"]] = (d["action"], d["event_id"])
            suggestions = {}
            tombstones = set(payload.get("tombstones", []))
            for fragment, selection in selections.items():
                if fragment in tombstones:
                    continue
                selected = set(selection["selected_ids"])
                ids = {ev["competency_id"] for ev in valid if ev["fragment_id"] == fragment
                       and ev["competency_id"] in selected}
                suggestions[fragment] = sorted(ids)
            by = {fragment: sorted(c for c in ids
                    if decisions.get(f"{fragment}:{c}", (None, None))[0] == "APPROVE"
                    and decisions[f"{fragment}:{c}"][1] not in revoked)
                  for fragment, ids in suggestions.items()}
            for mapping in (suggestions, by):
                for ids in mapping.values():
                    active = set(ids)
                    for parent, children in payload.get("ontology", {}).items():
                        if parent in active and active.intersection(children):
                            active.remove(parent)
                    ids[:] = sorted(active)
            reverse = {}
            for fragment, ids in sorted(by.items()):
                for competency in ids:
                    reverse.setdefault(competency, []).append(fragment)
            result = {"head": ver, "suggestions_by_fragment": suggestions,
                      "by_fragment": by,
                      "reverse": {k: sorted(v) for k, v in sorted(reverse.items())}}
            self.db.execute("COMMIT")
            return result
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def verify(self, version_id: str) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM snapshots WHERE version_id=?", (version_id,)).fetchone()
        if row is None:
            raise IntegrityError("snapshot not found")
        payload = json.loads(row["payload"])
        evidence = [dict(r) for r in self.db.execute("SELECT * FROM evidence WHERE version_id=?", (version_id,))]
        # Reconstruct service-level evidence objects from immutable JSON payload.
        evjson = [json.loads(x["payload"]) for x in evidence]
        self._validate_snapshot(payload, evjson, row["source_hash"], row["course_id"], row["catalogue_hash"])
        decisions = [json.loads(d[0]) for d in self.db.execute(
            "SELECT payload FROM decisions WHERE version_id=? ORDER BY rowid", (version_id,))]
        expected = digest({"course_id": row["course_id"], "source_hash": row["source_hash"],
                           "catalogue_hash": row["catalogue_hash"], "payload": payload,
                           "parent": row["parent_version"], "decisions": decisions,
                           "evidence_ids": sorted(e["evidence_id"] for e in evjson)})
        if expected != version_id:
            raise IntegrityError("snapshot manifest hash mismatch")
        if row["parent_version"] and not self.db.execute(
                "SELECT 1 FROM snapshots WHERE version_id=? AND course_id=?",
                (row["parent_version"], row["course_id"])).fetchone():
            raise IntegrityError("snapshot parent linkage invalid")
        current = self.head(row["course_id"])
        return {"version_id": version_id, "course_id": row["course_id"],
                "is_current": bool(current and current[0] == version_id),
                "evidence_checked": len(evidence),
                "change_record": "VERIFIED" if self.change_record(version_id) else "ABSENT_LEGACY",
                "status": "VERIFIED"}
