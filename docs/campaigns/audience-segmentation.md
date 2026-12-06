# Audience Segmentation & Queue Compilation

## Audience Definition

Audiences in SocialReach AI are managed through the `AudienceSegment` model or specified on-the-fly during campaign creation.

### Segment Types
- **`ALL_CUSTOMERS`**: Targets all active CRM Customer records belonging to the business.
- **`ALL_LEADS`**: Targets all CRM Lead records.
- **`CUSTOM`**: Custom rule-based filter matching specific combinations of categories, pipeline stages, and tags.
- **`DYNAMIC`**: Evaluated dynamically at the moment of campaign compilation to reflect real-time customer state.

---

## Filter Criteria (`filter_conditions` JSON)

The audience filter allows granular targeting using the following schema:

```json
{
  "source_type": "ALL",
  "customer_categories": ["VIP", "REGULAR"],
  "lead_stages": ["NEW", "QUALIFIED"],
  "tags_include": ["promo_optin", "loyal"],
  "tags_exclude": ["unsubscribed", "do_not_call"],
  "has_phone": true,
  "has_email": null
}
```

### Destination Extraction & Channel Rules

- **WhatsApp (`WHATSAPP`)**:
  - Requires a valid E.164 phone number.
  - Numbers are cleaned of punctuation, whitespace, and leading zeros.
  - If a contact lacks a phone number, the recipient is excluded with reason `INVALID_PHONE` or `MISSING_DESTINATION`.

- **Facebook Messenger (`FACEBOOK`)**:
  - Requires a Facebook Page-Scoped ID (PSID) derived from an existing Conversation.
  - If no conversation exists or 24-hour messaging window has elapsed, appropriate exclusion/eligibility handling applies.

- **Instagram Direct (`INSTAGRAM`)**:
  - Requires an Instagram-Scoped ID (IGSID) from an existing conversation.

---

## Compilation Process (`CampaignAudienceService.compile_campaign_recipients`)

1. **Query Matching Contacts**: Resolves customers and leads matching criteria within the current tenant scope.
2. **Deduplication**: In-memory and database level deduplication on destination identifiers to prevent sending multiple identical messages to the same contact in a single campaign.
3. **Suppression Check**: Compares destinations against active `CampaignSuppressionRecord` entries for the business and channel.
4. **Queue Creation**: Atomic bulk creation of `CampaignRecipient` records with:
   - Initial status: `PENDING` (or `EXCLUDED` if suppressed or missing destination).
   - Generated unique `idempotency_key`.
   - Pre-rendered personalized message body replacing variables:
     - `{{first_name}}`, `{{customer_name}}`, `{{business_name}}`, `{{campaign_name}}`.
