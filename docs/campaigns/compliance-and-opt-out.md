# Compliance, Consent Validation & Opt-Out Protection

## 1. Multi-Stage Consent Verification

Recipient consent is validated at **four independent checkpoints**:
1. **Audience Preview** (`CampaignAudienceService.preview_audience`)
2. **Queue Compilation** (`CampaignAudienceService.compile_campaign_recipients`)
3. **Campaign Scheduling & Approval** (`CampaignSchedulingService`)
4. **Immediate Pre-Dispatch Validation** (`ChannelPolicyService.validate_dispatch` under `select_for_update`)

---

## 2. Opt-Out Interception & Race Condition Protection

When an inbound message arrives (`on_inbound_message_check_campaign`):
- Canonical destination is extracted across WhatsApp (`phone_number`), Facebook Messenger (`psid:` / `external_conversation_id`), and Instagram (`igsid:` / `external_conversation_id`).
- `CampaignComplianceService.check_and_process_opt_out()` strips outer punctuation (matching `"STOP!"`, `"unsubscribe."`, etc.) while guarding against mid-sentence false positives in long conversational questions.
- On opt-out detection:
  1. Creates or reactivates `CampaignSuppressionRecord` scoped to `(business, destination, channel_type)`.
  2. Writes an immutable `CampaignSuppressionAuditLog` entry (`SUPPRESSED` / `REACTIVATED`).
  3. Marks any linked `Contact` as `OPT_OUT` (`status='OPT_OUT'`, `OPT_OUT` tag) so Automation & Inbox honor the opt-out too.
  4. Transitions all queued `PENDING` recipients matching that destination + channel to `SKIPPED (OPTED_OUT)` via `CampaignRecipientStateMachine`.
  5. Records a `CRMActivity(NOTE)` audit entry when a `Customer` is linked.

### Dispatch-Time Race Guard
Even if a worker claimed a recipient batch milliseconds before an inbound opt-out arrived, `_dispatch_claimed_recipient()` re-locks the recipient and checks `CampaignComplianceService.is_suppressed()` AND contact tags/status **immediately prior to calling the Meta API**.

---

## 3. Non-Destructive Suppression Revocation

Suppression records are **never deleted** via the UI (`suppression_remove` calls `CampaignComplianceService.revoke_suppression()`):
- Requires an authenticated Business Admin actor and a documented revocation reason.
- Sets `is_active=False`, `revoked_by`, `revoked_at`, and `revocation_reason`.
- Appends an immutable `CampaignSuppressionAuditLog(action=REVOKED)` entry.
