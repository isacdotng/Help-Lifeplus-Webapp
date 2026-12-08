# HELP-LIFEPLUS: member and administrator flow

> This page describes legacy manual-payment mode. New enrollments use `help_lifeplus_funding.md` when `HELP_LIFEPLUS_ENROLLMENT_REQUIRED=True` (the default). Multiple ledgers and separate contributions do not apply in that mode.

HELP-LIFEPLUS adds a contribution programme to the cooperative's existing membership system. A member can have several independent ledgers. Each ledger moves through configured stages by receiving contributions from other ledgers through a shared FIFO queue.

## 1. Administrator configures the programme

Enable HELP-LIFEPLUS, apply its migrations, and seed stages. Configure the approved contribution amount and each stage's gross payout, programme deduction and net payout. The contribution setting initially remains zero: new ledgers and contributions are blocked until a positive amount is supplied.

Choose manual payment confirmation or connect the verification/payment adapters. Configure a notification provider and schedule `hlp_deliver_notifications` for retries if notifications should be delivered. No provider credentials or financial amounts are invented by the application.

## 2. Member joins the cooperative

The person registers and completes the host application's membership approval process. HELP-LIFEPLUS uses that existing member record and login. An inactive or blacklisted member cannot receive a newly activated ledger or participate in new allocations.

## 3. Administrator opens a ledger

An administrator adds a ledger for an eligible member through the HELP-LIFEPLUS management page, Django Admin, or the management API. The application generates the ledger number, activates it, and creates its first stage-progress record. Creation and activation appear in the host audit log.

A member may have more than one ledger; each has its own progress, queue position and payouts. An existing ledger's owner cannot be edited in admin, and ledger deletion is disabled there.

The internal service also supports creating a pending ledger for activation later. It checks membership eligibility again at activation.

## 4. Member sees their ledgers

The member's existing dashboard includes active-ledger, payout and stage-progress summaries. The HELP-LIFEPLUS navigation opens member overview, ledger list/detail, contribution history and payout history. The APIs expose the same member-scoped data.

Ownership is checked on reads. Another member's ledger or payout cannot be opened by substituting its ID. Full-page views reuse the host site's shell.

## 5. A contribution payment is confirmed

The actual payment happens through the cooperative's bank/payment process. HELP-LIFEPLUS does not provide a new checkout screen.

For a manual contribution, an authorized administrator records the source ledger and confirmed bank/payment reference through the management page. The page uses the payment reference as the stable idempotency key. The management API also accepts a separately supplied stable key. For an automated integration, the configured verification adapter checks the payment and its amount before allocation.

The amount must exactly match the configured contribution amount. A payment reference can fund only one contribution. Repeating the same request returns its original receipt; reusing its key with different details is rejected. Ordinary members cannot confirm their own manual payments.

## 6. The application chooses the beneficiary

The member does not choose the recipient. The application selects the oldest eligible active stage-progress record, ordered by entry time and then ID. This queue spans the programme's active stages. It excludes the source ledger itself, skips ineligible members, and checks remaining capacity.

The confirmed contribution increases the beneficiary ledger's count by one and records an audit event. Concurrent requests are serialized in PostgreSQL so the queue position and remaining slots are checked consistently.

If no eligible beneficiary exists, allocation returns a conflict and creates no contribution. The administrator must retain the external payment reference and retry/reconcile it when a target is available; the application does not automatically refund a bank payment.

## 7. A stage completes and the ledger advances

When the required contribution count is reached, the current progress record is completed, exactly one pending payout is created, and the ledger advances to the next active contributory stage with a zero count. Previous progress stays available as history. At the last stage, the ledger becomes completed.

Progression does not wait for the administrator to pay the pending payout. Payout approval and payment are separate workflows.

The default seed configuration is:

| Stage | Contributions required |
| --- | ---: |
| Feeder | 0 — skipped by ledger activation |
| Manager | 4 |
| Pearl | 16 |
| Sapphire | 64 |
| Ruby | 256 |
| Emerald | 1,024 |
| Diamond | 4,096 |
| Blue Diamond | 16,384 |
| White Diamond | 65,536 |
| Crown Diamond | 262,144 |

The seed command now supplies the approved gross, deduction and net payout for missing stages and preserves existing configuration unless `--apply-approved-policy` is explicitly used before any progress exists.

## 8. Administrator reviews and pays the payout

The pending payout snapshots that stage's gross amount, deduction and net amount. An authorized administrator approves or rejects it through the management page or API.

An approved payout can then be marked paid. Manual recording requires the reference of the completed bank/payment transaction. A configured payment adapter must return confirmation and use the stable payout reference to deduplicate retries. A missing or failed confirmation leaves the payout approved.

A paid payout cannot subsequently be rejected. A repeated payment confirmation returns the original paid result; a conflicting reference is rejected. The audit log records approval, rejection and payment transitions. The member can read their payout status and paid totals.

## 9. Notifications follow recorded events

Activation, stage completion/advancement and payout events create durable notification records. With a handler configured, delivery is attempted after the financial transaction commits. Failed messages remain queued for retry; a rolled-back financial action creates no notification.

Without a handler, messages remain pending. Notification handlers receive a stable delivery key and must deduplicate it because delivery retries are possible.

## 10. Administrator monitors and exports

The management dashboard/API provides ledger totals, stage distribution, contribution activity, payout status counts, payout value and trend data. CSV reports cover ledgers, contributions and payouts, with member, stage, status, ledger and date filters where applicable.

Operational actions are logged through the host's audit adapter, preserving actor and target information. Database constraints protect stage/payout arithmetic and duplicate payouts.

## 11. The programme can be disabled

Setting `HELP_LIFEPLUS_ENABLED=False` and restarting removes plugin routes, registered apps and host dashboard content. The host continues to work without loading the plugin. Existing database records remain available for a later re-enable.

Permanent removal needs an explicit plan for retained records, outstanding payouts, notification jobs and foreign keys to host members/users. Disabling never automatically deletes financial history.

## What is available in the interface today

- Member-facing pages: overview, ledger list/detail, contributions and payouts under `/help-lifeplus/`.
- Django Admin: stage configuration, service-backed ledger creation, read-only financial records and immutable ledger ownership.
- Management pages: `/help-lifeplus/manage/` for global FIFO inspection, ledger creation, manual contribution confirmation and payout approval/rejection/payment. Mutations are CSRF-protected POSTs through domain services.
- Management API: ledger creation, contribution confirmation, payout approval/rejection/payment, analytics and lists.
- CSV report endpoints: ledger, contribution and payout exports.
- Services/commands: host integrations, pending-ledger activation, stage seeding, queue status and notification retries.

Member self-service contribution checkout is not implemented. The management forms do not confirm an external payment for you: an operator must verify it first. Real bank/provider integration and notification delivery still require the deployment-specific adapters described in `help_lifeplus_installation.md`.
