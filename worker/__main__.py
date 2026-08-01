"""`python -m worker`, from the repository root.

Environment:
  WALAOWAY_CONFIG     the config file (default config/walaoway.json)
  WALAOWAY_DATA_DIR   where the database, raw files and timetables go (default data)
  WALAOWAY_LOG_LEVEL  DEBUG, INFO, WARNING (default INFO)
  WALAOWAY_HEARTBEAT_URL   called every 5 minutes, for an uptime monitor (optional)
  WALAOWAY_BACKUP_COMMAND  runs after each nightly backup (optional; worker/backup.py)

Run one worker per address. Anything else polling data.gov.my from the same
address (a second worker, the retired recorder) shares, and overspends, its
four requests a minute. deploy/compose.yaml runs exactly one.
"""

import logging
import os
import signal
import sys
import threading

from worker import config
from worker.run import Worker


def main():
    logging.basicConfig(
        level=os.environ.get('WALAOWAY_LOG_LEVEL', 'INFO').upper(),
        format='%(asctime)s %(levelname)s %(message)s',
    )

    try:
        cfg = config.load(os.environ.get('WALAOWAY_CONFIG', 'config/walaoway.json'))
    except config.ConfigError as err:
        logging.error('config: %s', err)
        return 2

    stop = threading.Event()
    for name in ('SIGTERM', 'SIGINT'):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: stop.set())

    Worker(cfg, os.environ.get('WALAOWAY_DATA_DIR', 'data'),
           heartbeat_url=os.environ.get('WALAOWAY_HEARTBEAT_URL', '').strip() or None).run(stop)
    return 0


if __name__ == '__main__':
    sys.exit(main())
