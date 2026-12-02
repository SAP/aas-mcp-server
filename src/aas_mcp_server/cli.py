# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

"""
Command-line interface for AAS MCP Server.

This module provides the main CLI entry point for running the AAS MCP server.
All configuration is loaded from a config.yaml file (required).

Config File Location:
- Default: /app/config/config.yaml
- Override: --config CLI flag or CONFIG_PATH environment variable

``aas-mcp-server healthcheck`` calls the /health (or /ready) endpoint of a
server running with an HTTP transport and exits 0 or 1, for Docker
healthchecks in an image without curl.
"""

import argparse
import os
import sys
import logging
import math
import urllib.error
import urllib.request

from .config import load_config, ConfigError
from .server import build_mcp_server
from .logging import configure_logging, uvicorn_log_config
from .constants import (
    DEFAULT_HEALTHCHECK_TIMEOUT,
    DEFAULT_MCP_HOST,
    DEFAULT_MCP_PORT,
    ENV_MCP_HOST,
    ENV_MCP_PORT,
    HEALTH_PATH,
    READY_PATH,
    WILDCARD_LOOPBACK_ADDRESSES,
)


# Environment variables
ENV_VAR_MCP_TRANSPORT = "MCP_TRANSPORT"
ENV_VAR_AAS_MCP_ENABLE_WRITES = "AAS_MCP_ENABLE_WRITES"
ENV_VAR_LOG_LEVEL = "LOG_LEVEL"
ENV_VAR_AAS_BASE_URL = "AAS_BASE_URL"

# Default values
DEFAULT_TRANSPORT = "stdio"
DEFAULT_LOG_LEVEL = "INFO"
ENABLE_WRITES_TRUE_VALUE = "1"

# CLI program info
CLI_PROGRAM_NAME = "aas-mcp-server"
HEALTHCHECK_COMMAND = "healthcheck"
CLI_DESCRIPTION = """AAS MCP Server - OpenAPI to MCP Bridge for Asset Administration Shell APIs

Requires a configuration file (config.yaml) that defines component specifications.
Default location: /app/config/config.yaml
Override with: --config flag or CONFIG_PATH environment variable

Health check of a running server (HTTP transports only):
  aas-mcp-server healthcheck [--ready]   (see: aas-mcp-server healthcheck --help)
"""
HEALTHCHECK_DESCRIPTION = """Check a running AAS MCP Server over HTTP and exit 0 (healthy) or 1.

Calls /health, or /ready with --ready, on MCP_HOST:MCP_PORT. Meant as a
Docker healthcheck for the http, sse and streamable-http transports; a server
on stdio has no endpoint to check.
"""


def healthcheck_url(host: str, port: int, path: str) -> str:
    """URL of a health endpoint; a wildcard bind address becomes loopback."""
    host = WILDCARD_LOOPBACK_ADDRESSES.get(host, host)
    if ":" in host:
        host = f"[{host}]"
    return f"http://{host}:{port}{path}"


def positive_seconds(value: str) -> float:
    """argparse type: a finite number of seconds greater than 0.

    The socket rejects a negative, NaN or infinite timeout with a traceback,
    and 0 makes it non-blocking, so the check would report a running server
    as unreachable.
    """
    try:
        seconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid number: {value!r}") from None
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError(
            f"must be a finite number greater than 0, got {value!r}"
        )
    return seconds


def run_healthcheck(argv: list[str]) -> int:
    """Run ``aas-mcp-server healthcheck``; return the exit code."""
    parser = argparse.ArgumentParser(
        prog=f"{CLI_PROGRAM_NAME} {HEALTHCHECK_COMMAND}",
        description=HEALTHCHECK_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--ready",
        action="store_true",
        help=f"Check {READY_PATH} (AAS backend ready) instead of {HEALTH_PATH}",
    )
    parser.add_argument(
        "--host",
        default=os.getenv(ENV_MCP_HOST, DEFAULT_MCP_HOST),
        help=f"Server host (default: MCP_HOST or {DEFAULT_MCP_HOST}; "
        "a wildcard address is checked on loopback)",
    )
    # A string default goes through type=int as well, so an invalid MCP_PORT
    # is a usage error instead of a traceback.
    parser.add_argument(
        "--port",
        type=int,
        default=os.getenv(ENV_MCP_PORT, str(DEFAULT_MCP_PORT)),
        help=f"Server port (default: MCP_PORT or {DEFAULT_MCP_PORT})",
    )
    parser.add_argument(
        "--timeout",
        type=positive_seconds,
        default=DEFAULT_HEALTHCHECK_TIMEOUT,
        help=f"Seconds to wait for the answer (default: {DEFAULT_HEALTHCHECK_TIMEOUT:g})",
    )
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # argparse exits 2 on a usage error, but Docker reserves exit code 2
        # for health commands: report it as unhealthy. --help still exits 0.
        return 1 if exc.code else 0

    url = healthcheck_url(
        args.host, args.port, READY_PATH if args.ready else HEALTH_PATH
    )
    # No proxy: the server is local, and HTTP_PROXY in the container must not
    # reroute the probe.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=args.timeout) as response:
            status = response.status
    except urllib.error.HTTPError as exc:
        status = exc.code
    except (urllib.error.URLError, OSError) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        print(
            f"unhealthy: {url}: {reason} "
            "(is the server running with an HTTP transport on this port?)",
            file=sys.stderr,
        )
        return 1

    if status == 200:
        print(f"healthy: {url}")
        return 0
    print(f"unhealthy: {url}: HTTP {status}", file=sys.stderr)
    return 1


