# Campaign Management System — SocialReach AI

## Overview
SocialReach AI's **Campaign Management System** (`apps.campaigns`) enables multi-tenant SaaS businesses to plan, design, schedule, execute, monitor, and analyze outbound customer engagement campaigns across three primary Meta messaging channels:
- **WhatsApp Business Cloud API**
- **Facebook Messenger**
- **Instagram Direct Messaging**

The module is engineered to be fully multi-tenant, consent-aware, queue-driven, and seamlessly integrated with CRM & Lead Management, Unified Inbox, AI Intelligence Engine, Business Knowledge Base, and Automation Workflow Builder.

---

## Key Features

1. **Multi-Channel Engagement**
   - Direct integration with verified channel connections for WhatsApp, Facebook, and Instagram.
   - Channel-specific compliance checks (e.g. 24-hour messaging window enforcement for Messenger and Instagram).

2. **Audience Segmentation & Dynamic Filtering**
   - Flexible target audience compilation across Customers, Leads, and Unified Inbox Contacts.
   - Dynamic filters based on lifecycle categories (VIP, Regular, Prospect, Inactive, Lost), lead pipeline stages, and tags.
   - Live audience preview without committing database records.

3. **Consent & Opt-Out Governance**
   - Real-time keyword detection on inbound messages (`STOP`, `UNSUBSCRIBE`, `CANCEL`, `OPT OUT`, etc.).
   - Automatic recipient suppression across channels.
   - Tenant-scoped suppression registry ensuring complete privacy between businesses.
   - Prevention of sending to suppressed destinations at compilation and execution time.

4. **Queue-Driven, Reliable Delivery**
   - Powered by Celery background workers and Redis.
   - Row-level database locking (`select_for_update(skip_locked=True)`) to eliminate race conditions and double-dispatch.
   - Stable idempotency keys generated per recipient.
   - Auto-retry mechanism with exponential backoff on transient network and provider failures.
   - Respects per-business rate limits and monthly message quotas.

5. **Approval Workflow**
   - Configurable high-volume or sensitive campaign approval gate.
   - Campaigns requiring approval are placed in `PENDING_APPROVAL` status until a business manager or admin reviews and approves.

6. **AI Copywriting Assistant**
   - Generates engaging campaign messages grounded in business profile and RAG Knowledge Base.
   - Tone adjustments: Shorten, Professional, Promotional, Translate.
   - Strict safety rules prevent generation of hallucinated prices or unauthorized discounts.

7. **Omnichannel Analytics & Funnel Reporting**
   - 7-stage delivery funnel: Compiled → Queued → Sent → Delivered → Read → Replied → Converted.
   - Calculation of delivery rate, read rate, and reply attribution within a 7-day conversion window.
   - Per-channel breakdown and cross-tenant telemetry in Super Admin dashboard.

---

## Directory Structure
```
apps/campaigns/
├── admin.py                    # Django admin configuration for all 8 models
├── apps.py                     # App configuration and signal registry
├── forms.py                    # Campaign wizard, template, segment, and settings forms
├── models.py                   # 8 core database models
├── permissions.py              # Tenant-scoped role-based access control
├── signals.py                  # Inbound message opt-out & campaign event dispatch
├── tasks.py                    # Celery asynchronous execution & periodic recovery tasks
├── urls.py                     # Business campaign URL routing
├── views.py                    # Comprehensive function-based views & JSON APIs
├── services/
│   ├── audience_service.py     # Audience segmentation, preview & recipient compilation
│   ├── scheduling_service.py   # Lifecycle transitions, approval & dispatch
│   ├── sending_service.py      # Batched queue execution & message sending
│   ├── compliance_service.py   # Consent, suppression list & opt-out keywords
│   ├── analytics_service.py    # Funnel analytics, KPIs & channel breakdown
│   └── campaign_ai_service.py  # Grounded AI message generation & tone rewriting
└── tests/
    ├── test_models.py
    ├── test_audience_service.py
    ├── test_scheduling_service.py
    ├── test_sending_service.py
    ├── test_compliance_service.py
    ├── test_analytics_service.py
    ├── test_views.py
    └── test_signals.py
```
