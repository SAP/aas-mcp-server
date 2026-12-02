# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

"""
Tests for cli module.

Tests command-line interface argument parsing and configuration.
"""

import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock, patch
import pytest

from aas_mcp_server.cli import (
    main,
    run_healthcheck,
    healthcheck_url,
    HEALTHCHECK_COMMAND,
    ENV_VAR_MCP_TRANSPORT,
    ENV_VAR_AAS_MCP_ENABLE_WRITES,
    ENV_VAR_LOG_LEVEL,
    ENV_VAR_AAS_BASE_URL,
    DEFAULT_TRANSPORT,
    DEFAULT_LOG_LEVEL,
    ENABLE_WRITES_TRUE_VALUE,
    CLI_PROGRAM_NAME,
)
from aas_mcp_server.constants import HEALTH_PATH, READY_PATH


class TestMain:
    """Tests for main CLI function."""

    @patch("aas_mcp_server.cli.build_mcp_server")
    @patch("aas_mcp_server.cli.load_config")
    @patch(
        "sys.argv",
        [
            "aas-mcp-server",
            "--component",
            "aas-repo",
            "--base-url",
            "http://localhost:8080",
        ],
    )
    def test_main_builds_server_with_config(self, mock_load_config, mock_build_server):
        """Test that main builds server using configuration from config file."""
        # Setup mocks
        mock_component_config = MagicMock()
        mock_component_config.component_name = "aas-repo"
        mock_config = MagicMock()
        mock_config.get_component.return_value = mock_component_config
        mock_config.config_path = "/app/config/config.yaml"
        mock_config.components = {"aas-repo": mock_component_config}
        mock_load_config.return_value = mock_config

        mock_mcp = MagicMock()
        mock_build_server.return_value = mock_mcp

        main()

        mock_build_server.assert_called_once()
        call_kwargs = mock_build_server.call_args.kwargs
        assert call_kwargs["component_config"] == mock_component_config
        assert call_kwargs["base_url"] == "http://localhost:8080"
        assert call_kwargs["enable_writes"] is False
        mock_mcp.run.assert_called_once()

    @patch("aas_mcp_server.cli.build_mcp_server")
    @patch("aas_mcp_server.cli.load_config")
    @patch(
        "sys.argv",
        [
            "aas-mcp-server",
            "--component",
            "aas-repo",
            "--base-url",
            "http://custom:9000",
        ],
    )
    def test_main_uses_custom_base_url_from_arg(
        self, mock_load_config, mock_build_server
    ):
        """Test that main uses custom base URL from command line."""
        mock_component_config = MagicMock()
        mock_config = MagicMock()
        mock_config.get_component.return_value = mock_component_config
        mock_config.config_path = "/app/config/config.yaml"
        mock_config.components = {"aas-repo": mock_component_config}
        mock_load_config.return_value = mock_config

        mock_mcp = MagicMock()
        mock_build_server.return_value = mock_mcp

        main()

        call_kwargs = mock_build_server.call_args.kwargs
        assert call_kwargs["base_url"] == "http://custom:9000"

    @patch("aas_mcp_server.cli.build_mcp_server")
    @patch("aas_mcp_server.cli.load_config")
    @patch.dict(os.environ, {ENV_VAR_AAS_BASE_URL: "http://env-server:8888"})
    @patch("sys.argv", ["aas-mcp-server", "--component", "aas-repo"])
    def test_main_uses_base_url_from_env(self, mock_load_config, mock_build_server):
        """Test that main uses base URL from environment variable."""
        mock_component_config = MagicMock()
        mock_config = MagicMock()
        mock_config.get_component.return_value = mock_component_config
        mock_config.config_path = "/app/config/config.yaml"
        mock_config.components = {"aas-repo": mock_component_config}
        mock_load_config.return_value = mock_config

        mock_mcp = MagicMock()
        mock_build_server.return_value = mock_mcp

        main()

        call_kwargs = mock_build_server.call_args.kwargs
        assert call_kwargs["base_url"] == "http://env-server:8888"

    @patch("aas_mcp_server.cli.build_mcp_server")
    @patch("aas_mcp_server.cli.load_config")
    @patch.dict(os.environ, {ENV_VAR_AAS_BASE_URL: "http://env-server:8888"})
    @patch(
        "sys.argv",
        [
            "aas-mcp-server",
            "--component",
            "aas-repo",
            "--base-url",
            "http://arg-server:7777",
        ],
    )
    def test_main_prioritizes_arg_over_env_for_base_url(
        self, mock_load_config, mock_build_server
    ):
        """Test that command line arg takes precedence over env var."""
        mock_component_config = MagicMock()
        mock_config = MagicMock()
        mock_config.get_component.return_value = mock_component_config
        mock_config.config_path = "/app/config/config.yaml"
        mock_config.components = {"aas-repo": mock_component_config}
        mock_load_config.return_value = mock_config

        mock_mcp = MagicMock()
        mock_build_server.return_value = mock_mcp

        main()

        call_kwargs = mock_build_server.call_args.kwargs
        assert call_kwargs["base_url"] == "http://arg-server:7777"

    @patch("aas_mcp_server.cli.build_mcp_server")
    @patch("aas_mcp_server.cli.load_config")
    @patch(
        "sys.argv",
        [
            "aas-mcp-server",
            "--component",
            "aas-repo",
            "--base-url",
            "http://localhost:8080",
            "--enable-writes",
        ],
    )
    def test_main_enables_writes_from_arg(self, mock_load_config, mock_build_server):
        """Test that main enables writes when flag is provided."""
        mock_component_config = MagicMock()
        mock_config = MagicMock()
        mock_config.get_component.return_value = mock_component_config
        mock_config.config_path = "/app/config/config.yaml"
        mock_config.components = {"aas-repo": mock_component_config}
        mock_load_config.return_value = mock_config

        mock_mcp = MagicMock()
        mock_build_server.return_value = mock_mcp

        main()

        call_kwargs = mock_build_server.call_args.kwargs
        assert call_kwargs["enable_writes"] is True

    @patch("aas_mcp_server.cli.build_mcp_server")
    @patch("aas_mcp_server.cli.load_config")
    @patch.dict(
        os.environ,
        {
            ENV_VAR_AAS_MCP_ENABLE_WRITES: ENABLE_WRITES_TRUE_VALUE,
            ENV_VAR_AAS_BASE_URL: "http://localhost:8080",
        },
    )
    @patch("sys.argv", ["aas-mcp-server", "--component", "aas-repo"])
    def test_main_enables_writes_from_env(self, mock_load_config, mock_build_server):
        """Test that main enables writes from environment variable."""
        mock_component_config = MagicMock()
        mock_config = MagicMock()
        mock_config.get_component.return_value = mock_component_config
        mock_config.config_path = "/app/config/config.yaml"
        mock_config.components = {"aas-repo": mock_component_config}
        mock_load_config.return_value = mock_config

        mock_mcp = MagicMock()
        mock_build_server.return_value = mock_mcp

        main()

        call_kwargs = mock_build_server.call_args.kwargs
        assert call_kwargs["enable_writes"] is True

    @patch("aas_mcp_server.cli.build_mcp_server")
    @patch("aas_mcp_server.cli.load_config")
    @patch.dict(
        os.environ,
        {
            ENV_VAR_AAS_MCP_ENABLE_WRITES: "0",
            ENV_VAR_AAS_BASE_URL: "http://localhost:8080",
        },
    )
    @patch("sys.argv", ["aas-mcp-server", "--component", "aas-repo"])
    def test_main_disables_writes_when_env_not_1(
        self, mock_load_config, mock_build_server
    ):
        """Test that writes are disabled when env var is not '1'."""
        mock_component_config = MagicMock()
        mock_config = MagicMock()
        mock_config.get_component.return_value = mock_component_config
        mock_config.config_path = "/app/config/config.yaml"
        mock_config.components = {"aas-repo": mock_component_config}
        mock_load_config.return_value = mock_config

        mock_mcp = MagicMock()
        mock_build_server.return_value = mock_mcp

        main()

        call_kwargs = mock_build_server.call_args.kwargs
        assert call_kwargs["enable_writes"] is False

    @patch("aas_mcp_server.cli.build_mcp_server")
    @patch("aas_mcp_server.cli.load_config")
    @patch(
        "sys.argv",
        [
            "aas-mcp-server",
            "--component",
            "aas-repo",
            "--base-url",
            "http://localhost:8080",
            "--log-level",
            "DEBUG",
        ],
    )
    def test_main_uses_custom_log_level_from_arg(
        self, mock_load_config, mock_build_server
    ):
        """Test that main uses custom log level from command line."""
        mock_component_config = MagicMock()
        mock_config = MagicMock()
        mock_config.get_component.return_value = mock_component_config
        mock_config.config_path = "/app/config/config.yaml"
        mock_config.components = {"aas-repo": mock_component_config}
        mock_load_config.return_value = mock_config

        mock_mcp = MagicMock()
        mock_build_server.return_value = mock_mcp

        main()

        call_kwargs = mock_build_server.call_args.kwargs
        assert call_kwargs["log_level"] == "DEBUG"

    @patch("aas_mcp_server.cli.build_mcp_server")
    @patch("aas_mcp_server.cli.load_config")
    @patch.dict(
        os.environ,
        {ENV_VAR_LOG_LEVEL: "WARNING", ENV_VAR_AAS_BASE_URL: "http://localhost:8080"},
    )
    @patch("sys.argv", ["aas-mcp-server", "--component", "aas-repo"])
    def test_main_uses_log_level_from_env(self, mock_load_config, mock_build_server):
        """Test that main uses log level from environment variable."""
        mock_component_config = MagicMock()
        mock_config = MagicMock()
        mock_config.get_component.return_value = mock_component_config
        mock_config.config_path = "/app/config/config.yaml"
        mock_config.components = {"aas-repo": mock_component_config}
        mock_load_config.return_value = mock_config

        mock_mcp = MagicMock()
        mock_build_server.return_value = mock_mcp

        main()

        call_kwargs = mock_build_server.call_args.kwargs
        assert call_kwargs["log_level"] == "WARNING"

    @patch("aas_mcp_server.cli.load_config")
    @patch("sys.argv", ["aas-mcp-server", "--component", "aas-repo"])
    def test_main_exits_when_base_url_missing(self, mock_load_config):
        """Test that main exits with error when base URL is not provided."""
        mock_component_config = MagicMock()
        mock_config = MagicMock()
        mock_config.get_component.return_value = mock_component_config
        mock_config.config_path = "/app/config/config.yaml"
        mock_config.components = {"aas-repo": mock_component_config}
        mock_load_config.return_value = mock_config

        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1


