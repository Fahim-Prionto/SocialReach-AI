# Lead Management — SocialReach AI CRM

## Lead Model Fields

| Field | Type | Description |
|-------|------|-------------|
| `full_name` | CharField | Lead's full name |
| `phone_number` | CharField | Primary contact number |
| `alt_phone` | CharField | Alternative phone |
| `email` | EmailField | Email address |
| `source` | FK→LeadSource | How the lead was acquired |
| `pipeline_stage` | FK→PipelineStage | Current stage |
| `status` | CharField | NEW/CONTACTED/QUALIFIED/PROPOSAL/NEGOTIATION/WON/LOST/CONVERTED |
| `assigned_to` | FK→User | Responsible team member |
| `estimated_value` | Decimal | Expected deal value |
| `expected_close_date` | Date | Anticipated close date |
| `company_name` | CharField | Company (for B2B leads) |
| `designation` | CharField | Job title |
| `notes` | TextField | Freeform notes |
| `is_converted` | Boolean | True when converted to customer |
| `customer` | FK→Customer | Linked customer after conversion |

## Pipeline Stages

Default stages (seeded by `seed_default_crm_data`):

1. New Lead
2. Contacted
3. Qualified
4. Proposal Sent
5. Negotiation
6. Won
7. Lost

Stages can be customized per business via CRM → Pipeline Stages.

## Lead Sources

Default sources:

- Website
- Social Media
- Referral
- WhatsApp
- Phone Call
- Email Campaign
- Walk-in
- Advertisement
- Partner
- Other

## Lead Conversion Process

```python
from apps.crm.services import convert_lead_to_customer

customer = convert_lead_to_customer(lead)
# Creates Customer record
# Sets lead.is_converted = True
# Sets lead.customer = customer
# Records CRMActivity
```

If the lead is already converted, returns the existing customer (idempotent).

## Lead Assignment

Leads can be assigned to any active business member. The kanban view shows leads grouped by pipeline stage, filterable by assignee.

## Lead Activities

Automatic CRMActivity records are created when:
- A lead is created
- A lead's stage changes
- A lead is converted
- A follow-up is completed against the lead

## Lead Scoring (Future)

The model includes `score` field for future AI-based lead scoring integration via the AI Intelligence Engine.
