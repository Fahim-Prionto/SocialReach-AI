# Approval Workflow & Governance (`ContentApprovalService`)

## Lifecycle States
- `DRAFT` -> `PENDING_APPROVAL` -> `APPROVED` -> `SCHEDULED` -> `PUBLISHING` -> `PUBLISHED` / `PARTIALLY_PUBLISHED` / `FAILED`
- Reviewers may also transition `PENDING_APPROVAL` -> `CHANGES_REQUESTED` or `REJECTED`.

## Governance Rules
1. **Approval Requirement**: Configured per tenant in `ContentStudioSettings.require_approval` (and automatically enforced for AI-generated drafts unless overridden by workflow). Posts requiring approval cannot be scheduled or published until `approval_status == APPROVED`.
2. **Separation of Duties**: When `ContentStudioSettings.require_separation_of_duties=True` (default), `approve_post()` raises `PermissionDenied` if `post.created_by_id == approver.id` (unless platform superuser).
3. **Edit Invalidation**: Modifying caption, hashtags, or link URL on an `APPROVED` post increments `content_version` and resets `approval_status` back to `PENDING`, creating a `SocialPostApproval(action='APPROVAL_INVALIDATED')` record.
4. **Audit Trail**: Every submission, approval, change request, rejection, and invalidation creates immutable `SocialPostApproval` and `SocialPostEvent` rows recording actor, timestamp, `content_version_reviewed`, and content snapshots.
