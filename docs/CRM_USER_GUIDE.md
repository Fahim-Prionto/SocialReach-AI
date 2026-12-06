# CRM User Guide — SocialReach AI

## Accessing the CRM

1. Log in as a **Business Admin** or **Team Member** with CRM access
2. Select your business from the business switcher
3. Click **CRM** in the sidebar

## CRM Overview Dashboard

The dashboard shows real-time statistics derived from your business data:

| Card | Description |
|------|-------------|
| Total Customers | All active/inactive customers |
| Total Leads | All leads in the pipeline |
| New Leads This Month | Leads created in the current calendar month |
| Active Opportunities | Leads with status not Won/Lost |
| Total Sales | Sum of all completed sale amounts |
| Monthly Revenue | Revenue from sales this calendar month |
| Outstanding Payments | Total due_amount across all sales/invoices |
| Lead Conversion Rate | Percentage of leads converted to customers |

### Charts

- **Monthly Revenue** — bar chart of monthly totals (last 12 months)
- **Daily Sales** — line chart of daily sales (last 30 days)
- **Lead Conversion** — won vs total leads by month
- **Lead Source Distribution** — pie chart by lead source
- **Sales Pipeline Distribution** — pie chart by pipeline stage
- **Employee Performance** — sales per employee (bar)

## Customer Management

### Adding a Customer

1. CRM → Customers → **Add Customer**
2. Fill in Basic Information (name, phone, email, category)
3. Optionally add Address, Company, and Additional Information
4. Click **Save**

### Customer Types
- **Individual** — personal customer
- **Business** — company/organization

### Customer Status
- **Active** — currently engaged
- **Inactive** — dormant/archived

### Customer Profile

Each customer profile shows:
- Contact details and address
- Linked leads and their status
- All sales with payment status
- All quotations and invoices
- Follow-ups and activities
- Notes and attachments

## Lead Management

### Adding a Lead

1. CRM → Leads → **Add Lead**
2. Enter contact info, source, and pipeline stage
3. Assign to a team member (optional)
4. Set estimated value and expected close date
5. Click **Save**

### Lead Lifecycle

```
New → Contacted → Qualified → Proposal → Negotiation → Won / Lost
```

### Converting a Lead to Customer

1. Open the lead detail page
2. Click **Convert to Customer**
3. The system creates a Customer record and links it to the lead
4. The lead is marked as **Converted**

### Kanban Pipeline View

Drag and drop leads between pipeline stages. The board auto-saves the stage change via AJAX.

## Sales Management

### Creating a Sale

1. CRM → Sales → **Add Sale**
2. Select customer and optional lead
3. Add sale items (product/service, quantity, price)
4. Apply discount/tax as needed
5. Click **Save**

### Sale Status Flow

```
PENDING → PROCESSING → COMPLETED
                    ↘ CANCELLED
```

### Recording a Payment

1. Open the sale detail page
2. Click **Record Payment**
3. Enter amount, payment method, and reference
4. The sale's paid_amount and due_amount update automatically
5. When fully paid, status changes to **COMPLETED**

## Quotations

### Creating a Quotation

1. CRM → Quotations → **Add Quotation**
2. Select customer, set issue/expiry dates
3. Add line items
4. Save and optionally send to customer

### Converting to Sale

1. Open quotation detail
2. Click **Convert to Sale**
3. A new sale is created with all line items
4. Quotation status changes to **ACCEPTED**

## Invoices

### Creating an Invoice

1. CRM → Invoices → **Add Invoice**
2. Select customer, set issue/due dates
3. Add line items
4. Save — initial status is **DRAFT**

### Invoice Status Flow

```
DRAFT → SENT → PARTIALLY_PAID → PAID
                              ↘ OVERDUE
```

## Follow-ups

### Scheduling a Follow-up

1. CRM → Follow-ups → **Add Follow-up**
2. Select customer, type, and due date
3. Assign to a team member
4. Click **Save**

### Follow-up Types
- Call, Email, Meeting, Demo, Proposal, Visit, Task, Other

### Completing a Follow-up

Click **Complete** on the follow-up. You can add outcome notes.

## Employees

The Employees section mirrors your business team members with CRM-specific performance tracking:
- Total sales value
- Commission earned
- Assigned leads/customers

## Sales Targets

### Setting a Target

1. CRM → Sales Targets → **Add Target**
2. Select employee, period (Monthly/Quarterly/Yearly)
3. Enter target amount
4. Click **Save**

Achieved amounts update automatically as sales are completed.

## Commission

### Commission Rules

1. CRM → Commission → **Commission Rules** → **Add Rule**
2. Select employee, commission type (flat/percentage), and rate
3. Apply conditions (minimum sale, maximum cap, etc.)

### Commission Records

Auto-generated when a sale is marked COMPLETED. View in CRM → Commission → **Commission Records**.

## Reports & Analytics

Access detailed reports:
- **Sales Report** — by period, employee, product
- **Lead Report** — conversion rates, sources, pipeline
- **Revenue Report** — monthly/quarterly trends
- **Customer Report** — lifetime value, activity

All reports are filterable by date range.
