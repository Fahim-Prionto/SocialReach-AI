# SocialReach AI — Visual Workflow Builder User Guide

## 1. Introduction

The **SocialReach AI Visual Workflow Builder** provides an intuitive drag-and-drop canvas for building intelligent customer automation flows without writing any code.

Access the Workflow Builder:
- Navigate to **Business Dashboard** > **Automations** (`/business/automation/`).
- Click **Create Workflow** or select one of the **Pre-Built Templates**.
- Click **Open Canvas** to access the visual builder.

---

## 2. Interface Anatomy

The builder is organized into three primary sections:
1. **Left Node Palette**:
   - Categorized library containing Triggers, Condition blocks, AI & RAG operators, Messaging actions, CRM & Contact tools, Team Handover, and Flow Controls.
   - Click or drag any block onto the canvas.
2. **Center Canvas**:
   - Infinite pan and zoom grid.
   - Interactive nodes with input ports (top) and output ports (bottom).
   - Dynamic SVG Bézier curved connection cables linking nodes.
   - Controls: Zoom In (`+`), Zoom Out (`-`), Reset View, Auto-Layout, Test Run, and Save.
3. **Right Configuration Inspector**:
   - Selecting any node opens its configuration drawer.
   - Allows fine-tuning prompt templates, condition operators, variable placeholders, and delay timeouts.

---

## 3. Working with Variables

You can personalize automated responses and dynamic routing using double curly-brace placeholders:

| Variable | Resolves To | Example |
|---|---|---|
| `{{contact.name}}` | Contact full name | "Hello {{contact.name}}!" -> "Hello John Doe!" |
| `{{contact.email}}` | Contact email address | "johndoe@example.com" |
| `{{contact.phone}}` | Contact phone number | "+1234567890" |
| `{{message.text}}` | The incoming customer message text | "I need pricing details" |
| `{{conversation.channel}}` | Originating channel | "WHATSAPP", "FACEBOOK", "INSTAGRAM" |
| `{{ai.answer}}` | Grounded answer from Knowledge Base RAG | AI synthesized response |
| `{{ai.sentiment}}` | Sentiment detected by AI | "POSITIVE", "NEGATIVE", "NEUTRAL" |
| `{{ai.urgency}}` | Urgency score assessed by AI | "HIGH", "MEDIUM", "LOW" |

---

## 4. Building Your First Workflow

1. **Choose a Trigger**:
   - Drag a `New Inbound Message` trigger to the canvas.
   - In the inspector, choose channel filters (or apply to all channels).
2. **Add an AI Intent / Sentiment Check**:
   - Connect the trigger's bottom port to an `AI Sentiment & Urgency` node.
3. **Branch with Conditions**:
   - Add a `Condition Branch` node.
   - Set rule: `ai.sentiment == NEGATIVE` or `ai.urgency == HIGH`.
4. **Define Paths**:
   - Connect the `true` port to a `Team Handover` node to alert a live human agent.
   - Connect the `false` port to an `AI Knowledge Base Query` node to provide an automated FAQ answer.
5. **Validate & Activate**:
   - Click **Test Run** to simulate an execution with sample payload.
   - Review step outputs.
   - Toggle status from `Draft` to `Active` and click **Save Workflow**.
