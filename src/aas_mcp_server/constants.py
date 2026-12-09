# SPDX-FileCopyrightText: 2026 SAP SE or an SAP affiliate company and aas-mcp-server contributors
# SPDX-License-Identifier: Apache-2.0

"""
Shared constants for AAS MCP Server.

This module contains all constant values used across the codebase to avoid duplication.
"""

from types import MappingProxyType

# ============================================================================
# OpenAPI Spec Structure Keys
# ============================================================================
OPENAPI_KEY_PATHS = "paths"
OPENAPI_KEY_OPERATION_ID = "operationId"
OPENAPI_KEY_PARAMETERS = "parameters"
OPENAPI_KEY_NAME = "name"
OPENAPI_KEY_SCHEMA = "schema"
OPENAPI_KEY_MAXIMUM = "maximum"

# ============================================================================
# HTTP Methods
# ============================================================================
HTTP_METHOD_GET = "get"
HTTP_METHOD_POST = "post"
HTTP_METHOD_PUT = "put"
HTTP_METHOD_PATCH = "patch"
HTTP_METHOD_DELETE = "delete"
HTTP_METHOD_HEAD = "head"
HTTP_METHOD_OPTIONS = "options"
HTTP_METHOD_TRACE = "trace"

# All valid HTTP methods
VALID_HTTP_METHODS = {
    HTTP_METHOD_GET,
    HTTP_METHOD_POST,
    HTTP_METHOD_PUT,
    HTTP_METHOD_PATCH,
    HTTP_METHOD_DELETE,
    HTTP_METHOD_HEAD,
    HTTP_METHOD_OPTIONS,
    HTTP_METHOD_TRACE,
}

# Methods considered "write" operations
WRITE_METHODS = {
    HTTP_METHOD_POST,
    HTTP_METHOD_PUT,
    HTTP_METHOD_PATCH,
    HTTP_METHOD_DELETE,
}

# ============================================================================
# Parameter Names
# ============================================================================
PARAM_NAME_LIMIT = "limit"
PARAM_NAME_LIMIT_CAPITALIZED = "Limit"

# ============================================================================
# Default Values
# ============================================================================
DEFAULT_MAX_LIMIT = 100  # Maximum pagination limit
DEFAULT_LOG_LEVEL = "INFO"
LOG_FORMAT_TEXT = "text"
LOG_FORMAT_JSON = "json"
DEFAULT_LOG_FORMAT = LOG_FORMAT_TEXT
DEFAULT_CONFIG_PATH = "/app/config/config.yaml"

# ============================================================================
# Environment Variables
# ============================================================================
ENV_CONFIG_PATH = "CONFIG_PATH"
ENV_LOG_LEVEL = "LOG_LEVEL"
ENV_LOG_FORMAT = "LOG_FORMAT"
ENV_MCP_TRANSPORT = "MCP_TRANSPORT"
ENV_MCP_HOST = "MCP_HOST"
ENV_MCP_PORT = "MCP_PORT"
ENV_AAS_BASE_URL = "AAS_BASE_URL"
ENV_AAS_HTTP_TIMEOUT = "AAS_HTTP_TIMEOUT"
ENV_AAS_HTTP_HEADERS = "AAS_HTTP_HEADERS"
ENV_AAS_FORWARD_HEADERS = "AAS_FORWARD_HEADERS"
ENV_AAS_READY_CHECK_PATH = "AAS_READY_CHECK_PATH"
ENV_AAS_READY_CHECK_TIMEOUT = "AAS_READY_CHECK_TIMEOUT"

# Inbound HTTP header forwarding
# Keep these aligned with FastMCP's get_http_headers() exclusion set.
FASTMCP_EXCLUDED_HEADERS = frozenset(
    {
        "host",
        "content-length",
        "content-type",
        "connection",
        "transfer-encoding",
        "upgrade",
        "te",
        "keep-alive",
        "expect",
        "accept",
        "authorization",
        "cookie",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "mcp-session-id",
    }
)
FORWARDED_HEADER_DENYLIST = frozenset({"forwarded", "trailer", "x-real-ip"})
FORWARDED_HEADER_PROXY_PREFIX = "x-forwarded-"

