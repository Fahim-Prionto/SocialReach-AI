# SocialReach AI — Intelligent Automation Architecture

## 1. System Overview

SocialReach AI's **Intelligent Automation Workflow Builder** is a multi-tenant, event-driven, graph-based automation engine. It empowers businesses to create automated omnichannel engagement flows across WhatsApp, Facebook Messenger, and Instagram Direct Messages without writing code.

The architecture connects:
- **Unified Inbox**: Ingests customer messages and handles live conversation state.
- **AI Intelligence Engine & RAG**: Evaluates message intent, extracts sentiment, classifies urgency, and retrieves knowledge base facts for grounded responses.
- **Contact & Team Management**: Auto-assigns conversations, tags contacts, updates lifecycle status, and routes escalations.
- **Durable Scheduling**: Guarantees delay execution across Celery restarts using PostgreSQL persistence.
- **Safety Locks**: Respects human handover (`HUMAN_ACTIVE`) to prevent bots from interrupting live human agents.

```
                           +---------------------------+
                           |  Inbound Customer Event   |
                           |  (WhatsApp / FB / IG)     |
                           +-------------+-------------+
                                         |
                                         v
                           +---------------------------+
                           |   Unified Inbox Ingest    |
                           +-------------+-------------+
                                         |
                                         v
                           +---------------------------+
                           |  WorkflowTriggerService   |
                           +-------------+-------------+
                                         |
                   +---------------------+---------------------+
                   |                                           |
                   v                                           v
       +-----------------------+                   +-----------------------+
       | Celery Async Dispatch |                   | Immediate Execution   |
       | process_workflow_task |                   | (Simulation / Sync)   |
       +-----------+-----------+                   +-----------+-----------+
                   |                                           |
                   +---------------------+---------------------+
                                         |
                                         v
                           +---------------------------+
                           |  WorkflowExecutionEngine  |
                           +-------------+-------------+
                                         |
            +------------+---------------+------------+------------+
            |            |               |            |            |
            v            v               v            v            v
       [Triggers]   [Conditions]     [AI / RAG]   [Messaging]   [CRM/Team]
                                                      |
                                           (Checks Human Active Lock)
                                                      |
                                         +------------v------------+
                                         | Outbound Channel Client |
                                         +-------------------------+
```

---

## 2. Multi-Tenant Data Isolation

Isolation is enforced at every layer:
1. **Model Schema**: Every automation model (`Workflow`, `WorkflowNode`, `WorkflowConnection`, `WorkflowExecution`, `WorkflowExecutionStep`, `WorkflowSchedule`, `AutomationSettings`) contains a foreign key to `Business`.
2. **Database Queries**: All queries are filtered by `request.business`. Global ID lookups without tenant scoping are strictly disallowed.
3. **Execution Sandboxing**: Variables interpolated in workflows (`{{contact.name}}`, `{{message.text}}`) cannot traverse private model methods or bypass tenant boundaries.
4. **Subscription Quotas**: Workflows, node counts, and monthly execution limits are enforced per business subscription plan.

---

## 3. Core Database Models

| Model | Purpose |
|---|---|
| `Workflow` | Top-level workflow definition with graph data (`nodes`, `connections`), status (`DRAFT`, `ACTIVE`, `PAUSED`), and triggers. |
| `WorkflowNode` | Individual node representing an action, condition, delay, or AI operation. |
| `WorkflowConnection` | Directed edge connecting source output ports to target input ports. |
| `WorkflowExecution` | Complete audit log of a single workflow execution, tracking status, runtime, and triggering message. |
| `WorkflowExecutionStep` | Step-by-step trace of each node's input, output, error, and status. |
| `WorkflowTriggerEvent` | Idempotent log of raw incoming events to prevent duplicate executions. |
| `WorkflowSchedule` | Durable delay records stored in PostgreSQL, allowing resilient resumption after server restarts. |
| `AutomationSettings` | Per-business configuration (concurrency limits, default bot cooldown, human handover override). |

---

## 4. Graph Execution Model

Workflows are represented as Directed Acyclic Graphs (DAGs) in JSON format:
- **Node Validation**: Prevents cyclic loops, ensures valid entry triggers, and validates node configuration schemas.
- **Port Routing**: Condition nodes output through named ports (`true`, `false`, `default`), routing downstream execution along matching connection edges.
- **Resilient Delays**: Delay nodes insert a `WorkflowSchedule` record and release the Celery worker. When the delay elapses, Celery invokes `resume_workflow_schedule_task`, resuming execution at the exact child node.
