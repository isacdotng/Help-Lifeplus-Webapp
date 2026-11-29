# HELP-LIFEPLUS implementation handoff

Updated 2026-09-27, branch `help-lifeplus`.

The optional programme is one package containing seven Django apps. Host authentication, membership, savings, loans and UI remain in the monolith. See [installation and integration contracts](help_lifeplus_installation.md) and [the user-flow walkthrough](help_lifeplus_user_flow.md).

## Architecture changes

- Ledger admin creation uses the domain service; ownership edits and deletion are disabled.
- Contributions require the configured exact amount, a payment reference, a stable key and management confirmation or a verification adapter.
- Conflicting request replays are rejected and bank references cannot fund multiple contributions.
- A database workflow lock serializes strict FIFO allocation and progression, including reciprocal allocations and last-slot races.
- Creation, activation and new allocations re-read eligibility. Ineligible beneficiaries are skipped.
- Manual paid transitions require a payment reference; automated adapters must confirm a result and deduplicate by the stable payout reference.
- Notifications are stored transactionally in an outbox, attempted after commit and retried with `hlp_deliver_notifications`.
- Management endpoints now call ledger creation and contribution services; payout endpoints validate JSON object payloads.
- One enablement setting controls plugin app registration, routes and host dashboard content.
- Templates ship within the plugin, and `pyproject.toml` builds a reusable wheel.
- Host migrations are preserved from the available history and tracked along with plugin migrations. Builds only apply migrations. Existing deployments must compare applied history before adoption.
- Herald uses its legacy AutoField schema; tests disable production HTTP redirects.
- The host phone field supports 20 characters, matching the fix on `master`.

## Verification and data boundaries

Verification uses in-memory SQLite and a disposable local PostgreSQL server, including real concurrency and migration-upgrade tests. The upgrade test preserves historical contributions without inventing payment references. Fresh-process checks verify host operation with plugin imports unavailable. A separately installed wheel is tested against an alternative member model.

Verified on 2026-09-27: all 140 tests passed on PostgreSQL; SQLite passed 136 tests with the four PostgreSQL-only concurrency tests skipped. The complete migration drift check passed, and the wheel's alternate-host flow completed ledger creation, four contributions, approval and paid confirmation using the alternate member model.

The repository's development database and production databases have not been migrated by this work. Apply committed migrations to the intended environment as a release operation.

## Deployment configuration still required

1. Set the approved positive `HELP_LIFEPLUS_CONTRIBUTION_AMOUNT`.
2. Review all stage contribution counts, gross amounts, deductions and net payouts.
3. Either operate the explicit management-only manual confirmation workflow or implement the bank/payment adapters and verify their idempotency behavior.
4. Configure notification delivery/templates and schedule `hlp_deliver_notifications` against the same database.
5. Use PostgreSQL for concurrent writers. The global FIFO lock prioritizes correctness over write throughput.
6. Apply migrations after comparing the target's historical generated migrations with the committed graph.

No real monetary amounts, provider credentials, scheduled jobs or transfers were configured by this implementation. Contribution progression still represents programme events; the financial policy and accounting reconciliation remain the operator's responsibility.
