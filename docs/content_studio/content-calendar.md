# Content Calendar & Drag-and-Drop Scheduler

## Supported Views
Served by `ContentCalendarService.get_calendar_data()` at `/business/content-studio/calendar/`:
- **Month (`view=month`)**: Calendar grid padded to full weeks with Sunday start, color-coded category badges, platform icons, and `+` quick-create day links.
- **Week (`view=week`)**: 7-day breakdown starting Monday.
- **Day (`view=day`)**: Focused single-day schedule agenda.
- **List (`view=list`)**: Chronological 34-day rolling agenda.

## Timezone Normalization
All timestamps are persisted in PostgreSQL as UTC (`DateTimeField`). `ContentSchedulingService.normalize_scheduled_datetime()` interprets naive inputs in the selected `ZoneInfo` timezone (defaulting to `ContentStudioSettings.default_timezone` or `Business.timezone`) before converting to UTC. Calendar queries convert UTC dates back into the active display timezone (`?tz=...`).

## Drag-and-Drop Rescheduling
- Post pills whose status satisfies `SocialPost.can_reschedule` (`DRAFT`, `APPROVED`, `SCHEDULED`, `FAILED`) render with `draggable="true"` for authorized roles (`can_schedule_content`).
- Dropping a pill on another day sends an authenticated `POST` to `/business/content-studio/calendar/reschedule/` with CSRF verification.
- The endpoint validates tenant ownership, approval status, suspension state, and preserves the post's original local time-of-day on the new date.
- `PUBLISHED`, `PUBLISHING`, `PARTIALLY_PUBLISHED`, and `CANCELLED` posts cannot be dragged or rescheduled.
