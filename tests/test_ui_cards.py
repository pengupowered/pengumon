"""Card tests (tests/ui/cards/): every dashboard card drawn from its model's sample data, in every theme at four widths, on one
page with no live data. They find a card that throws, ignores its data, sticks out, runs text into text or leaves a chart
blank, in seconds; docs/testing.md, "Which kind of UI test". Run by scripts/test-ui.sh (also with --quick)."""

import os
import subprocess
import sys
import time
import urllib.request

from test_ui_smoke import PGBROWSER, ROOT, UI, free_port, node_env, pytestmark  # noqa: F401  (the same switch and needs)

RUN_TIMEOUT_S = 120  # about 20 s on an idle machine


def serve(tmp_path) -> tuple[subprocess.Popen, str]:
    """The test app, for the page, its styles and its modules: the cards get none of its data."""
    config = tmp_path / "config.yaml"
    config.write_text(
        'targets:\n  - {id: gw, name: Gateway, category: gateway, address: "127.0.0.1", enabled: true}\n'
        f'database: {{db_path: "{(tmp_path / "cards.db").as_posix()}"}}\n', encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PENGUMON_CONFIG": str(config), "PENGUMON_DATA": str(tmp_path / "data")}
    env.pop("PENGUMON_ACCESS_TOKEN", None)
    with open(tmp_path / "app.log", "w", encoding="utf-8") as log:
        for _ in range(3):  # (another run may take the free port first)
            port = free_port()
            app = subprocess.Popen([sys.executable, str(UI / "serve.py"), str(port)], env=env, cwd=tmp_path, stdout=log, stderr=log)
            deadline = time.monotonic() + 30
            while app.poll() is None and time.monotonic() < deadline:
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2).close()
                    return app, f"http://127.0.0.1:{port}"
                except OSError:
                    time.sleep(0.1)
            app.kill()
            app.wait()
    raise AssertionError("the test app did not start:\n" + (tmp_path / "app.log").read_text(encoding="utf-8")[-3000:])


def test_every_card_in_every_theme_and_width(tmp_path):
    app, base = serve(tmp_path)
    try:
        run = subprocess.run(["node", str(UI / "cards" / "run.mjs"), base], env=node_env({**os.environ, "PGBROWSER": PGBROWSER}),
                             capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
    finally:
        app.terminate()
        app.wait(timeout=20)
    assert run.returncode == 0, f"{run.stdout}\n{run.stderr[-6000:]}"
