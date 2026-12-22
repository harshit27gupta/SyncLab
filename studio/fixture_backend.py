"""Standalone synthetic checkout backend for the Studio workflow; loopback only."""

import argparse
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from network_acceptance import backend_handler, init_db, server


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=18779)
    a = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="synclab-fixture-") as tmp:
        db = pathlib.Path(tmp) / "orders.sqlite"
        init_db(db)
        with server(backend_handler(db, True), port=a.port):
            print(
                f"Synthetic backend: http://127.0.0.1:{a.port}; POST /test/reset clears only this temporary fixture",
                flush=True,
            )
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
