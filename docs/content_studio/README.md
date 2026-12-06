# Content Studio & Social Media Scheduler (`apps.content_studio`)

## Overview
The Content Studio & Social Media Scheduler module enables multi-tenant businesses on SocialReach AI to plan, draft, preview, review/approve, schedule, publish, and analyze organic social media posts across **Facebook Pages** and **Instagram Professional** (`BUSINESS` / `CREATOR`) accounts.

## Supported Channels & Formats
| Platform | Supported Media Formats | OAuth Publishing Permission |
|---|---|---|
| **Facebook Pages** | `TEXT`, `LINK`, `IMAGE`, `CAROUSEL` (2–10 photos), `VIDEO` | `pages_manage_posts` (+ `CREATE_CONTENT` / `MANAGE` Page task) |
| **Instagram Professional** | `IMAGE`, `CAROUSEL` (2–10 items), `VIDEO` / `REEL` | `instagram_content_publish` (Facebook Login) or `instagram_business_content_publish` (Instagram Login) |

> **Note:** Instagram Professional API does not support text-only or clickable link feed posts, and Personal Instagram accounts are excluded with explicit capability guidance.

## Module Navigation
- **Overview Dashboard**: `/business/content-studio/`
- **Interactive Calendar**: `/business/content-studio/calendar/` (Month / Week / Day / List views + drag-and-drop rescheduling)
- **Post Composer**: `/business/content-studio/composer/`
- **Posts & Queue**: `/business/content-studio/drafts/`
- **Media Library**: `/business/content-studio/media/`
- **Templates & Hashtags**: `/business/content-studio/templates/`
- **Social Accounts**: `/business/content-studio/accounts/`
- **Analytics & Insights**: `/business/content-studio/analytics/`
- **Governance Settings**: `/business/content-studio/settings/`
- **Super Admin Oversight**: `/superadmin/content-studio/`

## Documentation Index
- [Architecture](architecture.md)
- [Social Account Connection](social-account-connection.md)
- [Content Calendar](content-calendar.md)
- [Post Composer](post-composer.md)
- [Media Library](media-library.md)
- [Facebook Publishing](facebook-publishing.md)
- [Instagram Publishing](instagram-publishing.md)
- [Scheduling & Queue](scheduling-and-queue.md)
- [Approval Workflow](approval-workflow.md)
- [Analytics & Insights](analytics.md)
- [Security](security.md)
- [Testing](testing.md)
- [Production Checklist](production-checklist.md)
