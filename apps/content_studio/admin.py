"""Django Admin registrations for Content Studio models."""
from django.contrib import admin

from apps.content_studio.models import (
    ContentStudioSettings,
    HashtagCollection,
    SocialContentCategory,
    SocialContentTemplate,
    SocialMediaAsset,
    SocialMediaFolder,
    SocialPost,
    SocialPostApproval,
    SocialPostEvent,
    SocialPostInsight,
    SocialPostTarget,
    SocialPublishingAttempt,
)


@admin.register(ContentStudioSettings)
class ContentStudioSettingsAdmin(admin.ModelAdmin):
    list_display = ('business', 'require_approval', 'require_separation_of_duties', 'default_timezone', 'is_publishing_suspended')
    list_filter = ('require_approval', 'is_publishing_suspended')
    search_fields = ('business__name',)


@admin.register(SocialContentCategory)
class SocialContentCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'business', 'color', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('name', 'business__name')


@admin.register(SocialMediaFolder)
class SocialMediaFolderAdmin(admin.ModelAdmin):
    list_display = ('name', 'business', 'created_by', 'created_at')
    search_fields = ('name', 'business__name')


@admin.register(SocialMediaAsset)
class SocialMediaAssetAdmin(admin.ModelAdmin):
    list_display = ('id', 'original_filename', 'business', 'media_type', 'file_size', 'is_archived', 'created_at')
    list_filter = ('media_type', 'is_archived')
    search_fields = ('title', 'original_filename', 'business__name')


@admin.register(HashtagCollection)
class HashtagCollectionAdmin(admin.ModelAdmin):
    list_display = ('name', 'business', 'category', 'updated_at')
    search_fields = ('name', 'business__name')


@admin.register(SocialContentTemplate)
class SocialContentTemplateAdmin(admin.ModelAdmin):
    list_display = ('name', 'business', 'category', 'is_archived', 'updated_at')
    list_filter = ('is_archived',)
    search_fields = ('name', 'business__name')


class SocialPostTargetInline(admin.TabularInline):
    model = SocialPostTarget
    extra = 0
    readonly_fields = ('status', 'dispatch_outcome', 'provider_post_id', 'published_at')


@admin.register(SocialPost)
class SocialPostAdmin(admin.ModelAdmin):
    list_display = ('id', 'title', 'business', 'status', 'approval_status', 'scheduled_at', 'published_at')
    list_filter = ('status', 'approval_status', 'requires_approval')
    search_fields = ('title', 'base_caption', 'business__name')
    inlines = [SocialPostTargetInline]


@admin.register(SocialPostTarget)
class SocialPostTargetAdmin(admin.ModelAdmin):
    list_display = ('id', 'post', 'platform', 'media_format', 'status', 'dispatch_outcome', 'provider_post_id')
    list_filter = ('platform', 'status', 'dispatch_outcome')
    search_fields = ('post__title', 'provider_post_id', 'business__name')


@admin.register(SocialPublishingAttempt)
class SocialPublishingAttemptAdmin(admin.ModelAdmin):
    list_display = ('id', 'target', 'attempt_number', 'outcome', 'retry_decision', 'started_at')
    list_filter = ('outcome', 'retry_decision')


@admin.register(SocialPostApproval)
class SocialPostApprovalAdmin(admin.ModelAdmin):
    list_display = ('id', 'post', 'action', 'actor', 'content_version_reviewed', 'timestamp')
    list_filter = ('action',)


@admin.register(SocialPostEvent)
class SocialPostEventAdmin(admin.ModelAdmin):
    list_display = ('id', 'business', 'post', 'event_type', 'actor', 'timestamp')
    list_filter = ('event_type',)


@admin.register(SocialPostInsight)
class SocialPostInsightAdmin(admin.ModelAdmin):
    list_display = ('id', 'target', 'platform', 'metric_source', 'reach', 'engagement', 'retrieved_at')
    list_filter = ('platform', 'metric_source')
