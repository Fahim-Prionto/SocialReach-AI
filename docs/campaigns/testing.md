# Campaign System Testing Strategy

## Test Suite Structure

The campaign module test suite is organized under `apps/campaigns/tests/`:

| Test Module | Coverage Area | Key Test Cases |
|---|---|---|
| `test_models.py` | Model integrity & constraints | Property calculations (delivery_rate, read_rate, remaining_quota), uniqueness constraints on recipients and suppression records. |
| `test_audience_service.py` | Audience compilation | Filter evaluation, phone number normalization, suppression exclusion, cross-tenant isolation, template variable interpolation. |
| `test_scheduling_service.py` | Campaign lifecycle | Transitions (`SCHEDULED`, `PAUSED`, `RESUMED`, `CANCELLED`), approval gating, quota verification. |
| `test_sending_service.py` | Queue execution & messaging | Batch dispatching with `select_for_update`, mocked provider integrations, CRM activity generation, counter increments. |
| `test_compliance_service.py` | Consent & suppression | Opt-out keyword detection, suppression creation, pending recipient cancellation, tenant-scoped privacy. |
| `test_analytics_service.py` | Reporting & KPIs | Dashboard summary aggregation, channel breakdowns, 7-stage funnel structure. |
| `test_views.py` | Web UI & API endpoints | RBAC permissions, wizard submission, IDOR prevention across tenants, AJAX preview audience, AI copy generation endpoints. |
| `test_signals.py` | Event-driven integration | Inbound message signal triggering opt-out checks, reply attribution, and automation trigger dispatch. |

---

## Running the Test Suite

Execute all campaign tests:
```bash
python manage.py test apps.campaigns --noinput -v 2
```

Run regression across related modules:
```bash
python manage.py test apps.crm apps.automation apps.unified_inbox apps.superadmin --noinput
```
