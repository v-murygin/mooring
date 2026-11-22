"""The real panel (`wm_panel.main`, both listeners) behind a test Cloudflare Access.

Run with the PANEL's interpreter, `PYTHONPATH=<repo>/panel`: the agent's venv has no
FastAPI. It makes a throwaway RSA key, makes `wm_panel.access` verify against it instead of
fetching Access's certs, writes one assertion signed with it to the file named by argv[1]
(0600), and then runs the panel exactly as the image does. The key lives only in this
process; the assertion expires in an hour.
"""
import json
import os
import sys
import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from wm_panel import access

KID = "it-key"


def main(assertion_file: str) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk["kid"] = KID
    real_configure = access.configure

    def configure(team_domain, audience, fetch_jwks=None):
        real_configure(team_domain, audience, lambda: {"keys": [jwk]})

    # `access.install` calls `configure` when `wm_panel.main` builds its app at import.
    access.configure = configure
    team = os.environ["WM_ACCESS_TEAM_DOMAIN"]
    now = int(time.time())
    assertion = jwt.encode(
        {"aud": os.environ["WM_ACCESS_AUD"], "iss": f"https://{team}", "iat": now,
         "exp": now + 3600},
        key, algorithm="RS256", headers={"kid": KID})
    fd = os.open(assertion_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(assertion)

    from wm_panel import main as panel_main

    panel_main.main()


if __name__ == "__main__":
    main(sys.argv[1])
