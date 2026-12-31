# Proxy diagnostics

`POST /checkagent` requires a full-scope key and an explicit HTTP, HTTPS or SOCKS5 proxy. Send `proxyType`, `host`, `port` and optional `proxyUserName` and `proxyPassword` together. The driver ignores `ipCheckService` and sends only a HEAD request to its [configured endpoint](deployment.en.md). Redirects fail.

A 2xx response sets `data.ok`, `data.elapsedMs` and `data.success`. HTTP proves reachability only. To populate `data.data`, return these headers from your HTTPS endpoint.

| Header | Result | Accepted value |
| --- | --- | --- |
| `X-BB-IP` | `ip` | One observed IPv4 or IPv6 address, required for details |
| `X-BB-Country-Code` | `countryCode` | Two uppercase letters |
| `X-BB-Region` | `region` | One to three uppercase letters or digits |
| `X-BB-Time-Zone` | `timeZone` | IANA zone |
| `X-BB-Used` | `used` | `0`, `1`, `false` or `true` |
| `X-BB-Used-Time` | `usedTime` | UTC, e.g. `2025-01-01T09:30:00Z`, only when used |

`checkExists` defaults to numeric `0` and skips usage headers. Set it to numeric `1` to read the endpoint’s own usage status. Missing HTTPS, IP or status returns `proxy_check_unavailable`. An absent timestamp returns `null`. Invalid details return `proxy_check_failed`.

The driver keeps no IP history. Native checks and startup checks never read diagnostic headers.
