"""Round-1 fix: GET /api/me/wandb says connected: false when the saved key cannot be decrypted
(for example a restore with a new CAIRN_SECRET_KEY), with the "enter it again" error."""

from __future__ import annotations

from cairn.api.wandb import UNREADABLE
from cairn.models import UserSecret
from cairn.secrets import encrypt


def test_unreadable_key_is_not_connected(client, login, make_user, db) -> None:
    ana = make_user("ana@example.org", "Ana")
    login(client, ana)
    meta = {"login": "ana", "entity": "team", "last4": "cdef", "checked_at": "2026-11-20T10:00:00"}
    # encrypted with another server key: this server cannot read it
    row = UserSecret(
        user_id=ana.id,
        kind="wandb",
        ciphertext=encrypt("wandb-key-0123456789abcdef", secret_key="an-old-server-key-1234567"),
        meta=meta,
    )
    db.add(row)
    db.commit()
    out = client.get("/api/me/wandb").json()
    assert out["connected"] is False, out
    assert out["error"] == UNREADABLE and "again" in out["error"]
    assert out["last4"] == "cdef" and out["login"] == "ana"  # which key it was
    # the test button gives the same advice
    t = client.post("/api/me/wandb/test")
    assert t.status_code >= 400 or t.json()["connected"] is False, t.text
    # a readable key is connected
    row.ciphertext = encrypt("wandb-key-0123456789abcdef")
    db.commit()
    out = client.get("/api/me/wandb").json()
    assert out["connected"] is True and out["error"] == "", out
