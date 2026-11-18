"""Module O4: the one Weights & Biases client (GraphQL at CAIRN_WANDB_API_URL).

Foundation stub. All W&B calls go through this module; tests mock it (httpx.MockTransport), no
network in tests. Per-user API keys are stored encrypted (cairn.secrets, models.UserSecret kind
"wandb").
"""

from __future__ import annotations
