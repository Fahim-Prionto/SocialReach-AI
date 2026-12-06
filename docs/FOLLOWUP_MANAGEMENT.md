# Follow-up Management — SocialReach AI CRM

## Overview

Follow-ups are scheduled actions to engage leads and customers. They ensure no lead goes cold and no customer is neglected.

## FollowUp Model Fields

| Field | Type | Description |
|-------|------|-------------|
| `customer` | FK→Customer | Target customer |
| `lead` | FK→Lead | Target lead (optional) |
| `assigned_to` | FK→User | Responsible team member |
| `followup_type` | CharField | CALL/EMAIL/MEETING/DEMO/PROPOSAL/VISIT/TASK/OTHER |
| `subject` | CharField | Brief title |
| `notes` | TextField | Detailed instructions |
| `due_date` | Date | Scheduled date |
| `due_time` | Time | Scheduled time (optional) |
| `status` | CharField | PENDING/COMPLETED/CANCELLED/RESCHEDULED |
| `priority` | CharField | LOW/NORMAL/HIGH/URGENT |
| `outcome` | TextField | Result notes (filled on completion) |
| `completed_at` | DateTime | Timestamp of completion |
| `completed_by` | FK→User | Who completed it |
| `reminder_sent` | Boolean | Whether reminder email was dispatched |

## Follow-up Status Flow

```
PENDING → COMPLETED (click Complete button)
        → CANCELLED
        → RESCHEDULED (edit due_date)
```

## Automated Reminders

The Celery task `send_followup_reminders` runs daily and:
1. Finds all PENDING follow-ups due today or overdue
2. Filters those where `reminder_sent = False`
3. Sends reminder emails to `assigned_to`
4. Sets `reminder_sent = True`

## Completing a Follow-up

1. Open follow-up detail or list page
2. Click **Complete**
3. Enter outcome notes (optional)
4. The status becomes COMPLETED and `completed_at` is recorded

## Priority Levels

| Priority | Use Case |
|----------|---------|
| LOW | Routine check-ins |
| NORMAL | Standard follow-ups |
| HIGH | Hot leads, time-sensitive |
| URGENT | Immediate action required |

## Upcoming Follow-ups Widget

The CRM Dashboard shows a widget with today's and upcoming follow-ups, sorted by due_date and priority.

## Linking Follow-ups

Follow-ups can be linked to:
- A **Customer** only (account management)
- A **Customer** and a **Lead** (pipeline follow-up)

This ensures they appear in both the customer timeline and the lead detail page.