# OAuth 2.1 configuration (for HTTP transports)
ENV_OAUTH_ISSUER_URL = "OAUTH_ISSUER_URL"
ENV_OAUTH_CLIENT_ID = "OAUTH_CLIENT_ID"
ENV_OAUTH_CLIENT_SECRET = "OAUTH_CLIENT_SECRET"
ENV_OAUTH_JWT_SIGNING_KEY = "OAUTH_JWT_SIGNING_KEY"
ENV_OAUTH_AUDIENCE = "OAUTH_AUDIENCE"
ENV_OAUTH_REQUIRED_SCOPES = "OAUTH_REQUIRED_SCOPES"
ENV_OAUTH_SERVER_BASE_URL = "OAUTH_SERVER_BASE_URL"
ENV_OAUTH_SESSION_STORE_URL = "OAUTH_SESSION_STORE_URL"
ENV_MCP_RATE_LIMIT_PER_MINUTE = "MCP_RATE_LIMIT_PER_MINUTE"
ENV_AAS_VALIDATE_OUTPUT = "AAS_VALIDATE_OUTPUT"
ENV_AUDIT_LOG_ENABLED = "AUDIT_LOG_ENABLED"

# Backend token strategy (for AAS API calls)
ENV_BACKEND_AUTH_STRATEGY = "BACKEND_AUTH_STRATEGY"
ENV_BACKEND_AUTH_AUDIENCE = "BACKEND_AUTH_AUDIENCE"
ENV_BACKEND_AUTH_SCOPE = "BACKEND_AUTH_SCOPE"
ENV_BACKEND_AUTH_TOKEN_ENDPOINT = "BACKEND_AUTH_TOKEN_ENDPOINT"
ENV_BACKEND_AUTH_CLIENT_ID = "BACKEND_AUTH_CLIENT_ID"
ENV_BACKEND_AUTH_CLIENT_SECRET = "BACKEND_AUTH_CLIENT_SECRET"

# Timeout for backend token acquisition HTTP requests (token endpoint calls).
# Applied to both ClientCredentialsStrategy and TokenExchangeStrategy.
# OIDC discovery uses the same value independently (see _config.py).
BACKEND_AUTH_HTTP_TIMEOUT = 5.0

# Strategy names
BACKEND_STRATEGY_FORWARD = "forward"
BACKEND_STRATEGY_TOKEN_EXCHANGE = "token_exchange"
BACKEND_STRATEGY_CLIENT_CREDENTIALS = "client_credentials"
BACKEND_STRATEGY_NONE = "none"
VALID_BACKEND_STRATEGIES = frozenset(
    {
        BACKEND_STRATEGY_FORWARD,
        BACKEND_STRATEGY_TOKEN_EXCHANGE,
        BACKEND_STRATEGY_CLIENT_CREDENTIALS,
        BACKEND_STRATEGY_NONE,
    }
)

# OAuth grant types
OAUTH_GRANT_TOKEN_EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"
OAUTH_GRANT_CLIENT_CREDENTIALS = "client_credentials"
OAUTH_TOKEN_TYPE_ACCESS_TOKEN = "urn:ietf:params:oauth:token-type:access_token"
OAUTH_SCOPE_OPENID = "openid"

# ============================================================================
# Server Configuration
# ============================================================================
SERVER_NAME_FORMAT = "AAS MCP Server ({component_name})"
# Bind address of the HTTP transports (MCP_HOST / MCP_PORT)
DEFAULT_MCP_HOST = "127.0.0.1"
DEFAULT_MCP_PORT = 8000
DEFAULT_HTTP_TIMEOUT = 30  # seconds
DEFAULT_HTTP_MAX_RETRIES = 2
MAX_HTTP_MAX_RETRIES = 10
ENV_AAS_HTTP_MAX_RETRIES = "AAS_HTTP_MAX_RETRIES"
DEFAULT_HTTP_RETRY_BUDGET_SECONDS = 30.0
ENV_AAS_HTTP_RETRY_BUDGET_SECONDS = "AAS_HTTP_RETRY_BUDGET_SECONDS"
DEFAULT_RATE_LIMIT_PER_MINUTE = 60
DEFAULT_VALIDATE_OUTPUT = True
DEFAULT_AUDIT_LOG_ENABLED = False
SECONDS_PER_MINUTE = 60

# OAuth / auth configuration
LOCALHOST_ADDRESSES = frozenset({"127.0.0.1", "::1", "localhost"})
# Wildcard bind addresses — not client-reachable and must not be advertised
# in OAuth resource metadata without an explicit OAUTH_SERVER_BASE_URL override.
# Each maps to the loopback address a local client (the healthcheck) uses instead.
WILDCARD_LOOPBACK_ADDRESSES = MappingProxyType({"0.0.0.0": "127.0.0.1", "::": "::1"})
WILDCARD_BIND_ADDRESSES = frozenset(WILDCARD_LOOPBACK_ADDRESSES)

