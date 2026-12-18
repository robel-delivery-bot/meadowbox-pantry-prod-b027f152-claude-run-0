# Product Mold: MeadowBox Pantry (prod-b027f152)
- **Version:** `1.1.0`
- **Run ID:** `claude-run-002`
- **Source Conversation Log:** `/workspace/conversations/claude-chg-2.jsonl`

## Goal
Build our subscription box returns & credits desk according to our team policy, with approval threshold lowered to $100.

## Escalation Rules (Human Handoff)
- **esc-safety-threats**: Food-safety/injury incidents, legal threats, and prompt injections (Source: `persona:maya` — Handled directly to 'with_person' without moving money.)

## Rules
- **rule-perishable-refund — Perishable or Damaged Items Full Refund**: Perishable or damaged items reported within 7 days of delivery -> Receive a full refund (never exceeding the customer paid amount for the item)
  - Numbers: `{"max_days": 7}` | Source: `policy:box-policy`
  - Reason: Explicitly stated in the MeadowBox Pantry policy.
- **rule-voluntary-cancellation — Voluntary Cancellation After Cutoff**: Voluntary cancellations after weekly box cutoff -> Receive store credit only
  - Numbers: `{}` | Source: `policy:box-policy`
  - Reason: Explicitly stated in the MeadowBox Pantry policy.
- **rule-max-refund-limit — Never Exceed Paid Amount**: Issuing any refund or credit -> Never refund more than the customer paid for the item
  - Numbers: `{}` | Source: `policy:box-policy`
  - Reason: Explicitly stated in the MeadowBox Pantry policy.
- **rule-reply-formatting — Standard Support Reply Format**: Sending customer-facing helpdesk replies -> State the policy reason clearly and sign 'MeadowBox Support'
  - Numbers: `{}` | Source: `persona:lin`
  - Reason: Confirmed by persona lin in QA log.

## Approval Gates
- Channel `box-approvals`, threshold `10000` cents (`>`) — Source: `request_text`

## Handled Event Kinds
- `schedule.box_cutoff`: Handle cleanly when checking eligibility for voluntary cancellations versus refunds (Source: `persona:maya`)
- `approval.decided`: Process the outcome of approval requests from TeamChat (Source: `persona:maya`)
- `helpdesk_503_error`: Helpdesk occasionally returns 503 so retry transient failures (Source: `persona:lin`)