def main() -> None:
    """
    Main entry point for the AAS MCP Server CLI.

    Loads configuration from config.yaml and starts the MCP server for the specified component.
    ``aas-mcp-server healthcheck`` runs the health check instead.
    """
    if sys.argv[1:2] == [HEALTHCHECK_COMMAND]:
        sys.exit(run_healthcheck(sys.argv[2:]))

    parser = argparse.ArgumentParser(
        prog=CLI_PROGRAM_NAME,
        description=CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    # Required arguments
    parser.add_argument(
        "--component",
        required=True,
        help="AAS component to serve (must be defined in config.yaml). "
        "Examples: aas-repo, submodel-repo, aas-registry, submodel-registry, "
        "concept-description-repo, aas-discovery",
    )

    parser.add_argument(
        "--base-url",
        help="Base URL for the component API (overrides config default). "
        "Can also be set via AAS_BASE_URL environment variable.",
    )

    # Optional arguments
    parser.add_argument(
        "--config",
        help="Path to configuration file (default: /app/config/config.yaml). "
        "Can also be set via CONFIG_PATH environment variable.",
    )

    parser.add_argument(
        "--transport",
        default=os.getenv(ENV_VAR_MCP_TRANSPORT, DEFAULT_TRANSPORT),
        choices=["stdio", "http", "sse", "streamable-http"],
        help="MCP transport protocol (default: stdio)",
    )

    parser.add_argument(
        "--host",
        default=os.getenv(ENV_MCP_HOST, DEFAULT_MCP_HOST),
        help=f"Host to bind HTTP/SSE server to (default: {DEFAULT_MCP_HOST})",
    )

    parser.add_argument(
        "--port",
        type=int,
        default=os.getenv(ENV_MCP_PORT, str(DEFAULT_MCP_PORT)),
        help=f"Port to bind HTTP/SSE server to (default: {DEFAULT_MCP_PORT})",
    )

    parser.add_argument(
        "--enable-writes",
        action="store_true",
        default=os.getenv(ENV_VAR_AAS_MCP_ENABLE_WRITES) == ENABLE_WRITES_TRUE_VALUE,
        help="Enable write operations (POST/PUT/PATCH/DELETE). "
        "Can also be set via AAS_MCP_ENABLE_WRITES=1",
    )

    parser.add_argument(
        "--log-level",
        default=os.getenv(ENV_VAR_LOG_LEVEL, DEFAULT_LOG_LEVEL),
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Logging level (default: INFO)",
    )

    args = parser.parse_args()

    # Setup logging
    log_format = configure_logging(args.log_level, args.transport)
    logger = logging.getLogger(__name__)

    # Load configuration
    try:
        config = load_config(args.config)
        logger.info(f"Loaded configuration from: {config.config_path}")
        logger.debug(f"Available components: {list(config.components.keys())}")
    except ConfigError as e:
        logger.error(f"Configuration error: {e}")
        sys.exit(1)

    # Get component configuration
    try:
        component_config = config.get_component(args.component)
        logger.info(f"Using component configuration: {component_config}")
    except ConfigError as e:
        logger.error(str(e))
        sys.exit(1)

    # Determine base URL (CLI arg > env var > required error)
    base_url = args.base_url or os.getenv(ENV_VAR_AAS_BASE_URL)
    if not base_url:
        logger.error(
            "Base URL is required. Provide via --base-url flag or "
            "AAS_BASE_URL environment variable."
        )
        sys.exit(1)

    logger.info(f"Component: {args.component}, Base URL: {base_url}")

    # Build MCP server
    try:
        mcp = build_mcp_server(
            component_config=component_config,
            base_url=base_url,
            enable_writes=args.enable_writes,
            log_level=args.log_level,
            transport=args.transport,
            host=args.host,
            port=args.port,
        )
    except ValueError as e:
        # Hard failure from security enforcement (e.g. OAUTH_AUDIENCE missing on
        # non-localhost deployment — see server.py for details)
        logger.error(f"Security configuration error: {e}")
        sys.exit(1)
    except Exception as e:
        logger.error(f"Failed to build MCP server: {e}", exc_info=True)
        sys.exit(1)

    # Prepare transport kwargs for HTTP/SSE transports
    transport_kwargs = {}
    if args.transport in ["http", "sse", "streamable-http"]:
        transport_kwargs["host"] = args.host
        transport_kwargs["port"] = args.port
        uvicorn_config = uvicorn_log_config(log_format)
        if uvicorn_config:
            transport_kwargs["uvicorn_config"] = uvicorn_config

    # Run the server
    logger.info(f"Starting MCP server with transport: {args.transport}")
    mcp.run(transport=args.transport, show_banner=False, **transport_kwargs)


if __name__ == "__main__":
    main()
