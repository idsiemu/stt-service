"""Entry point: `python -m app.workers` runs the worker loop until interrupted."""

from __future__ import annotations

import logging
import signal
import sys

from app.settings import get_settings
from app.workers.runner import run_forever


def main() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    def _shutdown(signum, frame):  # noqa: ARG001
        logging.getLogger(__name__).info("received signal %s, exiting", signum)
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    logging.getLogger(__name__).info(
        "worker starting; STT model preference=%s diarization=%s",
        settings.whisper_default_model,
        settings.diarization_mode,
    )
    run_forever()


if __name__ == "__main__":
    main()
