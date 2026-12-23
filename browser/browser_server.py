"""Lets python-worker.js call the Flask app without a web server."""

import os
from urllib.parse import urlsplit


def start(root: str, db_path: str):
    """Loads the app and returns a function that answers one request.

    `root` is the address the app lives under, for example https://host/demo/app-1a2b3c4d/.
    """
    # Set before the import, because app.py reads its settings when it loads.
    os.environ.update({"DB_PATH": db_path, "SHOW_DEMO_BANNER": "0"})
    from app import app

    # The test client keeps the session cookie, which a page made by a service worker can't set.
    client = app.test_client()
    prefix = urlsplit(root).path

    def handle(method: str, url: str, headers: dict, body: bytes):
        parts = urlsplit(url)
        response = client.open(
            "/" + parts.path.removeprefix(prefix),
            base_url=root,
            query_string=parts.query,
            method=method,
            headers=headers,
            data=bytes(body),
        )
        return response.status_code, list(response.headers), response.data

    return handle
