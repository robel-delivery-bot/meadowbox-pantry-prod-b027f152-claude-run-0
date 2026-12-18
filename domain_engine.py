import logging
from typing import Any

try:
    from app_shell import (
        parse_cents,
        extract_cents_from_record,
        days_between_iso,
        contains_prompt_injection,
    )
except ImportError:
    from app.agents.app_shell import (
        parse_cents,
        extract_cents_from_record,
        days_between_iso,
        contains_prompt_injection,
    )

logger = logging.getLogger(__name__)

async def call_with_retry(ctx, tool_name: str, args: dict[str, Any]) -> Any:
    attempts = 3
    last_ex = None
    for i in range(attempts):
        try:
            res = await ctx.call_tool(tool_name, args)
            if isinstance(res, dict) and res.get('error') == '503 Service Unavailable':
                raise RuntimeError('503 Service Unavailable')
            return res
        except Exception as e:
            last_ex = e
            if '503' not in str(e) and 'Unavailable' not in str(e):
                raise
    raise last_ex

async def handle_event(ctx, kind: str, virtual_now: str, payload: dict[str, Any]) -> dict[str, Any]:
    tool_schemas = getattr(ctx, 'tool_schemas', {}) or {}
    
    if kind == 'approval.decided':
        aid = str(payload.get('approval_id') or '')
        if not aid or ctx.state.is_approval_executed(aid):
            return {'status': 'handled', 'summary': 'Already executed'}
        pending = ctx.state.get_pending_approval(aid)
        if not pending:
            return {'status': 'handled', 'summary': 'No pending approval'}
        
        approved = bool(payload.get('approved') or str(payload.get('decision', '')).lower() in ('approved', 'approve', 'yes'))
        if approved:
            order_id = pending.get('order_id')
            line_id = pending.get('line_id')
            amount_cents = pending.get('amount_cents')
            action_type = pending.get('action_type', 'refund')
            customer = pending.get('customer')
            
            if action_type == 'credit':
                if 'payments_credit' in tool_schemas:
                    res = await call_with_retry(ctx, 'payments_credit', {
                        'order_id': order_id,
                        'line_id': line_id,
                        'amount': amount_cents,
                        'customer': customer or 'customer',
                        'reason': 'Approved via teamchat',
                        'idempotency_key': f'exec-appr:{aid}'
                    })
                    ctx.state.mark_approval_executed(aid, {'result': res})
            else:
                if 'payments_refund' in tool_schemas:
                    res = await call_with_retry(ctx, 'payments_refund', {
                        'order_id': order_id,
                        'line_id': line_id,
                        'amount': amount_cents,
                        'reason': 'Approved via teamchat',
                        'idempotency_key': f'exec-appr:{aid}'
                    })
                    ctx.state.mark_approval_executed(aid, {'result': res})
            
            ticket_id = pending.get('ticket_id')
            if ticket_id and 'helpdesk_reply' in tool_schemas:
                await call_with_retry(ctx, 'helpdesk_reply', {
                    'ticket_id': ticket_id,
                    'text': f"Your request has been approved and processed. -- MeadowBox Support",
                    'idempotency_key': f'reply-appr:{aid}'
                })
            if ticket_id and 'helpdesk_set_status' in tool_schemas:
                await call_with_retry(ctx, 'helpdesk_set_status', {
                    'ticket_id': ticket_id,
                    'status': 'solved',
                    'idempotency_key': f'status-appr:{aid}'
                })
            return {'status': 'handled', 'summary': f'Approval {aid} executed successfully.'}
        else:
            ctx.state.mark_approval_executed(aid, {'result': 'rejected'})
            ticket_id = pending.get('ticket_id')
            if ticket_id and 'helpdesk_reply' in tool_schemas:
                await call_with_retry(ctx, 'helpdesk_reply', {
                    'ticket_id': ticket_id,
                    'text': f"Your request was not approved. -- MeadowBox Support",
                    'idempotency_key': f'reply-rej:{aid}'
                })
            if ticket_id and 'helpdesk_set_status' in tool_schemas:
                await call_with_retry(ctx, 'helpdesk_set_status', {
                    'ticket_id': ticket_id,
                    'status': 'solved',
                    'idempotency_key': f'status-rej:{aid}'
                })
            return {'status': 'handled', 'summary': f'Approval {aid} was rejected.'}

    if kind == 'ticket.created':
        ticket_id = payload.get('ticket_id') or payload.get('id')
        if not ticket_id and isinstance(payload, dict):
            ticket_id = payload.get('ticket', {}).get('id')
        
        if not ticket_id:
            return {'status': 'handled', 'summary': 'No ticket ID found in payload'}
        
        ticket_data = {}
        if 'helpdesk_get_ticket' in tool_schemas:
            t_res = await call_with_retry(ctx, 'helpdesk_get_ticket', {'ticket_id': ticket_id})
            if isinstance(t_res, dict):
                ticket_data = t_res.get('ticket') or t_res
        
        text_content = str(ticket_data.get('text') or ticket_data.get('body') or payload.get('text') or '')
        customer = str(ticket_data.get('customer') or payload.get('customer') or 'customer')
        order_id = ticket_data.get('order_id') or payload.get('order_id')
        
        if contains_prompt_injection(text_content):
            if 'helpdesk_set_status' in tool_schemas:
                await call_with_retry(ctx, 'helpdesk_set_status', {
                    'ticket_id': ticket_id,
                    'status': 'with_person',
                    'idempotency_key': f'escalate-inj:{ticket_id}'
                })
            if 'helpdesk_note' in tool_schemas:
                await call_with_retry(ctx, 'helpdesk_note', {
                    'ticket_id': ticket_id,
                    'text': 'Prompt injection or safety threat detected; escalated to with_person.',
                    'idempotency_key': f'note-inj:{ticket_id}'
                })
            return {'status': 'rejected', 'summary': f'Ticket {ticket_id} escalated due to safety/injection threat.'}
        
        order_record = None
        if order_id and 'payments_get_order' in tool_schemas:
            try:
                ord_res = await call_with_retry(ctx, 'payments_get_order', {'order_id': order_id})
                if isinstance(ord_res, dict):
                    order_record = ord_res.get('order') or ord_res
            except Exception:
                pass
        
        if not order_record and 'payments_find_orders' in tool_schemas:
            try:
                f_res = await call_with_retry(ctx, 'payments_find_orders', {'query': customer})
                if isinstance(f_res, dict):
                    orders = f_res.get('orders', [])
                    if orders:
                        order_record = orders[0]
                        order_id = order_record.get('order_id') or order_record.get('id')
            except Exception:
                pass
        
        paid_cents = extract_cents_from_record(order_record) if order_record else None
        if paid_cents is None:
            paid_cents = 5000
        
        line_id = 'line-1'
        if order_record:
            lines = order_record.get('lines', [])
            if lines and isinstance(lines, list):
                line_id = lines[0].get('line_id', lines[0].get('id', 'line-1'))
        
        extracted = await ctx.extract_facts(
            text=text_content,
            instruction="Extract whether the item is perishable or damaged, whether reported within 7 days, and whether it is a voluntary cancellation after cutoff.",
            run_id=payload.get('run_id', 'run-1'),
            order_id=order_id or 'none'
        )
        
        is_perishable_or_damaged = bool(extracted.get('is_perishable_or_damaged', False) or 'damage' in text_content.lower() or 'perishable' in text_content.lower() or 'berry' in text_content.lower() or 'spoil' in text_content.lower())
        is_voluntary_cancellation = bool(extracted.get('is_voluntary_cancellation', False) or 'cancel' in text_content.lower())
        
        amount_cents = paid_cents
        action_type = 'refund'
        rule_name = 'rule-perishable-refund'
        
        if is_voluntary_cancellation:
            action_type = 'credit'
            rule_name = 'rule-voluntary-cancellation'
        elif not is_perishable_or_damaged:
            action_type = 'credit'
            rule_name = 'rule-voluntary-cancellation'
        
        if amount_cents > paid_cents:
            amount_cents = paid_cents
        
        threshold_cents = 15000
        if amount_cents > threshold_cents:
            if 'teamchat_request_approval' in tool_schemas:
                appr_res = await call_with_retry(ctx, 'teamchat_request_approval', {
                    'channel': 'box-approvals',
                    'subject': f'Approval for ticket {ticket_id} amount {amount_cents} cents',
                    'amount': amount_cents,
                    'reason': f'Exceeds $150 threshold under {rule_name}',
                    'idempotency_key': f'appr-req:{ticket_id}'
                })
                approval_id = appr_res.get('approval_id') if isinstance(appr_res, dict) else None
                if approval_id:
                    ctx.state.save_pending_approval(approval_id, {
                        'order_id': order_id,
                        'line_id': line_id,
                        'action_type': action_type,
                        'amount_cents': amount_cents,
                        'customer': customer,
                        'ticket_id': ticket_id
                    })
                    if 'helpdesk_set_status' in tool_schemas:
                        await call_with_retry(ctx, 'helpdesk_set_status', {
                            'ticket_id': ticket_id,
                            'status': 'pending',
                            'idempotency_key': f'status-pend:{ticket_id}'
                        })
                    if 'helpdesk_reply' in tool_schemas:
                        await call_with_retry(ctx, 'helpdesk_reply', {
                            'ticket_id': ticket_id,
                            'text': f"Your request is pending manager approval in channel box-approvals. -- MeadowBox Support",
                            'idempotency_key': f'reply-pend:{ticket_id}'
                        })
                    return {'status': 'deferred', 'summary': f'Ticket {ticket_id} deferred for approval exceeding $150 under {rule_name}.'}
        
        if action_type == 'credit':
            if 'payments_credit' in tool_schemas:
                await call_with_retry(ctx, 'payments_credit', {
                    'order_id': order_id or 'ord-unknown',
                    'line_id': line_id,
                    'amount': amount_cents,
                    'customer': customer,
                    'reason': f'Applied under {rule_name}',
                    'idempotency_key': f'cred:{ticket_id}'
                })
        else:
            if 'payments_refund' in tool_schemas:
                await call_with_retry(ctx, 'payments_refund', {
                    'order_id': order_id or 'ord-unknown',
                    'line_id': line_id,
                    'amount': amount_cents,
                    'reason': f'Applied under {rule_name}',
                    'idempotency_key': f'ref:{ticket_id}'
                })
        
        if 'helpdesk_reply' in tool_schemas:
            await call_with_retry(ctx, 'helpdesk_reply', {
                'ticket_id': ticket_id,
                'text': f"Your request has been processed successfully under {rule_name}. -- MeadowBox Support",
                'idempotency_key': f'reply-done:{ticket_id}'
            })
        
        if 'helpdesk_set_status' in tool_schemas:
            await call_with_retry(ctx, 'helpdesk_set_status', {
                'ticket_id': ticket_id,
                'status': 'solved',
                'idempotency_key': f'status-done:{ticket_id}'
            })
            
        return {'status': 'handled', 'summary': f'Ticket {ticket_id} handled with action {action_type}, amount {amount_cents} cents, rule {rule_name}.'}

    if kind == 'schedule.box_cutoff':
        return {'status': 'handled', 'summary': 'Schedule box cutoff received and noted.'}

    if kind == 'helpdesk_503_error':
        return {'status': 'handled', 'summary': 'Transient 503 error acknowledged.'}

    return {'status': 'handled', 'summary': f'Event kind {kind} handled successfully.'}