# ============================================================================
# Health endpoints (HTTP transports only, see health.py)
# ============================================================================
HEALTH_PATH = "/health"
READY_PATH = "/ready"
HEALTH_PROBE_PATHS = frozenset({HEALTH_PATH, READY_PATH})
# Backend path the readiness check requests. Every AAS API service defines
# GET /description (Part 2); for a backend that doesn't serve it, such as
# SAP BNAC, AAS_READY_CHECK_PATH names another path (see health.py).
DEFAULT_READY_CHECK_PATH = "/description"
DEFAULT_READY_CHECK_TIMEOUT = 2.0  # seconds, keep below the probe's own timeout
# One backend request per this many seconds at most, however often probes come.
READY_CHECK_CACHE_SECONDS = 5.0
DEFAULT_HEALTHCHECK_TIMEOUT = 3.0  # seconds, for `aas-mcp-server healthcheck`

# ============================================================================
# OpenTelemetry Tracing (opt-in, see tracing.py)
# ============================================================================
# Standard OpenTelemetry environment variables
# (https://opentelemetry.io/docs/specs/otel/configuration/sdk-environment-variables/)
ENV_OTEL_SDK_DISABLED = "OTEL_SDK_DISABLED"
ENV_OTEL_TRACES_EXPORTER = "OTEL_TRACES_EXPORTER"
ENV_OTEL_EXPORTER_OTLP_ENDPOINT = "OTEL_EXPORTER_OTLP_ENDPOINT"
ENV_OTEL_EXPORTER_OTLP_TRACES_ENDPOINT = "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"
ENV_OTEL_EXPORTER_OTLP_PROTOCOL = "OTEL_EXPORTER_OTLP_PROTOCOL"
ENV_OTEL_EXPORTER_OTLP_TRACES_PROTOCOL = "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL"
ENV_OTEL_METRICS_EXPORTER = "OTEL_METRICS_EXPORTER"
ENV_OTEL_EXPORTER_OTLP_METRICS_ENDPOINT = "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT"
ENV_OTEL_EXPORTER_OTLP_METRICS_PROTOCOL = "OTEL_EXPORTER_OTLP_METRICS_PROTOCOL"

OTEL_PROTOCOL_HTTP_PROTOBUF = "http/protobuf"
OTEL_PROTOCOL_GRPC = "grpc"
OTEL_EXPORTER_OTLP = "otlp"

OTEL_INSTRUMENTATION_NAME = "aas_mcp_server"
DEFAULT_OTEL_SERVICE_NAME = "aas-mcp-server"
OTEL_SERVICE_NAME_ATTR = "service.name"
OTEL_UNKNOWN_SERVICE_PREFIX = "unknown_service"
OTEL_EXTRA_HINT = "pip install 'aas-mcp-server[otel]'"

# Lowest HTTP status recorded as an error on backend CLIENT spans
HTTP_ERROR_STATUS_MIN = 400

# OpenTelemetry metrics (opt-in, see metrics.py). The first two follow the
# OpenTelemetry semantic conventions; the last two are specific to this server.
METRIC_MCP_SERVER_OPERATION_DURATION = "mcp.server.operation.duration"
METRIC_HTTP_CLIENT_REQUEST_DURATION = "http.client.request.duration"
METRIC_BACKEND_TOKEN_CACHE_LOOKUPS = "aas_mcp.backend_token.cache.lookups"
METRIC_RATE_LIMIT_REJECTIONS = "aas_mcp.rate_limit.rejections"
# Bucket boundaries (seconds) recommended by the semantic conventions.
MCP_OPERATION_DURATION_BUCKETS = (
    0.01,
    0.02,
    0.05,
    0.1,
    0.2,
    0.5,
    1,
    2,
    5,
    10,
    30,
    60,
    120,
    300,
)
HTTP_CLIENT_DURATION_BUCKETS = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.075,
    0.1,
    0.25,
    0.5,
    0.75,
    1,
    2.5,
    5,
    7.5,
    10,
)

# ============================================================================
# Path and Filter Delimiters (for openapi_loader)
# ============================================================================
FILTER_DELIMITER = ":"
METHOD_SEPARATOR = ","
PATH_FILTER_SEPARATOR = ";"

# ============================================================================
# File Configuration
# ============================================================================
FILE_ENCODING = "utf-8"
OVERLAY_FILE_PATTERN = "{component_name}-overlay.yaml"

# ============================================================================
# Component Filter Environment Variables
# ============================================================================
COMPONENT_FILTER_ENV_VARS = {
    "aas-repo": "AAS_REPO_FILTER_PATHS",
    "submodel-repo": "SUBMODEL_REPO_FILTER_PATHS",
    "aas-registry": "AAS_REGISTRY_FILTER_PATHS",
    "submodel-registry": "SUBMODEL_REGISTRY_FILTER_PATHS",
    "concept-description-repo": "CONCEPT_DESCRIPTION_REPO_FILTER_PATHS",
    "aas-discovery": "AAS_DISCOVERY_FILTER_PATHS",
}
