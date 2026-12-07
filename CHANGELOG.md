# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.5.0](https://github.com/SAP/aas-mcp-server/compare/v0.4.0...v0.5.0) (2026-12-03)


### Features

* add health endpoints for the HTTP transports ([#151](https://github.com/SAP/aas-mcp-server/issues/151)) ([cdf785d](https://github.com/SAP/aas-mcp-server/commit/cdf785d247062de6670ab6c64bce91d20810f25f))

## [0.4.0](https://github.com/SAP/aas-mcp-server/compare/v0.3.0...v0.4.0) (2026-11-26)


### Features

* add opt-in OpenTelemetry metrics over OTLP ([#141](https://github.com/SAP/aas-mcp-server/issues/141)) ([47b5d18](https://github.com/SAP/aas-mcp-server/commit/47b5d18f42b6c4bf93212c9bc5b259525b1e3561))
* add opt-in OpenTelemetry tracing for tool calls and backend requests ([#137](https://github.com/SAP/aas-mcp-server/issues/137)) ([f36c8ea](https://github.com/SAP/aas-mcp-server/commit/f36c8ea8f23025d14e7438969d6d9369a3ef44dd))
* add opt-in structured audit logging for tool calls ([#136](https://github.com/SAP/aas-mcp-server/issues/136)) ([4f0d86e](https://github.com/SAP/aas-mcp-server/commit/4f0d86e89d6d5f6f9abdac924e29c9bc577a4e45))
* add trace_id/span_id to log records and an optional JSON log format ([#140](https://github.com/SAP/aas-mcp-server/issues/140)) ([557ae8d](https://github.com/SAP/aas-mcp-server/commit/557ae8d44efab14a0f73c7ca9e37b06b466c6711))
* fill audit trace_id from the active OpenTelemetry span ([#139](https://github.com/SAP/aas-mcp-server/issues/139)) ([1fc1cda](https://github.com/SAP/aas-mcp-server/commit/1fc1cda20c3db2c80da2a6cc87c7703d9fe7030b))


### Bug Fixes

* **deps:** update dependency py-key-value-aio to &gt;=0.5.0,&lt;0.6.0 ([#131](https://github.com/SAP/aas-mcp-server/issues/131)) ([fcd5272](https://github.com/SAP/aas-mcp-server/commit/fcd5272e5ab6621ce55469d37f14d072c82382b5))

## [0.3.0](https://github.com/SAP/aas-mcp-server/compare/v0.2.0...v0.3.0) (2026-11-09)


### Features

* add aas-discovery as a supported component ([#113](https://github.com/SAP/aas-mcp-server/issues/113)) ([6a92a22](https://github.com/SAP/aas-mcp-server/commit/6a92a221b020fafa19669b9bd4667fd47d72a64c)), closes [#44](https://github.com/SAP/aas-mcp-server/issues/44)
* add concept-description-repo as a supported component ([#106](https://github.com/SAP/aas-mcp-server/issues/106)) ([0c593ca](https://github.com/SAP/aas-mcp-server/commit/0c593ca307fb5b89628ad269ba205c31c4dc2d53)), closes [#43](https://github.com/SAP/aas-mcp-server/issues/43)
* add configurable outbound headers ([d623b28](https://github.com/SAP/aas-mcp-server/commit/d623b2899fc46385a3bb063551e6c347ae0ccb30))
* add configurable outbound headers ([147174b](https://github.com/SAP/aas-mcp-server/commit/147174b0a9b36b9a016e9dcf5cb8f8d4017318ed))
* forward allowlisted inbound headers ([#103](https://github.com/SAP/aas-mcp-server/issues/103)) ([57d217e](https://github.com/SAP/aas-mcp-server/commit/57d217ef420fd15b2bd2b5f7222c1661b6676213))
* make MCP output validation configurable ([8e86fbc](https://github.com/SAP/aas-mcp-server/commit/8e86fbcfb4c6e927967b7c2ba8c158d028339324))
* make MCP output validation configurable ([71805e3](https://github.com/SAP/aas-mcp-server/commit/71805e333707203b6cd21184a52a500649e83811))


### Bug Fixes

* **config:** quote allowlist paths so config.yaml.template parses ([#110](https://github.com/SAP/aas-mcp-server/issues/110)) ([b3337b6](https://github.com/SAP/aas-mcp-server/commit/b3337b6abc5161955bdb249356c1682c4fdd18d2))
* **curation:** warn when curation leaves no tools ([#108](https://github.com/SAP/aas-mcp-server/issues/108)) ([bb6a245](https://github.com/SAP/aas-mcp-server/commit/bb6a245c1c506b29bd2de089886aab2bfc9eb6de))
* **deps:** drop the Python 3.15 lock cap now that beartype 0.23 is released ([0b0c31c](https://github.com/SAP/aas-mcp-server/commit/0b0c31c03183b84596a0f5d6e6c95765969af337))
* **deps:** upgrade to mcp 2 and fastmcp 4, migrate HTTP client to httpx2 ([776f39a](https://github.com/SAP/aas-mcp-server/commit/776f39a74fc33a9b5f6edd596874a017f32986c2))
* **deps:** upgrade to mcp 2 and fastmcp 4, migrate HTTP client to httpx2 ([01c7750](https://github.com/SAP/aas-mcp-server/commit/01c775043c270110e19f0dcb1f740990340a5e2d))
* tighten header value regex to reject all C0 controls and DEL ([f7b1d59](https://github.com/SAP/aas-mcp-server/commit/f7b1d59454620878744214d686e820ad7fdf675e))
* use the official IDTA OpenAPI specs for setup and integration tests ([#112](https://github.com/SAP/aas-mcp-server/issues/112)) ([238495a](https://github.com/SAP/aas-mcp-server/commit/238495a510c6bcb685b114c34b801186a15fad42))


### Documentation

* **server:** name both stateful token strategies in the lifespan comment ([5391624](https://github.com/SAP/aas-mcp-server/commit/53916245839619664df42cdbb9ae42e8e3ebfbe6))

## [0.2.0](https://github.com/SAP/aas-mcp-server/compare/v0.1.0...v0.2.0) (2026-10-09)


### Features

* **auth:** define "openid" scope constant and update usage in OIDCProxy ([39fe1d8](https://github.com/SAP/aas-mcp-server/commit/39fe1d8ebcd86c5ae082bf35cd43785fc8b774a7))
* **auth:** define "openid" scope constant and update usage in OIDCProxy ([c736d08](https://github.com/SAP/aas-mcp-server/commit/c736d084134f8a7b6900a32553ede7680e2ce1f7))
* **auth:** register "openid" as a valid scope in OIDCProxy for DCR compliance ([7bdfb86](https://github.com/SAP/aas-mcp-server/commit/7bdfb862f644f498ad111684d6b9a04d5a487e93))


### Bug Fixes

* **#83:** preserve path-item-level `parameters` during curation ([498f873](https://github.com/SAP/aas-mcp-server/commit/498f873c35bf45de1e5bbd42f7ee227bea295b42))
* **backend-auth:** keep query, fragment and userinfo out of endpoint logs ([ce169a5](https://github.com/SAP/aas-mcp-server/commit/ce169a5014d799e7446c694ee1828b750b251748))
* **backend-auth:** keep query, fragment and userinfo out of endpoint logs ([f597931](https://github.com/SAP/aas-mcp-server/commit/f597931e8887b918d736ed88bb1ee071f817ec06)), closes [#42](https://github.com/SAP/aas-mcp-server/issues/42)
* **curation:** cap shared `limit` parameter at path-item level ([110fbf0](https://github.com/SAP/aas-mcp-server/commit/110fbf055b0c003dca0833bcd5d5dc8852a9ccec))
* **curation:** make `_cap_limit_in_parameter_list` match its documented defensive contract ([5808a22](https://github.com/SAP/aas-mcp-server/commit/5808a22ab8ce28a9c62c51f6a144cd9129e85ace))
* **curation:** preserve path-item-level `parameters` during curation ([0bbb4a6](https://github.com/SAP/aas-mcp-server/commit/0bbb4a65b9b4ddccedc7784ad8ec1fcbbe293f4d)), closes [#83](https://github.com/SAP/aas-mcp-server/issues/83)
* **integ-tests:** complete MCP handshake and hold stdin open ([466b595](https://github.com/SAP/aas-mcp-server/commit/466b595eb8fe7de7317f3b28841dacb1301bac2b))


### Documentation

* **changelog:** rewrite v0.1.0 with real substance, remove duplicate sections ([601491a](https://github.com/SAP/aas-mcp-server/commit/601491a026540a57a0aa7211c9efe8a5d436bcb8))
* **changelog:** rewrite v0.1.0 with real substance, remove duplicate sections ([7031f48](https://github.com/SAP/aas-mcp-server/commit/7031f481fa3fd7188cd41ee0de9c79a306de7ce8))
* Updates docs related to the usage of published docker images ([0e8d03e](https://github.com/SAP/aas-mcp-server/commit/0e8d03e7a4aa01262fc2c96b01de7b388392c45d))

## [Unreleased]

### Added

- Per-subject in-memory token caching in `TokenExchangeStrategy`: exchanged tokens are reused across backend requests for the same upstream user until near expiry, eliminating the per-request IdP round-trip. Concurrent requests for the same subject coalesce into a single exchange. Cache keys are the SHA-256 digest of the upstream token, so a rotated upstream token correctly forces re-exchange and different users never share a cache entry. ([#40](https://github.com/SAP/aas-mcp-server/issues/40))

### Changed

- Internal refactor: `ClientCredentialsStrategy` and `TokenExchangeStrategy` now share a common private `_KeyedTokenCache` helper (LRU-bounded, per-key coalescing lock, monotonic-clock expiry with `EXPIRY_BUFFER_SECONDS` buffer). No public API or configuration change. `ClientCredentialsStrategy`'s externally observable caching behaviour is unchanged.

## [0.1.0](https://github.com/SAP/aas-mcp-server/releases/tag/v0.1.0) (2026-07-29)

First public release of `aas-mcp-server` — an OpenAPI-to-MCP bridge that exposes Asset Administration Shell (AAS) APIs as Model Context Protocol tools so LLM agents can interact with any AAS-compliant backend.

### Added

**AAS + MCP core**
- OpenAPI-to-MCP bridge for AAS (Asset Administration Shell) API services
- Support for four AAS component types: `aas-repo`, `submodel-repo`, `aas-registry`, `submodel-registry`
- Configurable tool allowlist with wildcard support (`[get, "*"]`, `["*", /path]`, `["*", "*"]`)
- Operation ID aliasing for better LLM tool naming
- Schema flattening for IDTA AAS `allOf` / `$ref` inheritance chains (with cycle handling)
- Pagination limit enforcement (max 100 items per request)
- Optional OpenAPI overlay support for customizing operation descriptions
- Docker image with `stdio` transport as default
- Support for `stdio`, `http`, `sse`, and `streamable-http` MCP transports

**Authentication & authorization**
- OAuth 2.1 + PKCE inbound authorization for HTTP transports via FastMCP's `OIDCProxy`
- Bearer-token forwarding: validated inbound token forwarded to the AAS backend per-request via a custom `httpx.Auth` (`BearerTokenAuth`)
- RFC 9728 protected-resource metadata endpoint (`/.well-known/oauth-protected-resource/mcp`) for MCP client discovery
- `OAUTH_SERVER_BASE_URL` env var to correctly advertise the public server URL in protected-resource metadata
- JWKS well-known path support with `OAUTH_JWKS_URI` override for non-standard providers
- Startup warnings for missing `OAUTH_AUDIENCE` (token passthrough risk) and plain HTTP with OAuth enabled

**Hardening**
- Rate-limiting middleware (default 60 req/min, configurable via `MCP_RATE_LIMIT_PER_MINUTE`)
- SSRF protection: `AAS_BASE_URL` validated at startup to reject private IP ranges and non-HTTP schemes
- Non-root Docker container user (`appuser`, UID 1000)
- `mask_error_details=True` to prevent internal error leakage to MCP clients
- `SECURITY.md` with vulnerability reporting process and security design documentation

**Release infrastructure**
- Manual `workflow_dispatch` release flow driven by `release-please` (opens Release PR → merge → tag + GitHub Release) ([feb0baa](https://github.com/SAP/aas-mcp-server/commit/feb0baa3c9662947638e027886c8b18879a1ed6d))
- Multi-arch (`linux/amd64`, `linux/arm64`) GHCR publish with SBOM (`sbom.spdx.json`) and build-provenance attestation ([f9b8853](https://github.com/SAP/aas-mcp-server/commit/f9b885306cd92c9f3ba419b184618ad6c674272a))
- PyPI publishing via OIDC Trusted Publishing (SAP central account, no stored token) ([9c7ff14](https://github.com/SAP/aas-mcp-server/commit/9c7ff145a0071903e728f34d469758b6e23c7afe))
- All GitHub Actions pinned to commit SHAs for supply-chain integrity
- CI matrix for Python 3.12 / 3.13 / 3.14 with pytest, ruff, mypy, and a Docker smoke test

### Changed

- Removed static `AAS_TOKEN` / `AAS_API_KEY` credential support — OAuth Bearer token is the only authentication mechanism for HTTP transport
- `build_mcp_server()` now accepts `host` and `port` parameters for correct base URL construction
- Schema flattening now handles `allOf` compositions and `$ref` chains before FastMCP tool generation

### Fixed

- **ci:** align lint job Python version to 3.12 ([fe87f80](https://github.com/SAP/aas-mcp-server/commit/fe87f802dd3ddf6583fd80a6d541c4f3285db3f7))

### Security

- Addressed SSRF risk in backend URL configuration (CWE-918)
- Addressed information leakage via tool error messages (CWE-209)
- Addressed privilege escalation risk in Docker (container now runs as non-root)
- Addressed token passthrough risk (audience validation warning + documentation)

### Documentation

- Comprehensive `README.md` covering configuration, MCP client examples (Claude Desktop, Claude CLI, OpenCode), Docker usage, OAuth setup, and troubleshooting
- `RELEASE.md` covering the release process, SAP OSPO onboarding (GHCR + PyPI), the two-run dispatch flow, and PyPI publish troubleshooting ([2059f82](https://github.com/SAP/aas-mcp-server/commit/2059f820ad769794dab4fa72a6234d8bda2547a4), [e6037b9](https://github.com/SAP/aas-mcp-server/commit/e6037b95286fca5201247eb396b5bb23937b2eb7), [e6875ad](https://github.com/SAP/aas-mcp-server/commit/e6875adf03b0cddc925961456d5eebef7ec75fc9), [47ed624](https://github.com/SAP/aas-mcp-server/commit/47ed624adde1d17be4e167ec396989f42459c962))
- `SECURITY.md` with disclosure policy and security design notes
- Config template (`config.yaml.template`) and MCP client config examples (`client_config_examples.txt`)

### Notes

- **No static credentials.** `AAS_TOKEN` / `AAS_API_KEY` are not supported; OAuth Bearer token is the only auth mechanism for HTTP transport.
- **Schema flattening** happens before FastMCP tool generation — necessary because the official IDTA AAS spec uses multi-level `allOf` + `$ref` inheritance that FastMCP does not resolve on its own.
- **First release, no upgrade path.**

Full commit history: <https://github.com/SAP/aas-mcp-server/commits/v0.1.0>
