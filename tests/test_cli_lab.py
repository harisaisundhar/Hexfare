"""Compatibility entry points expose the same workspace and original authority."""

import asyncio
import json
from urllib.request import urlopen

from hexfare.cli import parser
from hexfare.core.events import Register, Ride
from hexfare.server.host import Host
from hexfare.server.viewer import viewer_server


def test_lab_arguments_preserve_existing_commands():
    arguments = parser().parse_args(
        ["lab", "--workspace", "elsewhere", "--open", "a", "--open", "b"]
    )
    assert arguments.workspace == "elsewhere" and arguments.open_paths == ["a", "b"]
    assert parser().parse_args(["serve", "--no-inspector"]).no_inspector
    assert parser().parse_args(["view", "failure"]).path == "failure"
    assert "Choose a task:" in parser().format_help()


def test_cli_viewer_inspects_its_actual_authority():
    async def exercise():
        host = Host()
        host.spawn(host.consume())
        await host.submit(Register("driver", 40.75, -73.98))
        await host.submit(Ride("ride", "rider", 40.75, -73.98))
        http = viewer_server(0, metrics_provider=host.metrics)
        base = f"http://127.0.0.1:{http.server_port}"

        def read(path):
            with urlopen(base + path, timeout=5) as response:
                return json.load(response)

        try:
            boot = await asyncio.to_thread(read, "/api/v1/bootstrap")
            assert boot["initial_session_id"] == host.run_id
            assert boot["sessions"][0]["stats"]["requests"] == 1
            requests = await asyncio.to_thread(read, f"/api/v1/sessions/{host.run_id}/requests")
            assert requests["items"][0]["request_id"] == "ride"
            session = await asyncio.to_thread(read, f"/api/v1/sessions/{host.run_id}")
            assert session["session"]["capabilities"]["restart"] is False
            with await asyncio.to_thread(urlopen, base + "/metrics", timeout=5) as response:
                assert b"hexfare_events_processed_total" in response.read()
        finally:
            http.shutdown()
            http.server_close()
            await host.close()

    asyncio.run(exercise())
