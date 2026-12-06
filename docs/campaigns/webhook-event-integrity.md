# Webhook, Delivery Sync & Attribution Integrity

## 1. Webhook Status Integrity (`WhatsAppStatusService`)

Inbound status webhooks (`sent`, `delivered`, `read`, `failed`) are processed inside `transaction.atomic()` with `Message.objects.select_for_update()`:
- **Event Deduplication**: Duplicate `(message, external_status, event_timestamp)` payloads are ignored before inserting `MessageStatusEvent`.
- **Monotonic Ordering**: Status rank (`QUEUED(0) < SENT(1) < DELIVERED(2) < READ(3)`) prevents stale out-of-order webhooks (e.g. a delayed `delivered` event arriving after `read`) from downgrading state.
- **Direct Campaign Sync**: Updates linked `CampaignRecipient` immediately via `CampaignRecipientStateMachine` (preserving monotonic `last_status_event_at` timestamps and writing `CampaignEvent` records).
- **Periodic Catch-up**: `sync_campaign_delivery_statuses` monitors both `SENT` and `DELIVERED` recipients so `DELIVERED -> READ` transitions are always captured.

---

## 2. Reply Attribution Integrity

`on_inbound_message_check_campaign` attributes inbound replies ONLY when:
- A `CampaignRecipient` in the same `business` and `channel_type` was `SENT` / `DELIVERED` / `READ` within the trailing **7 days** and has `has_replied=False`.
- Locked with `select_for_update()` to prevent concurrent inbound messages from double-incrementing `replied_count`.

---

## 3. CRM Conversion Attribution (`CampaignAnalyticsService.attribute_conversion`)

- Wired via `transaction.on_commit` when a CRM `Lead` converts or a `Sale` reaches `COMPLETED`.
- Matches only an eligible `CampaignRecipient` touched within the 30-day attribution window; unattributed sales/leads remain unattributed (`None`).
- Enforces idempotency with `CampaignConversionRecord` unique constraints on `(campaign, lead)` and `(campaign, sale)`.
