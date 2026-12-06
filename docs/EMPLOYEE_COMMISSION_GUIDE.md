# Employee Commission Guide — SocialReach AI CRM

## Employee Model

The CRM `Employee` model is linked to `BusinessMembership` (not a separate user record):

| Field | Description |
|-------|-------------|
| `membership` | FK→BusinessMembership |
| `employee_code` | Unique code per business |
| `designation` | Job title |
| `department` | Department |
| `join_date` | Date joined |
| `is_active` | Active status |

## Commission Rules

### CommissionRule Fields

| Field | Description |
|-------|-------------|
| `name` | Rule name |
| `employee` | FK→Employee |
| `commission_type` | FLAT or PERCENTAGE |
| `rate` | Amount or percentage |
| `calculation_basis` | NET or GROSS |
| `min_sale_amount` | Minimum sale to qualify |
| `max_commission` | Cap per sale |
| `is_active` | Only active rules apply |

### How Commission Is Calculated

```python
from apps.crm.services import calculate_commission_for_sale

record = calculate_commission_for_sale(sale, employee=employee)
```

1. Find the active `CommissionRule` for the employee
2. Check `sale.total_amount >= rule.min_sale_amount`
3. If `commission_type == 'FLAT'`: `commission = rule.rate`
4. If `commission_type == 'PERCENTAGE'`: `commission = sale.total_amount * rule.rate / 100`
5. If `rule.max_commission`: `commission = min(commission, rule.max_commission)`
6. Create `CommissionRecord` with `rate_snapshot` and `eligible_amount_snapshot`
7. If record already exists for this sale+employee, return existing (idempotent)

## CommissionRecord Fields

| Field | Description |
|-------|-------------|
| `employee` | FK→Employee |
| `sale` | FK→Sale |
| `rule` | FK→CommissionRule (snapshot) |
| `rate_snapshot` | Rate at time of calculation |
| `eligible_amount_snapshot` | Sale amount used |
| `commission_amount` | Computed commission |
| `status` | PENDING/APPROVED/PAID/CANCELLED |
| `approved_by` | FK→User |
| `paid_at` | Payment date |

## Sales Targets

### SalesTarget Fields

| Field | Description |
|-------|-------------|
| `employee` | FK→Employee |
| `period` | MONTHLY/QUARTERLY/YEARLY |
| `start_date` | Period start |
| `end_date` | Period end |
| `target_amount` | Goal |
| `achieved_amount` | Current achievement |

### Achievement Tracking

```python
target.achievement_percentage  # = achieved_amount / target_amount * 100
target.remaining_amount         # = target_amount - achieved_amount
```

`achieved_amount` is updated via signals when sales are completed.

## Approving Commission

1. CRM → Commission → Commission Records
2. Find PENDING records
3. Click **Approve** (Business Admin only)
4. Set to APPROVED → then PAID when disbursed

## Reports

The Commission report shows:
- Total earned per employee per period
- Approval status breakdown
- Payout history
