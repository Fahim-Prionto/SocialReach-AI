# Campaign Module Architecture

## System Architecture

The Campaign Management System follows a strict service-oriented architecture, completely isolating business logic from views and asynchronous tasks.

```
+-------------------------------------------------------------------------+
|                              Django Views                               |
| (campaign_dashboard, campaign_create, api_preview_audience, settings)   |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
|                              Service Layer                              |
|                                                                         |
|  +------------------------+   +---------------------------------------+ |
|  | CampaignAudienceService |   | CampaignSchedulingService             | |
|  +------------------------+   +---------------------------------------+ |
|  | CampaignSendingService  |   | CampaignComplianceService             | |
|  +------------------------+   +---------------------------------------+ |
|  | CampaignAnalyticsService|   | CampaignAIAssistantService            | |
|  +------------------------+   +---------------------------------------+ |
+------------------+----------------------------------+-------------------+
                   |                                  |
                   v                                  v
+------------------------------------+   +--------------------------------+
|       Database Models (PostgreSQL) |   |   Celery Task Queue (Redis)    |
| - Campaign                         |   | - execute_scheduled_campaign   |
| - CampaignRecipient                |   | - check_scheduled_campaigns    |
| - AudienceSegment                  |   | - sync_campaign_delivery_...   |
| - CampaignTemplate                 |   | - dispatch_campaign_automation |
| - CampaignSettings                 |   +--------------------------------+
| - CampaignEvent (Audit)            |
| - CampaignSuppressionRecord        |
| - CampaignAttachment               |
+------------------------------------+
```

---

## State Transition Lifecycle

```
       [ DRAFT ]
           |
           v
 [ Requires Approval? ]
       /       \
     Yes        No
     /            \
    v              v
[ PENDING_APP ]   [ SCHEDULED ]
    |      |            |
Approve   Reject        | (Execution trigger via Celery)
    |      |            v
    v      v       [ SENDING ]
[ APPROVED ]       /         \
    |             v           v
    |        [ PAUSED ]   [ All Sent / Batch Done ]
    |             |           |
    +-----> [ SCHEDULED ]     v
                        [ COMPLETED ] / [ FAILED ]
```

---

## Service Responsibilities

### 1. `CampaignAudienceService`
- **Dynamic Audience Evaluation**: Inspects criteria (source channel, customer categories, lead stages, tags) and queries the database for matching records.
- **Deduplication**: Filters out duplicate phone numbers and handles account-level contact unification.
- **Suppression Verification**: Excludes recipients who have opted out or are suppressed for the target channel.
- **Recipient Queue Compilation**: Creates atomic `CampaignRecipient` records with pre-rendered personalized message text (`render_personalized_content`).

### 2. `CampaignSchedulingService`
- **Validation**: Enforces active channel connections, monthly quota sufficiency, and audience limits.
- **Lifecycle Management**: Transitions campaigns through `SCHEDULED`, `PAUSED`, `RESUMED`, `CANCELLED`, `APPROVED`, and `REJECTED`.
- **Immutable Audit Logging**: Creates a `CampaignEvent` record for every lifecycle mutation.

### 3. `CampaignSendingService`
- **Concurrency Control**: Acquires batches of `PENDING` recipients using `select_for_update(skip_locked=True)` to prevent duplicate delivery in multi-worker environments.
- **Integration Dispatch**: Hands off outbound delivery to existing channel services:
  - `WhatsAppMessageService.send_text_message()`
  - `MessengerService.send_text_message()`
  - `InstagramService.send_text_message()`
- **Conversation & CRM Sync**: Automatically ensures a Unified Inbox `Conversation` exists and logs a `CRMActivity` record upon successful transmission.
- **Atomic Counter Increments**: Uses Django `F()` expressions for atomic metric counter updates (`sent_count`, `failed_count`).

### 4. `CampaignComplianceService`
- **Keyword Detection**: Scans incoming messages for opt-out tokens defined in tenant settings (`STOP`, `UNSUBSCRIBE`, `QUIT`, `CANCEL`).
- **Suppression Management**: Creates immutable `CampaignSuppressionRecord` entries and automatically cancels any scheduled or queued campaign recipients targeting that destination.

### 5. `CampaignAnalyticsService`
- **Dashboard Telemetry**: Compiles real-time metrics across all campaigns for a business.
- **Funnel Progression**: Tracks conversion across 7 distinct states: Compiled, Queued, Sent, Delivered, Read, Replied, Converted.
