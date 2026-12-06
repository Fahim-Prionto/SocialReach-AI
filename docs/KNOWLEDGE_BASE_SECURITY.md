# SocialReach AI — Knowledge Base Security & SSRF Protection

## 1. Multi-Tenant Vector Isolation
All vector searches, whether executed via pgvector SQL or the NumPy fallback engine, enforce strict tenant filtering:
- `business_id = %s` is evaluated in the initial filtering pass before calculating distances.
- Inactive sources (`is_active = FALSE`) and failed jobs are immediately excluded from vector search.

---

## 2. Comprehensive SSRF Defense Matrix

The `WebsiteImporter` inspects and validates every target destination before and during HTTP requests:

| Category | Blocked Ranges & Targets | Protection Mechanism |
|----------|--------------------------|----------------------|
| **Loopback** | `127.0.0.0/8`, `::1` | DNS resolution check + IP range filter |
| **Private RFC1918** | `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` | Explicit socket resolution check |
| **Carrier-Grade NAT** | `100.64.0.0/10` | Filtered before connection |
| **Link-Local** | `169.254.0.0/16`, `fe80::/10` | Prevents AWS/GCP metadata extraction |
| **Cloud Metadata** | `169.254.169.254`, `metadata.google.internal` | Blocked explicitly |
| **IPv4-Mapped IPv6** | `::ffff:127.0.0.1`, `::ffff:10.0.0.1` | Decoded to IPv4 and checked against private ranges |
| **Redirect Chains** | Maximum 3 hops | `allow_redirects=False`; every intermediate IP validated |
| **Decompression Bombs** | Gzip / Deflate streams | Hard stream limit of 5 MB |
| **Timeouts** | Slowloris attacks | Connect timeout 5s, Read timeout 10s |

---

## 3. PII & Telemetry Privacy
Customer inquiries logged in `KnowledgeSearchLog` undergo automated sanitization:
- **Email addresses** are masked to `u***@domain.com`.
- **Phone numbers** (Bangladeshi and international formats) have intermediate digits replaced with `*****`.
- **Credit card sequences** (13–19 digits) are masked.
- An automated retention cleanup routine (`RAGEngine.purge_old_search_logs(days=90)`) deletes historical search logs beyond 90 days.
