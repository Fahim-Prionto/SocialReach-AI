# Consent & Compliance Management

## Regulatory & Channel Compliance

SocialReach AI strictly adheres to WhatsApp Commerce Policy, Meta Messaging Terms, TCPA, CAN-SPAM, and GDPR opt-out requirements.

---

## 1. Opt-Out Detection via Inbound Messages

Whenever an inbound message arrives via WhatsApp, Messenger, or Instagram:
1. The Django post-save signal `on_inbound_message_check_campaign` intercepts the message.
2. The message text is checked against the business's configured `opt_out_keywords`:
   - Default keywords: `STOP`, `UNSUBSCRIBE`, `CANCEL`, `QUIT`, `END`, `OPT-OUT`, `OPTOUT`.
3. If an exact keyword match is detected (case-insensitive):
   - `CampaignComplianceService.suppress_recipient()` is executed.
   - A `CampaignSuppressionRecord` is created or marked active for the destination and channel.
   - Any currently `PENDING` or `QUEUED` campaign recipients targeting that destination are immediately set to `CANCELLED` with exclusion reason `OPTED_OUT`.
   - A compliance event is logged to the campaign audit stream.

---

## 2. Suppression Record Structure

```python
class CampaignSuppressionRecord(models.Model):
    business = models.ForeignKey('businesses.Business', on_delete=models.CASCADE)
    destination = models.CharField(max_length=100) # Phone number or scoped ID
    channel_type = models.CharField(max_length=20, choices=ChannelConnection.ChannelType.choices)
    reason = models.CharField(max_length=30, choices=Reason.choices)
    opt_out_text = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)
    suppressed_at = models.DateTimeField(auto_now_add=True)
```

- **Tenant Isolation**: Suppression is strictly scoped to the `business`. An opt-out in Business A does not affect marketing eligibility in Business B.
- **Uniqueness Constraint**: `unique_together = [('business', 'destination', 'channel_type')]` prevents duplicate records.

---

## 3. Pre-Flight Exclusion

During audience compilation (`compile_campaign_recipients`), all target contacts are checked against `CampaignSuppressionRecord`. If a contact destination is active in the suppression table, a recipient record is generated with status `EXCLUDED` and reason `OPTED_OUT`, ensuring zero messages are sent to opted-out contacts.
