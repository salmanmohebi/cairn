"""Vault serializers of module L: none.

Share links are NOT in the project folder (SPEC-V2 S.5.10: "no shares/ folder"; "Permissions
never come from files"). Early v2 folders had `shares/<id>.md` files with the settings of each
link (target, expiry, revoked, password flag). Cairn read them back, so anyone who could edit the
folder (an editor in the in-app editor, Obsidian, a git pull) could turn a revoked link on again,
widen its target, or remove its password and expiry.

Now share links live only in the database, like invites and sessions. Cairn does not write
`shares/` any more, and it ignores an old `shares/` folder: the reader skips it
(`reader.RESERVED_DIRS`) and the Files API does not serve or save it. You may delete an old
`shares/` folder by hand.

This module stays so that `registry.SERIALIZER_MODULES` keeps its order; it registers nothing.
"""

from __future__ import annotations

LEGACY_FOLDER = "shares"
