"""Start Cairn for the e2e checks: the normal app, with the per-IP/per-user HTTP rate limits off
(the checks register many users and projects from one IP). Agent write limits stay on.

    CAIRN_DATABASE_URL=... CAIRN_VAULT_DIR=... python serve_e2e.py --port 9012
"""

import argparse

import uvicorn

from cairn.app import create_app


def build():
    app = create_app()
    app.state.rate_limiter.enabled = False
    return app


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=9012)
    a = ap.parse_args()
    uvicorn.run(build(), host=a.host, port=a.port, log_level="info")
