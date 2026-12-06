"""URL patterns for Content Studio & Social Media Scheduler."""
from django.urls import path
from apps.content_studio import views

urlpatterns = [
    # Dashboard
    path('', views.dashboard_view, name='business_content_studio'),
    path('dashboard/', views.dashboard_view, name='content_studio_dashboard'),

    # Interactive Calendar
    path('calendar/', views.calendar_view, name='content_studio_calendar'),
    path('calendar/reschedule/', views.calendar_reschedule_api, name='content_studio_calendar_reschedule'),

    # Post Composer & Lifecycle
    path('composer/', views.composer_view, name='content_studio_composer'),
    path('posts/<int:pk>/edit/', views.composer_view, name='content_studio_post_edit'),
    path('posts/<int:pk>/', views.post_detail_view, name='content_studio_post_detail'),
    path('posts/<int:pk>/submit-approval/', views.post_submit_approval_view, name='content_studio_post_submit_approval'),
    path('posts/<int:pk>/approve/', views.post_approve_view, name='content_studio_post_approve'),
    path('posts/<int:pk>/reject/', views.post_reject_view, name='content_studio_post_reject'),
    path('posts/<int:pk>/request-changes/', views.post_request_changes_view, name='content_studio_post_request_changes'),
    path('posts/<int:pk>/schedule/', views.post_schedule_view, name='content_studio_post_schedule'),
    path('posts/<int:pk>/publish-now/', views.post_publish_now_view, name='content_studio_post_publish_now'),
    path('posts/<int:pk>/cancel/', views.post_cancel_view, name='content_studio_post_cancel'),
    path('posts/<int:pk>/duplicate/', views.post_duplicate_view, name='content_studio_post_duplicate'),
    path('posts/<int:pk>/delete/', views.post_delete_view, name='content_studio_post_delete'),
    path('posts/<int:pk>/copy-to-campaign/', views.post_copy_to_campaign_view, name='content_studio_copy_to_campaign'),
    path('targets/<int:target_pk>/retry/', views.target_retry_view, name='content_studio_target_retry'),
    path('targets/<int:target_pk>/reconcile/', views.target_reconcile_view, name='content_studio_target_reconcile'),

    # Drafts & Status Queue
    path('drafts/', views.drafts_list_view, name='content_studio_drafts'),

    # Media Library
    path('media/', views.media_library_view, name='content_studio_media'),
    path('media/upload/', views.media_upload_view, name='content_studio_media_upload'),
    path('media/<int:pk>/serve/', views.media_serve_view, name='content_studio_media_serve'),
    path('media/deliver/<str:token>/', views.media_signed_deliver_view, name='content_studio_media_signed_deliver'),
    path('media/<int:pk>/delete/', views.media_delete_view, name='content_studio_media_delete'),
    path('media/folders/create/', views.folder_create_view, name='content_studio_folder_create'),

    # Templates & Hashtags
    path('templates/', views.template_list_view, name='content_studio_templates'),
    path('templates/new/', views.template_create_view, name='content_studio_template_create'),
    path('templates/<int:pk>/edit/', views.template_edit_view, name='content_studio_template_edit'),
    path('templates/<int:pk>/delete/', views.template_delete_view, name='content_studio_template_delete'),
    path('hashtags/create/', views.hashtag_collection_create_view, name='content_studio_hashtag_create'),

    # Social Accounts
    path('accounts/', views.accounts_view, name='content_studio_accounts'),
    path('accounts/<int:conn_pk>/refresh/', views.account_refresh_view, name='content_studio_account_refresh'),

    # Analytics
    path('analytics/', views.analytics_view, name='content_studio_analytics'),
    path('analytics/sync/', views.analytics_sync_view, name='content_studio_analytics_sync'),

    # Governance Settings & Categories
    path('settings/', views.settings_view, name='content_studio_settings'),
    path('settings/categories/create/', views.category_create_view, name='content_studio_category_create'),

    # AI Endpoints
    path('api/ai-caption/', views.api_ai_caption, name='content_studio_api_ai_caption'),
    path('api/ai-rewrite/', views.api_ai_rewrite, name='content_studio_api_ai_rewrite'),
    path('api/ai-hashtags/', views.api_ai_hashtags, name='content_studio_api_ai_hashtags'),
]