class TestConstants:
    """Tests for module constants."""

    def test_env_var_names_are_correct(self):
        """Test that environment variable names are correct."""
        assert ENV_VAR_MCP_TRANSPORT == "MCP_TRANSPORT"
        assert ENV_VAR_AAS_MCP_ENABLE_WRITES == "AAS_MCP_ENABLE_WRITES"
        assert ENV_VAR_LOG_LEVEL == "LOG_LEVEL"
        assert ENV_VAR_AAS_BASE_URL == "AAS_BASE_URL"

    def test_default_values_are_correct(self):
        """Test that default values are correct."""
        assert DEFAULT_TRANSPORT == "stdio"
        assert DEFAULT_LOG_LEVEL == "INFO"
        assert ENABLE_WRITES_TRUE_VALUE == "1"

    def test_cli_program_name_is_correct(self):
        """Test that CLI program name is correct."""
        assert CLI_PROGRAM_NAME == "aas-mcp-server"


class TestUvicornLogConfig:
    """LOG_FORMAT=json makes uvicorn leave logging to our root handler."""

    @staticmethod
    def _run_kwargs(transport: str, log_format: str) -> dict:
        mock_component_config = MagicMock()
        mock_component_config.component_name = "aas-repo"
        mock_config = MagicMock()
        mock_config.get_component.return_value = mock_component_config
        mock_config.components = {"aas-repo": mock_component_config}
        mock_mcp = MagicMock()
        argv = [
            "aas-mcp-server",
            "--component",
            "aas-repo",
            "--base-url",
            "http://localhost:8080",
            "--transport",
            transport,
        ]
        with (
            patch("sys.argv", argv),
            patch("aas_mcp_server.cli.load_config", return_value=mock_config),
            patch("aas_mcp_server.cli.build_mcp_server", return_value=mock_mcp),
            patch("aas_mcp_server.cli.configure_logging", return_value=log_format),
        ):
            main()
        return mock_mcp.run.call_args.kwargs

    @pytest.mark.parametrize("transport", ["http", "sse", "streamable-http"])
    def test_json_disables_uvicorn_log_config(self, transport):
        kwargs = self._run_kwargs(transport, "json")
        assert kwargs["uvicorn_config"] == {"log_config": None}

    def test_text_keeps_uvicorn_defaults(self):
        assert "uvicorn_config" not in self._run_kwargs("http", "text")

    def test_stdio_has_no_uvicorn(self):
        assert "uvicorn_config" not in self._run_kwargs("stdio", "json")


