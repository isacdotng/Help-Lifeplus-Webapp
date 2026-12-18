# HELP-LIFEPLUS one-payment funding flow

This document describes automated enrollment when `HELP_LIFEPLUS_ENROLLMENT_REQUIRED=True` (the default). Earlier manual-ledger and per-contribution instructions are legacy-only.

## Approved amounts and stages

- A person pays one NGN 2,800 fee before approval. NGN 1,000 is recorded as administration funds; NGN 1,800 is recorded as programme funds. Paystack's collection fee is charged against the administration side.
- One verified payment creates one member ledger and nine NGN 200 reserved credits. These are internal allocations from the NGN 1,800 programme share, not separate NGN 200 membership fees or additional member payments. Credit 1 is released on entering Manager; one more is released on entering each later contributory stage.
- Feeder is non-contributory. `hlp_seed_stages` creates missing stages with approved gross, deduction and net values. Existing rows are preserved. Before enrollment, an operator may run `python manage.py hlp_seed_stages --apply-approved-policy`; this refuses to change policy once progress or payouts exist.
- White Diamond gross is NGN 13,107,200 (65,536 × NGN 200), deduction NGN 1,008,000 and net NGN 12,099,200. Total net across the nine contributory stages is NGN 66,948,000. Stage deductions remain in programme funds, not administration funds.
- Checkout refuses to initialize until the fee, credit amount, nine stage counts and approved payout figures match this policy. Do not change these figures after enrollment without a separate migration and financial review.

## Enrollment and allocation

The membership form loads active Nigerian NUBAN banks from Paystack and resolves the chosen bank code and ten-digit account number on the server. The returned account name is saved instead of a member-entered name. If Paystack cannot resolve details, the applicant can save a draft, including the uploaded photo, and retry; drafts cannot start checkout. A resolved name that differs from the registered name does not delay payment, membership approval or ledger activation, but payout approval and marking paid are blocked until an admin records a bank-name review note and clears the hold. Existing applications retain their prior bank details and are marked as not checked by this new flow.

1. The server stores a unique initiated charge and initializes one Paystack checkout URL. The browser follows that URL instead of opening a second inline transaction. A definite 4xx rejection marks the attempt failed so recovery does not retry a transaction that never opened; a timeout or server error stays initiated for reconciliation.
2. The callback, signed Paystack `charge.success` webhook, and scheduled recovery command share one verifier. They check status, reference, NGN currency, 280,000 kobo amount, application and user metadata. A successful verification records the processing fee, approves membership, creates one ledger, reserves nine credits and releases the first in a database transaction. Replaying it creates nothing new. A second successful payment is flagged for refund review. Configure `PAYSTACK_WEBHOOK_SECRET` and the HTTPS `/members/payment/webhook/` URL in the matching Paystack test/live mode.
3. Released credits go to the oldest eligible active progress record across all stages, ordered by `(entered_at, id)`. A source cannot fund itself or contribute twice to one beneficiary at the same stage. With no eligible recipient, the credit remains pending and its cash remains reserved.
4. A stage completes after its required number of contributions from distinct members. A pending payout is created and the ledger advances immediately. Approval and payment remain manual.
5. The callback drains up to 100 pending credits. Run `python manage.py hlp_maintenance` every 15 minutes to recover missed payments, drain credits and send due notification emails. The recovery command checks initiated charges between five minutes and seven days old in fair retry order; unresolved charges remain initiated for later checks. Investigate older charges manually. Monitor duration as enrollment scales because global FIFO uses one workflow lock.

## Internal liquidity and exceptions

`python manage.py hlp_fund_status` reports recorded programme cash, unspent credit reserve, unpaid payouts and surplus, plus gross administration allocation, Paystack collection fees and administration net before other costs. Payout approval and marking paid require its gross amount to be backed by confirmed allocated credits and require nonnegative programme surplus. These are **book balances**, not proof that Paystack has settled or the bank holds the money. Reconcile daily. Payout transfer charges and operating expenses must not be taken from reserved programme credits.

Open disputes freeze the affected ledger and exclude its charge from available programme cash. A confirmed reversal suspends it and cancels unused credits without deleting contributions already made to others. Used credits and paid payouts require manual reconciliation. Record an evidence reference with `python manage.py hlp_reconcile_charge --reference PAYMENT_REF --status disputed|confirmed|reversed --case-reference CASE_REF --actor ADMIN_USERNAME`. A disputed charge may be restored after provider confirmation. Duplicate payments require a separately reviewed refund; this command does not issue refunds.

## Release checks

- Apply migrations and check the deployment's actual migration history before accepting payments.
- Review stage values in Django admin. Confirm Paystack live authorization, webhook delivery, missed-callback recovery, fee reporting, settlement account, refund handling and bank reconciliation in staging. An initiated charge that repeatedly fails verification still requires investigation.
- Verify the maintenance cron, SMTP notification handler and retry alerts in the actual deployment. `CLOUDINARY_URL` is required when `DJANGO_DEBUG=False`; check a real Cloudinary upload and move any existing local media separately.
- Set `HELP_LIFEPLUS_CONTRIBUTION_AMOUNT=200.00` and NGN in every deployed service.
- Distinct membership is enforced by account/member ID, not government identity or KYC; multiple accounts for one real person remain a fraud risk.
- Zero-growth, five-member slow-growth and 40-member cohort tests check accounting and FIFO safety, not economic viability or production throughput.
