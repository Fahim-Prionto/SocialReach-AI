# SocialReach AI — Automation Security & Tenancy Isolation

## 1. Multi-Tenant Boundary Enforcement

The Automation Engine operates in a zero-trust multi-tenant environment:

1. **Explicit Business Scoping**:
   - Every lookup on `Workflow`, `WorkflowExecution`, `WorkflowNode`, and `WorkflowSchedule` requires `business=request.business`.
   - Accessing a workflow ID belonging to another business raises a `PermissionDenied` (HTTP 403) or `Http404` exception.
2. **Context Resolution Guardrails**:
   - The variable interpolation engine (`WorkflowContextService`) inspects path tokens before evaluation.
   - Any path referencing Python internals (such as `__class__`, `__subclasses__`, `__mro__`, `eval`, `globals`) is immediately rejected and replaced with an empty string.
   - Callable methods are never invoked during variable interpolation.
3. **Execution Resource Quotas**:
   - `AutomationQuotaService` validates that tenants do not exceed their tier limits:
     - Maximum active workflows (e.g. Free: 3, Pro: 20, Enterprise: Unlimited).
     - Maximum nodes per workflow (e.g. 50).
     - Monthly execution quotas.
   - Exceeding quotas cleanly halts execution creation with descriptive error notifications.

---

## 2. Denial of Service (DoS) & Loop Prevention

1. **Cycle Detection**:
   - `WorkflowValidator` performs cycle detection on the graph prior to saving or activation.
   - Circular connections without delay boundaries are disallowed.
2. **Execution Step Cap**:
   - The execution engine tracks total executed steps. If a workflow exceeds 100 consecutive steps within a single run, it is terminated with an `OVERFLOW` warning to protect worker thread pools.
3. **Trigger Rate Limiting**:
   - Duplicate rapid events on the same conversation are throttled using `WorkflowTriggerEvent` idempotency checks.
