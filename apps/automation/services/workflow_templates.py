"""
Workflow Templates Library for SocialReach AI.
Provides pre-built, production-ready workflow templates for common automation scenarios:
AI Customer Support, Welcome New Customer, Lead Qualification, Product Inquiry,
Human Handover, Follow-up Reminder, and Negative Sentiment Escalation.
"""
from __future__ import annotations

from typing import Any, Dict, List


class WorkflowTemplates:
    """Provides curated workflow templates that businesses can instantiate and customize."""

    @classmethod
    def get_all_templates(cls) -> List[Dict[str, Any]]:
        return [
            cls.get_template_ai_customer_support(),
            cls.get_template_welcome_customer(),
            cls.get_template_lead_qualification(),
            cls.get_template_product_inquiry(),
            cls.get_template_human_handover(),
            cls.get_template_followup_reminder(),
            cls.get_template_negative_sentiment_escalation(),
        ]

    @staticmethod
    def get_template_ai_customer_support() -> Dict[str, Any]:
        return {
            "template_id": "tpl_ai_support",
            "name": "AI Customer Support with RAG & Handover",
            "category": "Customer Support",
            "description": "Analyzes inbound messages, retrieves factual knowledge from your verified Knowledge Base, and dispatches grounded replies or hands over to a human agent.",
            "trigger_type": "trigger.new_message",
            "definition": {
                "nodes": [
                    {
                        "id": "node_trigger",
                        "type": "trigger.new_message",
                        "name": "New Inbound Message",
                        "position": {"x": 100, "y": 200},
                        "config": {"channels": ["WHATSAPP", "FACEBOOK", "INSTAGRAM"]},
                    },
                    {
                        "id": "node_analyze",
                        "type": "ai.analyze_message",
                        "name": "Analyze Intent & Sentiment",
                        "position": {"x": 350, "y": 200},
                        "config": {},
                    },
                    {
                        "id": "node_kb",
                        "type": "ai.search_knowledge",
                        "name": "Search Knowledge Base",
                        "position": {"x": 600, "y": 200},
                        "config": {"top_k": 4, "min_score": 0.65},
                    },
                    {
                        "id": "node_cond_grounding",
                        "type": "condition.rag_grounding",
                        "name": "Is Answer Grounded?",
                        "position": {"x": 850, "y": 200},
                        "config": {"minimum_status": "GROUNDED"},
                    },
                    {
                        "id": "node_reply",
                        "type": "messaging.send_reply",
                        "name": "Send Grounded Answer",
                        "position": {"x": 1150, "y": 100},
                        "config": {"message": "{{knowledge.answer}}"},
                    },
                    {
                        "id": "node_handover",
                        "type": "team.request_handover",
                        "name": "Request Human Handover",
                        "position": {"x": 1150, "y": 320},
                        "config": {"reason": "Customer inquiry could not be grounded in knowledge base."},
                    },
                ],
                "connections": [
                    {"source": "node_trigger", "target": "node_analyze", "source_output": "default"},
                    {"source": "node_analyze", "target": "node_kb", "source_output": "default"},
                    {"source": "node_kb", "target": "node_cond_grounding", "source_output": "default"},
                    {"source": "node_cond_grounding", "target": "node_reply", "source_output": "true"},
                    {"source": "node_cond_grounding", "target": "node_handover", "source_output": "false"},
                ],
            },
        }

    @staticmethod
    def get_template_welcome_customer() -> Dict[str, Any]:
        return {
            "template_id": "tpl_welcome_new",
            "name": "Welcome New Customer & Onboarding",
            "category": "Lead Generation",
            "description": "Detects first-time contacts, greets them with a personalized welcome message, and applies a 'New Customer' tag.",
            "trigger_type": "trigger.new_message",
            "definition": {
                "nodes": [
                    {
                        "id": "node_trigger",
                        "type": "trigger.new_message",
                        "name": "Inbound Message",
                        "position": {"x": 100, "y": 200},
                        "config": {},
                    },
                    {
                        "id": "node_is_new",
                        "type": "condition.contact_is_new",
                        "name": "Is Contact New?",
                        "position": {"x": 350, "y": 200},
                        "config": {},
                    },
                    {
                        "id": "node_welcome_msg",
                        "type": "messaging.send_reply",
                        "name": "Send Welcome Message",
                        "position": {"x": 650, "y": 120},
                        "config": {"message": "Hello {{contact.name}}! Welcome to {{business.name}}. How can we assist you today?"},
                    },
                    {
                        "id": "node_tag",
                        "type": "crm.add_tag",
                        "name": "Tag as New Customer",
                        "position": {"x": 920, "y": 120},
                        "config": {"tag": "New Customer"},
                    },
                ],
                "connections": [
                    {"source": "node_trigger", "target": "node_is_new", "source_output": "default"},
                    {"source": "node_is_new", "target": "node_welcome_msg", "source_output": "true"},
                    {"source": "node_welcome_msg", "target": "node_tag", "source_output": "default"},
                ],
            },
        }

    @staticmethod
    def get_template_lead_qualification() -> Dict[str, Any]:
        return {
            "template_id": "tpl_lead_qualification",
            "name": "Automated Lead Qualification & Assignment",
            "category": "Sales & CRM",
            "description": "Identifies purchase intent, qualifies the prospect using AI analysis, creates a CRM lead, and assigns it to a sales team member.",
            "trigger_type": "trigger.intent_detected",
            "definition": {
                "nodes": [
                    {
                        "id": "node_trigger",
                        "type": "trigger.intent_detected",
                        "name": "Purchase Intent Detected",
                        "position": {"x": 100, "y": 200},
                        "config": {"intents": ["purchase", "quote", "pricing", "order"]},
                    },
                    {
                        "id": "node_qualify",
                        "type": "ai.qualify_lead",
                        "name": "Qualify Prospect with AI",
                        "position": {"x": 350, "y": 200},
                        "config": {},
                    },
                    {
                        "id": "node_crm_lead",
                        "type": "crm.create_lead",
                        "name": "Create or Promote Lead",
                        "position": {"x": 600, "y": 200},
                        "config": {"status": "LEAD"},
                    },
                    {
                        "id": "node_assign",
                        "type": "crm.assign_lead",
                        "name": "Assign to Sales Agent",
                        "position": {"x": 850, "y": 200},
                        "config": {},
                    },
                    {
                        "id": "node_notify",
                        "type": "messaging.send_internal_notification",
                        "name": "Alert Sales Team",
                        "position": {"x": 1100, "y": 200},
                        "config": {"title": "New Qualified Lead", "message": "Lead {{contact.name}} has been assigned."},
                    },
                ],
                "connections": [
                    {"source": "node_trigger", "target": "node_qualify", "source_output": "default"},
                    {"source": "node_qualify", "target": "node_crm_lead", "source_output": "default"},
                    {"source": "node_crm_lead", "target": "node_assign", "source_output": "default"},
                    {"source": "node_assign", "target": "node_notify", "source_output": "default"},
                ],
            },
        }

    @staticmethod
    def get_template_product_inquiry() -> Dict[str, Any]:
        return {
            "template_id": "tpl_product_inquiry",
            "name": "Product & Pricing Catalog Assistant",
            "category": "E-Commerce",
            "description": "Triggers on product catalog keywords, searches product information, and automatically responds with accurate details.",
            "trigger_type": "trigger.keyword_detected",
            "definition": {
                "nodes": [
                    {
                        "id": "node_trigger",
                        "type": "trigger.keyword_detected",
                        "name": "Keyword Detected",
                        "position": {"x": 100, "y": 200},
                        "config": {"keywords": "price, cost, product, stock, catalog, buy"},
                    },
                    {
                        "id": "node_search",
                        "type": "ai.search_knowledge",
                        "name": "Search Product Catalog",
                        "position": {"x": 350, "y": 200},
                        "config": {"top_k": 3, "min_score": 0.60},
                    },
                    {
                        "id": "node_generate",
                        "type": "ai.generate_reply",
                        "name": "Generate Product Reply",
                        "position": {"x": 600, "y": 200},
                        "config": {},
                    },
                    {
                        "id": "node_reply",
                        "type": "messaging.send_reply",
                        "name": "Send Product Details",
                        "position": {"x": 850, "y": 200},
                        "config": {},
                    },
                ],
                "connections": [
                    {"source": "node_trigger", "target": "node_search", "source_output": "default"},
                    {"source": "node_search", "target": "node_generate", "source_output": "default"},
                    {"source": "node_generate", "target": "node_reply", "source_output": "default"},
                ],
            },
        }

    @staticmethod
    def get_template_human_handover() -> Dict[str, Any]:
        return {
            "template_id": "tpl_human_handover",
            "name": "Immediate Human Agent Escalation",
            "category": "Customer Support",
            "description": "Detects customer requests for human assistance, mutes automated bot replies, escalates priority, and alerts staff.",
            "trigger_type": "trigger.keyword_detected",
            "definition": {
                "nodes": [
                    {
                        "id": "node_trigger",
                        "type": "trigger.keyword_detected",
                        "name": "Human Request Keyword",
                        "position": {"x": 100, "y": 200},
                        "config": {"keywords": "agent, human, person, representative, talk to someone, মানুষ"},
                    },
                    {
                        "id": "node_handover",
                        "type": "team.request_handover",
                        "name": "Handover to Human Agent",
                        "position": {"x": 350, "y": 200},
                        "config": {"reason": "Customer explicitly requested a human representative."},
                    },
                    {
                        "id": "node_reply",
                        "type": "messaging.send_reply",
                        "name": "Acknowledge Request",
                        "position": {"x": 600, "y": 120},
                        "config": {"message": "I'm connecting you with a team member right away. Someone will be with you shortly!"},
                    },
                    {
                        "id": "node_notify",
                        "type": "team.notify_admin",
                        "name": "Notify Business Admin",
                        "position": {"x": 600, "y": 280},
                        "config": {"message": "Urgent: Customer requested human agent."},
                    },
                ],
                "connections": [
                    {"source": "node_trigger", "target": "node_handover", "source_output": "default"},
                    {"source": "node_handover", "target": "node_reply", "source_output": "default"},
                    {"source": "node_handover", "target": "node_notify", "source_output": "default"},
                ],
            },
        }

    @staticmethod
    def get_template_followup_reminder() -> Dict[str, Any]:
        return {
            "template_id": "tpl_followup_reminder",
            "name": "24-Hour Customer Satisfaction Check",
            "category": "Retention",
            "description": "Waits 24 hours after a conversation is resolved, checks customer status, and notifies team or dispatches satisfaction follow-up.",
            "trigger_type": "trigger.status_changed",
            "definition": {
                "nodes": [
                    {
                        "id": "node_trigger",
                        "type": "trigger.status_changed",
                        "name": "Conversation Resolved",
                        "position": {"x": 100, "y": 200},
                        "config": {"status": "RESOLVED"},
                    },
                    {
                        "id": "node_delay",
                        "type": "control.delay",
                        "name": "Wait 24 Hours",
                        "position": {"x": 350, "y": 200},
                        "config": {"duration": 24, "unit": "hours"},
                    },
                    {
                        "id": "node_notify",
                        "type": "team.notify_admin",
                        "name": "Review Follow-up Check",
                        "position": {"x": 600, "y": 200},
                        "config": {"message": "24 hours elapsed since Conv #{{conversation.id}} resolution. Ready for satisfaction review."},
                    },
                ],
                "connections": [
                    {"source": "node_trigger", "target": "node_delay", "source_output": "default"},
                    {"source": "node_delay", "target": "node_notify", "source_output": "default"},
                ],
            },
        }

    @staticmethod
    def get_template_negative_sentiment_escalation() -> Dict[str, Any]:
        return {
            "template_id": "tpl_sentiment_escalation",
            "name": "Angry / Negative Sentiment Escalation",
            "category": "Customer Support",
            "description": "Instantly intercepts angry or frustrated customer sentiment, raises ticket priority to URGENT, alerts managers, and halts automated responses.",
            "trigger_type": "trigger.sentiment_detected",
            "definition": {
                "nodes": [
                    {
                        "id": "node_trigger",
                        "type": "trigger.sentiment_detected",
                        "name": "Negative Sentiment Detected",
                        "position": {"x": 100, "y": 200},
                        "config": {"sentiments": ["NEGATIVE", "FRUSTRATED"]},
                    },
                    {
                        "id": "node_handover",
                        "type": "team.request_handover",
                        "name": "Escalate to Human Supervisor",
                        "position": {"x": 350, "y": 200},
                        "config": {"reason": "Customer expressed negative/frustrated sentiment."},
                    },
                    {
                        "id": "node_reply",
                        "type": "messaging.send_reply",
                        "name": "Send Empathetic Apology",
                        "position": {"x": 600, "y": 120},
                        "config": {"message": "We truly apologize for any inconvenience. I have alerted our senior support team, and a representative will assist you immediately."},
                    },
                    {
                        "id": "node_notify",
                        "type": "team.notify_admin",
                        "name": "Alert Manager (High Priority)",
                        "position": {"x": 600, "y": 280},
                        "config": {"message": "High Priority Alert: Frustrated customer in Conv #{{conversation.id}}."},
                    },
                ],
                "connections": [
                    {"source": "node_trigger", "target": "node_handover", "source_output": "default"},
                    {"source": "node_handover", "target": "node_reply", "source_output": "default"},
                    {"source": "node_handover", "target": "node_notify", "source_output": "default"},
                ],
            },
        }
