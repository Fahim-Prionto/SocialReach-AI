"""
URLs for SocialReach AI Knowledge Base.
"""
from django.urls import path
from apps.knowledge_base import views

urlpatterns = [
    # Dashboard & Sources
    path('', views.kb_dashboard_view, name='business_knowledge_base'),
    path('sources/', views.kb_sources_list_view, name='kb_sources_list'),
    path('sources/<int:source_id>/delete/', views.kb_source_delete_view, name='kb_source_delete'),
    path('sources/<int:source_id>/reindex/', views.kb_source_reindex_view, name='kb_source_reindex'),

    # FAQs
    path('faqs/', views.kb_faqs_view, name='kb_faqs'),
    path('faqs/create/', views.kb_faq_create_view, name='kb_faq_create'),
    path('faqs/<int:item_id>/edit/', views.kb_faq_edit_view, name='kb_faq_edit'),
    path('faqs/<int:item_id>/delete/', views.kb_faq_delete_view, name='kb_faq_delete'),
    path('faqs/export/', views.kb_faqs_export_csv, name='kb_faqs_export'),
    path('faqs/import/', views.kb_faqs_import_csv, name='kb_faqs_import'),

    # Products
    path('products/', views.kb_products_view, name='kb_products'),
    path('products/create/', views.kb_product_create_view, name='kb_product_create'),
    path('products/<int:item_id>/edit/', views.kb_product_edit_view, name='kb_product_edit'),
    path('products/<int:item_id>/delete/', views.kb_product_delete_view, name='kb_product_delete'),
    path('products/export/', views.kb_products_export_csv, name='kb_products_export'),
    path('products/import/', views.kb_products_import_csv, name='kb_products_import'),

    # Services
    path('services/', views.kb_services_view, name='kb_services'),
    path('services/create/', views.kb_service_create_view, name='kb_service_create'),
    path('services/<int:item_id>/edit/', views.kb_service_edit_view, name='kb_service_edit'),
    path('services/<int:item_id>/delete/', views.kb_service_delete_view, name='kb_service_delete'),

    # Policies
    path('policies/', views.kb_policies_view, name='kb_policies'),
    path('policies/create/', views.kb_policy_create_view, name='kb_policy_create'),
    path('policies/<int:item_id>/edit/', views.kb_policy_edit_view, name='kb_policy_edit'),
    path('policies/<int:item_id>/delete/', views.kb_policy_delete_view, name='kb_policy_delete'),

    # Documents
    path('documents/', views.kb_documents_view, name='kb_documents'),
    path('documents/upload/', views.kb_document_upload_view, name='kb_document_upload'),
    path('documents/<int:doc_id>/delete/', views.kb_document_delete_view, name='kb_document_delete'),
    path('documents/<int:doc_id>/reindex/', views.kb_document_reindex_view, name='kb_document_reindex'),

    # Websites
    path('websites/', views.kb_websites_view, name='kb_websites'),
    path('websites/create/', views.kb_website_create_view, name='kb_website_create'),

    # Testing & Settings & History
    path('testing/', views.kb_testing_view, name='kb_testing'),
    path('settings/', views.kb_settings_view, name='kb_settings'),
    path('history/', views.kb_history_view, name='kb_history'),
]
