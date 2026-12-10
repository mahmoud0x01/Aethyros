"""8.04 · principal-to-scope permissions, enforced in the service.

The owner ("local") may use every policy scope. Any other principal may use the default scope, and another scope only
while it holds a grant for it. A request naming a scope it may not use is refused as if the scope were unknown, and the
refusal is recorded. Grants and revocations are owner-only and recorded in an append-only audit."""
from psycopg.types.json import Jsonb

OWNER = "local"
DEFAULT_SCOPE = "default"


def audit(db, action, actor, scope=None, principal=None, detail=None):
    db.execute("INSERT INTO aethyros_access_audit(action, actor, scope, principal, detail) VALUES(%s,%s,%s,%s,%s)",
               (action, actor, scope, principal, Jsonb(detail or {})))


def may_use(db, principal, scope):
    if principal == OWNER or scope in (None, DEFAULT_SCOPE):
        return True
    return db.execute("SELECT 1 FROM aethyros_scope_grants WHERE scope=%s AND principal=%s", (scope, principal)).fetchone() is not None


def check(db, principal, scope, use):
    """True when allowed; otherwise records the refusal and returns False."""
    if may_use(db, principal, scope):
        return True
    audit(db, "refused", principal, scope, principal, {"use": use})
    return False


def scopes(db, principal):
    """The scopes a principal may name; None means every scope (the owner)."""
    if principal == OWNER:
        return None
    return {DEFAULT_SCOPE} | {r["scope"] for r in db.execute("SELECT scope FROM aethyros_scope_grants WHERE principal=%s", (principal,))}


def grant(db, actor, scope, principal, known):
    if principal == OWNER or principal not in known:
        raise ValueError("grants name a configured principal other than the owner")
    if scope == DEFAULT_SCOPE:
        raise ValueError("every principal already uses the default scope")
    added = db.execute("""INSERT INTO aethyros_scope_grants(scope, principal, granted_by) VALUES(%s,%s,%s)
                          ON CONFLICT DO NOTHING RETURNING scope""", (scope, principal, actor)).fetchone()
    audit(db, "grant", actor, scope, principal, {"changed": bool(added)})
    return {"scope": scope, "principal": principal, "granted": True, "changed": bool(added)}


def revoke(db, actor, scope, principal):
    removed = db.execute("DELETE FROM aethyros_scope_grants WHERE scope=%s AND principal=%s", (scope, principal)).rowcount
    audit(db, "revoke", actor, scope, principal, {"changed": bool(removed)})
    return {"scope": scope, "principal": principal, "granted": False, "changed": bool(removed)}


def listing(db):
    grants = db.execute("SELECT scope, principal, granted_by, granted_at FROM aethyros_scope_grants ORDER BY scope, principal").fetchall()
    trail = db.execute("SELECT action, actor, scope, principal, detail, at FROM aethyros_access_audit ORDER BY id DESC LIMIT 200").fetchall()
    return {"grants": grants, "audit": trail}