# ---------------------------------------------------------------------------
# aas-mcp-server healthcheck (issue #150)
# ---------------------------------------------------------------------------


class _ProbeHandler(BaseHTTPRequestHandler):
    """Answers like a running server: status per path, set on the server."""

    def do_GET(self):  # noqa: N802 — BaseHTTPRequestHandler naming
        self.server.paths_seen.append(self.path)  # type: ignore[attr-defined]
        time.sleep(self.server.delay)  # type: ignore[attr-defined]
        status = self.server.statuses.get(self.path, 404)  # type: ignore[attr-defined]
        self.send_response(status)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def probe_server():
    """A local HTTP server on a free port, standing in for the MCP server."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ProbeHandler)
    server.daemon_threads = True
    server.statuses = {HEALTH_PATH: 200, READY_PATH: 200}  # type: ignore[attr-defined]
    server.paths_seen = []  # type: ignore[attr-defined]
    server.delay = 0.0  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TestHealthcheck:
    """Tests for the healthcheck subcommand."""

    @staticmethod
    def _port(server) -> str:
        return str(server.server_address[1])

    def test_healthy_exits_0(self, probe_server, capsys):
        assert run_healthcheck(["--port", self._port(probe_server)]) == 0
        assert probe_server.paths_seen == [HEALTH_PATH]
        assert "healthy" in capsys.readouterr().out

    def test_ready_checks_ready_path(self, probe_server):
        assert run_healthcheck(["--ready", "--port", self._port(probe_server)]) == 0
        assert probe_server.paths_seen == [READY_PATH]

    def test_503_exits_1(self, probe_server, capsys):
        probe_server.statuses[READY_PATH] = 503
        assert run_healthcheck(["--ready", "--port", self._port(probe_server)]) == 1
        assert "HTTP 503" in capsys.readouterr().err

    def test_nothing_listening_exits_1(self, capsys):
        assert run_healthcheck(["--port", str(_free_port())]) == 1
        assert "HTTP transport" in capsys.readouterr().err

    def test_timeout_exits_1(self, probe_server):
        probe_server.delay = 1.0
        args = ["--port", self._port(probe_server), "--timeout", "0.2"]
        assert run_healthcheck(args) == 1

    def test_reads_host_and_port_from_env(self, probe_server):
        """In the container MCP_HOST is a wildcard address; the check uses loopback."""
        env = {"MCP_HOST": "0.0.0.0", "MCP_PORT": self._port(probe_server)}
        with patch.dict(os.environ, env):
            assert run_healthcheck([]) == 0

    def test_ignores_http_proxy(self, probe_server):
        """HTTP_PROXY in the container must not reroute the local probe."""
        env = {"HTTP_PROXY": "http://127.0.0.1:1", "http_proxy": "http://127.0.0.1:1"}
        with patch.dict(os.environ, env):
            assert run_healthcheck(["--port", self._port(probe_server)]) == 0

    @pytest.mark.parametrize(
        ("host", "expected"),
        [
            ("0.0.0.0", "http://127.0.0.1:8000/health"),
            ("::", "http://[::1]:8000/health"),
            ("127.0.0.1", "http://127.0.0.1:8000/health"),
            ("::1", "http://[::1]:8000/health"),
            ("mcp.internal", "http://mcp.internal:8000/health"),
        ],
    )
    def test_healthcheck_url(self, host, expected):
        assert healthcheck_url(host, 8000, HEALTH_PATH) == expected

    @pytest.mark.parametrize("port", ["abc", "", "80.5"])
    def test_invalid_mcp_port_exits_1_without_traceback(self, port, capsys):
        """A bad MCP_PORT is a usage error. It exits 1, not argparse's 2,
        which Docker reserves for health commands."""
        with patch.dict(os.environ, {"MCP_PORT": port}):
            assert run_healthcheck([]) == 1
        err = capsys.readouterr().err
        assert "--port: invalid int value" in err
        assert "Traceback" not in err

    @pytest.mark.parametrize("timeout", ["-1", "0", "nan", "inf", "1e400", "abc"])
    def test_invalid_timeout_exits_1_without_traceback(self, timeout, capsys):
        """A timeout that isn't a finite number above 0 is a usage error,
        exit 1 like a bad MCP_PORT. The socket would raise on -1, nan and
        inf, and turn non-blocking on 0."""
        assert run_healthcheck(["--timeout", timeout]) == 1
        err = capsys.readouterr().err
        assert "argument --timeout:" in err
        assert "Traceback" not in err

    def test_help_exits_0(self, capsys):
        assert run_healthcheck(["--help"]) == 0
        assert "MCP_PORT" in capsys.readouterr().out

    def test_main_dispatches_without_building_a_server(self, probe_server):
        argv = [
            CLI_PROGRAM_NAME,
            HEALTHCHECK_COMMAND,
            "--port",
            self._port(probe_server),
        ]
        with (
            patch("sys.argv", argv),
            patch("aas_mcp_server.cli.build_mcp_server") as mock_build,
            patch("aas_mcp_server.cli.load_config") as mock_load,
        ):
            with pytest.raises(SystemExit) as exc_info:
                main()
        assert exc_info.value.code == 0
        mock_build.assert_not_called()
        mock_load.assert_not_called()

    def test_main_exits_1_when_unhealthy(self):
        argv = [CLI_PROGRAM_NAME, HEALTHCHECK_COMMAND, "--port", str(_free_port())]
        with patch("sys.argv", argv), pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1
