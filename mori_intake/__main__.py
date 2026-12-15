"""Entry point: python -m mori_intake

Starts the mori-intake service on MORI_INTAKE_PORT (default 8971).

v2.3.22: keys are loaded (``init_auth()``) BEFORE the bind is chosen, so the bind follows the mode. With no keys
(open mode) intake binds loopback, and refuses a non-loopback ``MORI_INTAKE_HOST`` unless
``MORI_OPEN_MODE_BIND_ANY=1``. With keys, ``MORI_INTAKE_HOST`` or ``0.0.0.0``, as before.
"""

from __future__ import annotations

import logging

import uvicorn

from mori_advisor.auth import init_auth
from mori_advisor.exposure import BindRefused, bind_host, listen_port

logger = logging.getLogger("mori_intake")


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    init_auth()
    try:
        host = bind_host("MORI_INTAKE_HOST")
    except BindRefused as exc:
        logger.critical("%s", exc)
        raise SystemExit(1) from exc
    uvicorn.run(
        "mori_intake.app:app",
        host=host,
        port=listen_port("intake"),
        log_level="info",
    )


if __name__ == "__main__":
    main()
