# Campaign Analytics & Attribution

## Funnel & Metric Architecture

The `CampaignAnalyticsService` delivers comprehensive tracking across each stage of campaign delivery.

---

## 1. The 7-Stage Delivery Funnel

```
[ 1. Compiled ] -> Total recipients generated in audience build
      |
[ 2. Queued ]   -> Recipients eligible for transmission (excluding opted-out/invalid)
      |
[ 3. Sent ]     -> Successfully accepted by provider (WhatsApp Cloud API / Meta Graph)
      |
[ 4. Delivered ]-> Confirmed receipt on customer's device
      |
[ 5. Read ]      -> Confirmed read by recipient (blue ticks / read status)
      |
[ 6. Replied ]  -> Customer sent an inbound message within attribution window
      |
[ 7. Converted ]-> Direct CRM action recorded (e.g. Lead conversion or Sale closed)
```

---

## 2. Metric Calculations

- **Delivery Rate (%)**:
  $$\text{Delivery Rate} = \left(\frac{\text{delivered\_count}}{\text{sent\_count}}\right) \times 100$$

- **Read Rate (%)**:
  $$\text{Read Rate} = \left(\frac{\text{read\_count}}{\text{delivered\_count}}\right) \times 100$$

- **Reply Rate (%)**:
  $$\text{Reply Rate} = \left(\frac{\text{replied\_count}}{\text{delivered\_count}}\right) \times 100$$

- **Failure Rate (%)**:
  $$\text{Failure Rate} = \left(\frac{\text{failed\_count}}{\text{sent\_count} + \text{failed\_count}}\right) \times 100$$

---

## 3. Attribution Policy

- When an inbound message is received from a contact:
  - The system checks if the contact received a campaign message within the preceding **7 days** (`timedelta(days=7)`).
  - If a recipient record is found, the campaign's `replied_count` is atomically incremented, and the recipient record is marked as replied.
  - This eliminates false attribution to stale or unrelated marketing touches.
