# CRM Security — SocialReach AI

## Tenant Isolation

Every CRM model has a mandatory `business` ForeignKey. All queries filter by the authenticated user's current business:

```python
def _require_business(request):
    business_id = request.session.get('current_business_id')
    if not business_id:
        raise Http404
    business = get_object_or_404(Business, pk=business_id)
    if not BusinessMembership.objects.filter(
        business=business, user=request.user, status='ACTIVE'
    ).exists():
        raise Http404
    return business
```

This ensures a user from Business A can never access data from Business B.

## Authentication

All CRM views enforce `@login_required`. Unauthenticated access redirects to the login page.

## Permission Levels

| Action | Required Role |
|--------|--------------|
| View CRM data | Any active business member |
| Add/Edit customers, leads | Any active business member |
| Delete records | Business Admin only |
| Manage commission rules | Business Admin only |
| Set sales targets | Business Admin only |
| Reverse payments | Business Admin only |

Admin-only checks use:

```python
def _is_admin(request, business):
    return BusinessMembership.objects.filter(
        business=business, user=request.user,
        role__in=['BUSINESS_ADMIN', 'MANAGER'], status='ACTIVE'
    ).exists()
```

## CSRF Protection

All POST requests use Django's built-in CSRF protection. AJAX calls include the CSRF token from cookies.

## Input Validation

- Monetary amounts validated as `Decimal` before processing
- Phone numbers validated via regex
- Email addresses validated via Django's `EmailValidator`
- All text inputs sanitized via Django template auto-escaping

## Data Integrity

- Payments are immutable after creation (reversal creates a new record)
- Sale totals are computed server-side, never trusted from POST data
- `transaction.atomic()` wraps all multi-step operations
- `unique_together` constraints prevent duplicate payment numbers

## SQL Injection

All database queries use Django ORM parameterized queries. No raw SQL is used in the CRM module.

## XSS Prevention

All template output uses Django's auto-escaping. The `{{ variable }}` syntax escapes HTML entities automatically.
