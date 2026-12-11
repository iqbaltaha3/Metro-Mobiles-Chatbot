"""Cloud persistence for sessions, tool memory and scheduled customer visits."""

import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from uuid import uuid4

import config


@lru_cache(maxsize=1)
def database():
    from google.cloud import firestore
    from gcp_credentials import credentials
    return firestore.Client(project=config.GCP_PROJECT, database=config.FIRESTORE_DATABASE, credentials=credentials())


def _commit(operations):
    for offset in range(0, len(operations), 400):
        batch = database().batch()
        for method, reference, value in operations[offset:offset + 400]:
            if method == "delete":
                batch.delete(reference)
            else:
                batch.set(reference, value)
        batch.commit()


def load_session(session_id):
    reference = database().collection("sessions").document(session_id)
    snapshot = reference.get()
    if not snapshot.exists:
        return {}
    metadata = snapshot.to_dict()
    generation = reference.collection("generations").document(metadata["generation"])
    state = json.loads(metadata.get("state_json", "{}"))
    state["messages"] = [json.loads(document.to_dict()["payload"])
                         for document in (generation.collection("messages").order_by("index").limit(metadata["message_count"]).stream() if metadata.get("message_count") else [])]
    state["tool_memory"] = {document.to_dict()["key"]: json.loads(document.to_dict()["payload"])
                            for document in generation.collection("tools").stream()}
    return state


def save_session(session_id, state):
    reference = database().collection("sessions").document(session_id)
    snapshot = reference.get()
    metadata = snapshot.to_dict() if snapshot.exists else {}
    if state is None:
        operations = []
        for generation in reference.collection("generations").list_documents():
            for name in ("messages", "tools"):
                operations.extend(("delete", doc.reference, None) for doc in generation.collection(name).stream())
            operations.append(("delete", generation, None))
        operations.append(("delete", reference, None))
        _commit(operations)
        return
    generation_id = metadata.get("generation", uuid4().hex)
    generation = reference.collection("generations").document(generation_id)
    messages = state.get("messages", [])
    previous_count = metadata.get("message_count", 0)
    if len(messages) < previous_count:
        raise ValueError("Conversation history cannot be truncated without resetting the session.")
    operations = [("set", generation, {"active": True})]
    for index in range(previous_count, len(messages)):
        operations.append(("set", generation.collection("messages").document(f"{index:09d}"),
                           {"index": index, "payload": json.dumps(messages[index], ensure_ascii=False)}))
    import hashlib
    for key, value in state.get("tool_memory", {}).items():
        operations.append(("set", generation.collection("tools").document(hashlib.sha256(key.encode()).hexdigest()),
                           {"key": key, "payload": json.dumps(value, ensure_ascii=False)}))
    _commit(operations)
    reference.set({"generation": generation_id, "message_count": len(messages),
                   "state_json": json.dumps({key: value for key, value in state.items() if key not in ("messages", "tool_memory")}, ensure_ascii=False),
                   "updated_at": datetime.now(timezone.utc)})


def save_customer(record):
    from google.api_core.exceptions import AlreadyExists
    reference = database().collection("customers").document(record["customer_id"])
    try:
        reference.create(record)
    except AlreadyExists:
        return reference.get().to_dict()
    return record


class SessionBusy(Exception):
    pass


@contextmanager
def session_lease(session_id):
    """Serialize a customer's requests even when Cloud Run scales to several instances."""
    from google.cloud import firestore
    owner = uuid4().hex
    reference = database().collection("session_leases").document(session_id)

    @firestore.transactional
    def acquire(transaction):
        snapshot = reference.get(transaction=transaction)
        previous = snapshot.to_dict() if snapshot.exists else {}
        now = datetime.now(timezone.utc)
        if previous.get("expires_at", now) > now:
            raise SessionBusy("A request is already running for this session.")
        transaction.set(reference, {"owner": owner, "expires_at": now + timedelta(seconds=config.SESSION_LEASE_SECONDS)})

    @firestore.transactional
    def release(transaction):
        snapshot = reference.get(transaction=transaction)
        if snapshot.exists and snapshot.to_dict().get("owner") == owner:
            transaction.delete(reference)

    acquire(database().transaction())
    try:
        yield
    finally:
        release(database().transaction())
