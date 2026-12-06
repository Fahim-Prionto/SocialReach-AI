# Concurrency, Idempotency & Rate Limiting

## 1. Database-Level Idempotency Constraints

- **`unique_campaign_recipient_destination`**: `UniqueConstraint(fields=['campaign', 'channel_type', 'destination'])` prevents duplicate recipient queue rows per campaign & channel.
- **`unique_campaign_recipient_idempotency_key`**: Partial `UniqueConstraint(fields=['business', 'idempotency_key'], condition=~Q(idempotency_key=''))`.
- **`unique_campaign_provider_message_id`**: Partial `UniqueConstraint(fields=['business', 'channel_type', 'provider_message_id'], condition=~Q(provider_message_id=''))`.
- **`unique_recipient_attempt_number`**: `UniqueConstraint(fields=['recipient', 'attempt_number'])` on `CampaignDispatchAttempt`.
- **`unique_campaign_lead_conversion` & `unique_campaign_sale_conversion`**: Prevent duplicate CRM conversion attribution.

---

## 2. Cross-Worker Concurrency Safety

- `CampaignSendingService.execute_campaign()` uses `Campaign.objects.select_for_update(of=('self',))` for status initialization and `CampaignRecipient.objects.select_for_update(skip_locked=True)` for claiming batches of `PENDING` rows.
- Each claimed row gets a unique `processing_token`; Step 3 post-dispatch persistence verifies ownership and uses `CampaignRecipientStateMachine.transition()`.
- `CampaignSchedulingService` locks `Campaign` and `CampaignSettings` (`select_for_update(of=('self',))`) so concurrent scheduling requests cannot bypass `monthly_message_quota` or `max_active_campaigns`.

---

## 3. Distributed Rate Limiting (`CampaignRateLimitService`)

Enforces `CampaignSettings.rate_limit_per_minute` across multiple workers:
1. **Primary (Redis)**: Atomic `INCR` + `EXPIRE 90` on minute bucket keys `campaign_rl:biz:{business_id}:{bucket}` and `campaign_rl:conn:{connection_id}:{bucket}`.
2. **Fallback (PostgreSQL)**: If Redis is unreachable, counts `CampaignDispatchAttempt` records in the trailing 60 seconds per business and channel.

*Known Limitation*: Fixed 1-minute Redis buckets allow boundary bursts up to 2x across adjacent minute boundaries; Meta API-level `429` responses remain handled gracefully via exponential retry backoff.
