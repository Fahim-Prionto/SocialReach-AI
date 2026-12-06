# Content Studio Production Deployment Checklist

1. **HTTPS Public Media URL**: Configure `SITE_URL` or `CONTENT_STUDIO_PUBLIC_MEDIA_BASE_URL` with a valid public `https://` origin (or S3/CDN `DEFAULT_FILE_STORAGE`) so Instagram Content Publishing servers can fetch media URLs.
2. **Meta App Review & Scopes**: Ensure your Meta App has Advanced Access for `pages_manage_posts`, `pages_read_engagement`, `instagram_content_publish` (Facebook Login), and/or `instagram_business_content_publish` (Instagram Login).
3. **Celery Worker & Beat**: Run both Celery worker and Celery Beat in production so `content-studio-check-scheduled`, `content-studio-recover-stalled`, and `content-studio-sync-insights` execute continuously against PostgreSQL and Redis.
4. **Media Upload Limits**: Verify Nginx/Gunicorn `client_max_body_size` accommodates up to 100 MB video uploads (`MEDIA_VIDEO_MAX_BYTES`) cleanly.
5. **Reconciliation Monitoring**: Periodically inspect `/superadmin/content-studio/` for any `UNKNOWN` ambiguous-timeout targets requiring manual verification before operator retry.
6. **Migrations & System Check**: Run `python manage.py migrate --check` and `python manage.py check --deploy` before rollout.
