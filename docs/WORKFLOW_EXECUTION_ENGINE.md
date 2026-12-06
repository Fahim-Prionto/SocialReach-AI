# SocialReach AI — Workflow Execution Engine Architecture

## 1. Engine Core Overview

The `WorkflowExecutionEngine` (`apps/automation/services/workflow_executor.py`) is the centralized orchestrator responsible for compiling and executing workflow graphs.

### Execution Lifecycle

1. **Instantiation**: Loaded with a target `Workflow` instance, current `Business`, runtime context (`Conversation`, `Contact`, `Message`), and optional simulation flags.
2. **Execution Record Creation**: Atomically records a `WorkflowExecution` entry with state `RUNNING` in PostgreSQL.
3. **Trigger Node Resolution**: Identifies entry trigger nodes based on event type.
4. **Graph Traversal Loop**:
   - Maintains an execution queue initialized with the starting node.
   - For each node:
     - Fetches handler via `get_node_handler(node_type)`.
     - Executes node logic with isolated timeout and error handling.
     - Logs node execution in `WorkflowExecutionStep` with input parameters, output data, and execution duration.
     - Resolves downstream connection edges matching the node's output port.
     - Detects cycle limits to prevent infinite execution (maximum depth limit enforced).
5. **Completion / Suspension**:
   - If a `control_delay` node is encountered, creates a `WorkflowSchedule` record in PostgreSQL, marks execution as `PAUSED`, schedules a Celery resumption task (`resume_workflow_schedule_task`), and returns immediately to release worker threads.
   - If all paths reach termination, marks `WorkflowExecution` as `COMPLETED`.
   - If unhandled exceptions occur, marks execution as `FAILED` and records stack trace.

---

## 2. Durable Delay Resumption

Unlike in-memory delays (`time.sleep`) or basic Redis locks which are lost during server restarts, SocialReach AI employs a **two-tier durable delay architecture**:

```
[Workflow Node: control_delay (15 mins)]
                 |
                 v
   Insert into PostgreSQL Table:
   WorkflowSchedule (
       execution_id=123,
       resume_node_id='msg_followup',
       resume_at=NOW() + 15m,
       status='PENDING'
   )
                 |
                 v
   Dispatch Celery Task:
   resume_workflow_schedule_task.apply_async(eta=resume_at)
                 |
   [Worker process freed immediately]
                 |
   ... (Server reboot / worker restart safe) ...
                 |
                 v
   Celery fires task -> Verifies PostgreSQL schedule status ->
   Validates Human Handover Lock -> Resumes WorkflowExecutionEngine
```

If a Celery worker restarts, scheduled jobs stored in PostgreSQL are automatically recovered by periodic background polling or re-queued.

---

## 3. Human Handover (`HUMAN_ACTIVE`) Safeguard

A critical enterprise requirement is ensuring automated bots **never** speak over a human agent.

Whenever a node attempts to send an outbound message (`MessagingNodeHandler.execute()` or `resume_workflow_schedule_task`):
1. The engine checks the conversation's active state:
   ```python
   if state and state.control_mode == AIConversationState.ControlMode.HUMAN_ACTIVE:
       return NodeResult(
           status='SKIPPED',
           message='Skipped outbound message: Human agent is actively handling this conversation.'
       )
   ```
2. If human handover is active, the automated message is aborted, an audit log step is saved with status `SKIPPED`, and the customer is not disturbed.
