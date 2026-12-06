# CRM Analytics — SocialReach AI CRM

## Dashboard Charts

All charts use Chart.js (or the project's existing charting library). Data is served from Django views as JSON context variables — no fake/hardcoded values.

## Available Charts

### Monthly Revenue Chart
- **Type:** Bar chart
- **X-axis:** Months (last 12)
- **Y-axis:** Revenue (sum of `Sale.total_amount` for COMPLETED sales)
- **View:** `crm_overview`

### Daily Sales Chart
- **Type:** Line chart
- **X-axis:** Days (last 30)
- **Y-axis:** Sales count or value
- **View:** `crm_overview`

### Lead Conversion Chart
- **Type:** Bar chart (stacked or grouped)
- **Data:** Leads created vs Leads won per month
- **View:** `crm_overview`

### Lead Source Distribution
- **Type:** Pie/Doughnut chart
- **Data:** Count of leads per `LeadSource`
- **View:** `crm_lead_list` or `crm_overview`

### Sales Pipeline Distribution
- **Type:** Pie/Doughnut chart
- **Data:** Count of leads per `PipelineStage`
- **View:** `crm_pipeline`

### Employee Performance Chart
- **Type:** Horizontal bar chart
- **Data:** Sum of COMPLETED sales per employee
- **View:** `crm_overview`

## Reports Page (`/business/crm/reports/`)

| Report | Filters | Metrics |
|--------|---------|---------|
| Sales Report | Date range, employee, status | Count, total value, avg value |
| Lead Report | Date range, source, stage | Count, conversion rate, avg value |
| Revenue Report | Date range, period granularity | Monthly/quarterly totals |
| Customer Report | Date range, category | New customers, active, lifetime value |
| Commission Report | Date range, employee | Commission earned, approval status |
| Follow-up Report | Date range, type, assignee | Completion rate, overdue count |

## Key Metrics Definitions

| Metric | Formula |
|--------|---------|
| Lead Conversion Rate | `(Won leads / Total leads) × 100` |
| Average Deal Size | `Total COMPLETED sale amount / Count of COMPLETED sales` |
| Monthly Revenue | `Sum of Sale.total_amount WHERE status=COMPLETED AND sale_date in current month` |
| Outstanding Payments | `Sum of Sale.due_amount WHERE status != CANCELLED` |
| Achievement % | `achieved_amount / target_amount × 100` |

## Data Freshness

All dashboard and report data is computed at request time from the database. No caching layer is in place for MVP; consider Redis caching for high-traffic businesses.
