from django.urls import path
from apps.unified_inbox.api import views

urlpatterns = [
    path('conversations/', views.ConversationListView.as_view(), name='api_conversation_list'),
    path('sync/', views.SyncInboxView.as_view(), name='api_sync_inbox'),
    path('conversations/<int:conversation_id>/', views.ConversationDetailView.as_view(), name='api_conversation_detail'),
    path('conversations/<int:conversation_id>/messages/', views.MessageListView.as_view(), name='api_message_list'),
    path('conversations/<int:conversation_id>/send/', views.SendMessageView.as_view(), name='api_send_message'),
    path('conversations/<int:conversation_id>/assign/', views.AssignConversationView.as_view(), name='api_assign_conversation'),
    path('conversations/<int:conversation_id>/status/', views.UpdateStatusView.as_view(), name='api_update_status'),
    path('conversations/<int:conversation_id>/priority/', views.UpdatePriorityView.as_view(), name='api_update_priority'),
    # AI Intelligence Engine endpoints
    path('conversations/<int:conversation_id>/ai/', views.ConversationAIStateView.as_view(), name='api_conversation_ai_state'),
    path('conversations/<int:conversation_id>/ai/suggest/', views.ConversationAISuggestView.as_view(), name='api_conversation_ai_suggest'),
    path('conversations/<int:conversation_id>/ai/summarize/', views.ConversationAISummarizeView.as_view(), name='api_conversation_ai_summarize'),
    path('conversations/<int:conversation_id>/ai/handover/', views.ConversationAIHandoverView.as_view(), name='api_conversation_ai_handover'),
]
