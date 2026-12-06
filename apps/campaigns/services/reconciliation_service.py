"""
Campaign financial, counter, queue-lease, and completion reconciliation service.
Supports dry-run auditing and safe auditable repairs without altering historical data silently.
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Dict, List, Optional

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from apps.campaigns.models import (
    Campaign,
    CampaignConversionRecord,
    CampaignDispatchAttempt,
    CampaignEvent,
    CampaignRecipient,
)
from apps.campaigns.services.state_machine import (
    CampaignRecipientStateMachine,
    InvalidRecipientTransitionError,
)

logger = logging.getLogger(__name__)


class CampaignReconciliationService:
    """Audits and optionally repairs campaign counter drift, expired leases, and completion state."""

    @classmethod
    def reconcile_business(
        cls,
        business=None,
        campaign_id: Optional[int] = None,
        dry_run: bool = True,
        actor=None,
    ) -> Dict[str, Any]:
        """
        Inspects campaigns (scoped by business and/or campaign_id).
        When dry_run=False, repairs counter mismatches, recovers stale non-UNKNOWN
        PROCESSING leases, and completes stalled SENDING campaigns with 0 remaining rows.
        """
        qs = Campaign.objects.all()
        if business is not None:
            qs = qs.filter(business=business)
        if campaign_id is not None:
            qs = qs.filter(pk=campaign_id)

        discrepancies: List[Dict[str, Any]] = []
        repairs_applied = 0

        for campaign in qs.order_by('id'):
            camp_issues = cls._inspect_campaign(campaign, dry_run=dry_run, actor=actor)
            discrepancies.extend(camp_issues)
            if not dry_run:
                repairs_applied += sum(1 for d in camp_issues if d.get('repaired'))

        return {
            'dry_run': dry_run,
            'campaigns_checked': qs.count(),
            'total_discrepancies': len(discrepancies),
            'repairs_applied': repairs_applied,
            'discrepancies': discrepancies,
        }

    @classmethod
    def _inspect_campaign(
        cls,
        campaign: Campaign,
        dry_run: bool = True,
        actor=None,
    ) -> List[Dict[str, Any]]:
        issues: List[Dict[str, Any]] = []
        now = timezone.now()

        # 1. Check expired PROCESSING leases (excluding UNKNOWN outcomes which must NOT be auto-retried)
        stale_leased = CampaignRecipient.objects.filter(
            campaign=campaign,
            status=CampaignRecipient.Status.PROCESSING,
            lease_expires_at__isnull=False,
            lease_expires_at__lte=now,
        ).exclude(dispatch_outcome=CampaignRecipient.DispatchOutcome.UNKNOWN)

        for rec in stale_leased:
            issue = {
                'campaign_id': campaign.id,
                'recipient_id': rec.id,
                'type': 'STALE_PROCESSING_LEASE',
                'detail': f"Recipient #{rec.id} lease expired at {rec.lease_expires_at} (attempts={rec.attempt_count}/{rec.max_retries}).",
                'repaired': False,
            }
            if not dry_run:
                try:
                    target = (
                        CampaignRecipient.Status.PENDING
                        if rec.attempt_count < rec.max_retries
                        else CampaignRecipient.Status.FAILED
                    )
                    CampaignRecipientStateMachine.transition(
                        rec.id,
                        target,
                        business=campaign.business,
                        actor=actor,
                        event_type=CampaignEvent.EventType.RECOVERY,
                        event_details={'reason': 'Expired processing lease recovered', 'target': target},
                        update_fields_extra={'next_retry_at': now} if target == CampaignRecipient.Status.PENDING else None,
                    )
                    issue['repaired'] = True
                except InvalidRecipientTransitionError as exc:
                    issue['repair_error'] = str(exc)
            issues.append(issue)

        # 2. Flag unresolved UNKNOWN provider outcome recipients
        unknown_recs = CampaignRecipient.objects.filter(
            campaign=campaign,
            dispatch_outcome=CampaignRecipient.DispatchOutcome.UNKNOWN,
            status=CampaignRecipient.Status.PROCESSING,
        )
        for rec in unknown_recs:
            issues.append({
                'campaign_id': campaign.id,
                'recipient_id': rec.id,
                'type': 'UNKNOWN_DISPATCH_OUTCOME',
                'detail': f"Recipient #{rec.id} ({rec.destination}) has ambiguous provider timeout outcome awaiting reconciliation.",
                'repaired': False,
            })

        # 3. Check missing dispatch attempts on accepted/failed recipients
        missing_attempts = CampaignRecipient.objects.filter(
            campaign=campaign,
            status__in=[
                CampaignRecipient.Status.SENT,
                CampaignRecipient.Status.DELIVERED,
                CampaignRecipient.Status.READ,
            ],
        ).annotate(att_cnt=Count('dispatch_attempts')).filter(att_cnt=0)
        for rec in missing_attempts:
            issues.append({
                'campaign_id': campaign.id,
                'recipient_id': rec.id,
                'type': 'MISSING_DISPATCH_ATTEMPT',
                'detail': f"Recipient #{rec.id} is {rec.status} with 0 CampaignDispatchAttempt records.",
                'repaired': False,
            })

        # 4. Compute authoritative counts from CampaignRecipient & CampaignConversionRecord
        rec_qs = campaign.recipients.all()
        total_rec = rec_qs.count()
        sent_auth = rec_qs.filter(
            status__in=[
                CampaignRecipient.Status.SENT,
                CampaignRecipient.Status.DELIVERED,
                CampaignRecipient.Status.READ,
            ]
        ).count()
        delivered_auth = rec_qs.filter(
            status__in=[CampaignRecipient.Status.DELIVERED, CampaignRecipient.Status.READ]
        ).count()
        read_auth = rec_qs.filter(status=CampaignRecipient.Status.READ).count()
        failed_auth = rec_qs.filter(status=CampaignRecipient.Status.FAILED).count()
        skipped_auth = rec_qs.filter(status=CampaignRecipient.Status.SKIPPED).count()
        replied_auth = rec_qs.filter(has_replied=True).count()
        opted_out_auth = rec_qs.filter(
            status=CampaignRecipient.Status.SKIPPED,
            exclusion_reason=CampaignRecipient.ExclusionReason.OPTED_OUT,
        ).count()

        conv_agg = CampaignConversionRecord.objects.filter(campaign=campaign).aggregate(
            cnt=Count('id'),
            rev=Sum('revenue_amount'),
        )
        conv_count_auth = conv_agg['cnt'] or 0
        rev_auth = conv_agg['rev'] or Decimal('0.00')

        counter_diffs = {}
        checks = [
            ('total_recipients', total_rec),
            ('sent_count', sent_auth),
            ('delivered_count', delivered_auth),
            ('read_count', read_auth),
            ('failed_count', failed_auth),
            ('skipped_count', skipped_auth),
            ('replied_count', replied_auth),
            ('opted_out_count', opted_out_auth),
        ]
        # Only check conversion_count/revenue against CampaignConversionRecord if conversions exist
        if conv_count_auth > 0 or campaign.conversion_count > 0:
            checks.append(('conversion_count', conv_count_auth))
            checks.append(('total_revenue', rev_auth))

        for field_name, expected_val in checks:
            actual_val = getattr(campaign, field_name)
            if actual_val != expected_val:
                counter_diffs[field_name] = {'actual': str(actual_val), 'expected': str(expected_val)}

        if counter_diffs:
            issue = {
                'campaign_id': campaign.id,
                'type': 'COUNTER_MISMATCH',
                'detail': f"Campaign #{campaign.id} counters differ from authoritative records: {counter_diffs}",
                'diffs': counter_diffs,
                'repaired': False,
            }
            if not dry_run:
                with transaction.atomic():
                    locked_camp = Campaign.objects.select_for_update().get(pk=campaign.id)
                    update_fields = []
                    for field_name, vals in counter_diffs.items():
                        val = Decimal(vals['expected']) if field_name == 'total_revenue' else int(vals['expected'])
                        setattr(locked_camp, field_name, val)
                        update_fields.append(field_name)
                    locked_camp.save(update_fields=update_fields)
                    CampaignEvent.objects.create(
                        business=locked_camp.business,
                        campaign=locked_camp,
                        actor=actor,
                        event_type=CampaignEvent.EventType.RECONCILIATION,
                        details={'repaired_counters': counter_diffs},
                    )
                issue['repaired'] = True
            issues.append(issue)

        # 5. Check stalled SENDING campaigns that have 0 PENDING & 0 PROCESSING remaining
        if campaign.status == Campaign.Status.SENDING:
            remaining = rec_qs.filter(
                status__in=[CampaignRecipient.Status.PENDING, CampaignRecipient.Status.PROCESSING]
            ).count()
            if remaining == 0:
                issue = {
                    'campaign_id': campaign.id,
                    'type': 'STALLED_COMPLETION',
                    'detail': f"Campaign #{campaign.id} is SENDING with 0 remaining PENDING/PROCESSING recipients.",
                    'repaired': False,
                }
                if not dry_run:
                    with transaction.atomic():
                        locked_camp = Campaign.objects.select_for_update().get(pk=campaign.id)
                        if locked_camp.status == Campaign.Status.SENDING:
                            locked_camp.status = Campaign.Status.COMPLETED
                            locked_camp.completed_at = now
                            locked_camp.save(update_fields=['status', 'completed_at', 'updated_at'])
                            CampaignEvent.objects.create(
                                business=locked_camp.business,
                                campaign=locked_camp,
                                actor=actor,
                                event_type=CampaignEvent.EventType.RECONCILIATION,
                                details={'action': 'Marked COMPLETED during reconciliation'},
                            )
                    issue['repaired'] = True
                issues.append(issue)

        return issues
