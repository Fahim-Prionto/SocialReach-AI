# SocialReach AI — Workflow Node Reference

## 1. Triggers

| Node Type | Config Options | Description |
|---|---|---|
| `trigger_new_message` | `channel`: `ALL`, `WHATSAPP`, `FACEBOOK`, `INSTAGRAM` | Fires when an inbound message is received from a customer. |
| `trigger_conversation_start` | `channel`: channel filter | Fires on the very first message opening a new conversation thread. |
| `trigger_after_hours` | `timezone`, `work_hours_start`, `work_hours_end` | Fires when incoming messages arrive outside business hours. |
| `trigger_tag_applied` | `tag_name` | Fires when a specific tag is attached to a contact. |

---

## 2. Conditions & Logic

| Node Type | Config Options | Ports | Description |
|---|---|---|---|
| `condition_branch` | `field`, `operator` (`equals`, `contains`, `greater_than`), `value` | `true`, `false` | Evaluates context variables and directs execution down the matching branch. |
| `condition_channel_check` | `channels`: list of channels | `true`, `false` | Filters execution based on WhatsApp, Facebook, or Instagram. |
| `condition_business_hours` | `start_time`, `end_time`, `weekdays` | `open`, `closed` | Checks if current server timestamp falls within operating hours. |

---

## 3. AI & Knowledge Base Nodes

| Node Type | Config Options | Output Context | Description |
|---|---|---|---|
| `ai_sentiment_urgency` | `model_override` | `ai.sentiment`, `ai.urgency` | Evaluates sentiment (`POSITIVE`, `NEUTRAL`, `NEGATIVE`) and urgency level. |
| `ai_knowledge_query` | `top_k`, `confidence_threshold` | `ai.answer`, `ai.sources` | Performs vector search over business knowledge base documents and synthesizes an answer. |
| `ai_generate_response` | `system_prompt`, `temperature` | `ai.generated_text` | Generates a custom conversational reply using configured system prompts. |

---

## 4. Messaging Actions

| Node Type | Config Options | Human Handover Protection | Description |
|---|---|---|---|
| `msg_send_text` | `message_template` | **Enforced** | Sends an outbound text message to the customer channel. Blocked if agent is in `HUMAN_ACTIVE` mode. |
| `msg_send_quick_replies` | `text`, `buttons` | **Enforced** | Sends interactive quick reply options (WhatsApp interactive list/buttons). |

---

## 5. CRM & Team Actions

| Node Type | Config Options | Description |
|---|---|---|
| `crm_add_tags` | `tags`: comma-separated | Appends tags to the contact's profile. |
| `crm_update_status` | `status`: `LEAD`, `CUSTOMER`, `CHURNED` | Updates contact lifecycle stage. |
| `team_assign_agent` | `agent_id` or `strategy` (`ROUND_ROBIN`) | Assigns conversation to a specific human agent or team member. |
| `team_handover` | `reason`, `notify_team` | Switches conversation control mode to `HUMAN_ACTIVE` and notifies team members. |

---

## 6. Flow Control

| Node Type | Config Options | Description |
|---|---|---|
| `control_delay` | `duration`, `unit` (`seconds`, `minutes`, `hours`) | Pauses workflow execution. Persists schedule in PostgreSQL and resumes via Celery. |
| `control_end` | None | Terminates workflow branch execution gracefully. |
