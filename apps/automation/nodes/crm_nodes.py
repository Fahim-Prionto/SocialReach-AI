"""
CRM Action Node Handlers for SocialReach AI Workflow Builder.
Performs tenant-scoped operations on contacts, tags, notes, and leads.
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from apps.automation.nodes.base import BaseNodeHandler, NodeResult
from apps.automation.services.workflow_context import WorkflowContextService
from apps.contacts.models import Contact

logger = logging.getLogger(__name__)


class CRMNodeHandler(BaseNodeHandler):
    """
    Executes CRM actions strictly scoped to the tenant business.
    """

    def execute(self, context: Dict[str, Any]) -> NodeResult:
        ntype = self.node_type
        contact_id = context.get('contact', {}).get('id')
        contact = None
        if contact_id:
            contact = Contact.objects.filter(pk=contact_id, business=self.business).first()

        # 1. Add Tag
        if ntype == 'crm.add_tag':
            raw_tag = self.config.get('tag', 'VIP')
            rendered_tag = WorkflowContextService.render_template(raw_tag, context).strip()
            if contact and rendered_tag:
                existing_tags = [t.strip() for t in (contact.tags or '').split(',') if t.strip()]
                if rendered_tag not in existing_tags:
                    existing_tags.append(rendered_tag)
                    contact.tags = ", ".join(existing_tags)
                    contact.save(update_fields=['tags', 'updated_at'])
                context['contact']['tags'] = existing_tags

            return NodeResult(
                success=True,
                output_port='default',
                outputs={'tag_added': rendered_tag},
            )

        # 2. Remove Tag
        if ntype == 'crm.remove_tag':
            tag_to_remove = self.config.get('tag', '').strip()
            if contact and tag_to_remove:
                existing_tags = [t.strip() for t in (contact.tags or '').split(',') if t.strip()]
                new_tags = [t for t in existing_tags if t.lower() != tag_to_remove.lower()]
                contact.tags = ", ".join(new_tags)
                contact.save(update_fields=['tags', 'updated_at'])
                context['contact']['tags'] = new_tags

            return NodeResult(
                success=True,
                output_port='default',
                outputs={'tag_removed': tag_to_remove},
            )

        # 3. Create or Promote Lead
        if ntype in ('crm.create_lead', 'crm.update_lead'):
            target_status = self.config.get('status', Contact.Status.LEAD)
            if contact:
                contact.status = target_status
                contact.save(update_fields=['status', 'updated_at'])
                context['contact']['status'] = target_status

            return NodeResult(
                success=True,
                output_port='default',
                outputs={'lead_status': target_status},
            )

        # 4. Add Note
        if ntype == 'crm.add_note':
            note_text = WorkflowContextService.render_template(self.config.get('note', ''), context)
            if contact and note_text:
                existing_notes = contact.notes or ""
                contact.notes = f"{existing_notes}\n[Automation]: {note_text}".strip()
                contact.save(update_fields=['notes', 'updated_at'])

            return NodeResult(
                success=True,
                output_port='default',
                outputs={'note': note_text},
            )

        return NodeResult(success=True, output_port='default', outputs={})
