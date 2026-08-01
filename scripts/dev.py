"""Quick local preview, no Docker: `python3 scripts/dev.py` from the repository root.

Starts the worker (writing to ./data, which git ignores) and serves the app on
http://localhost:8000 with the worker's files at /data/v1/. The real basemap
needs deploy/build-data.sh; instead this serves a stand-in style that draws
greyscale OpenStreetMap raster tiles straight from tile.openstreetmap.org.
Fine for a look on your own machine, not for anything public (see the OSM
tile usage policy). Ctrl-C stops both.
"""

import http.server
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / 'data'
PUBLIC = DATA_DIR / 'public'
PORT = int(os.environ.get('PORT', '8000'))

STYLE = json.dumps({
    'version': 8,
    'sources': {'osm': {
        'type': 'raster',
        'tiles': ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],
        'tileSize': 256,
        'maxzoom': 19,
        'attribution': '© OpenStreetMap contributors',
    }},
    'layers': [
        {'id': 'bg', 'type': 'background', 'paint': {'background-color': '#000'}},
        {'id': 'osm', 'type': 'raster', 'source': 'osm',
         'paint': {'raster-saturation': -1, 'raster-brightness-max': 0.45, 'raster-contrast': 0.2}},
    ],
}).encode()


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def translate_path(self, path):
        path = path.split('?', 1)[0].split('#', 1)[0]
        if path.startswith('/data/'):
            return str(PUBLIC / path[len('/data/'):])
        return super().translate_path(path)

    def do_GET(self):
        if self.path.split('?', 1)[0] == '/basemap/style.json':
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(STYLE)))
            self.end_headers()
            self.wfile.write(STYLE)
            return
        super().do_GET()

    def end_headers(self):
        self.send_header('Cache-Control', 'no-cache')
        super().end_headers()

    def log_message(self, *args):
        pass


def _interrupt(*_):
    raise KeyboardInterrupt


def main():
    signal.signal(signal.SIGINT, _interrupt)
    signal.signal(signal.SIGTERM, _interrupt)
    env = {**os.environ, 'WALAOWAY_DATA_DIR': str(DATA_DIR)}
    worker = subprocess.Popen([sys.executable, '-m', 'worker'], cwd=ROOT, env=env)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    print(f'Walaoway on http://localhost:{PORT} (routes appear within a minute or two)')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        worker.terminate()
        worker.wait(timeout=30)


if __name__ == '__main__':
    main()
