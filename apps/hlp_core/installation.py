"""Install this domain package as a unit; Django app labels remain stable."""

PLUGIN_APPS = [
    "apps.hlp_core.apps.HLPCoreConfig",
    "apps.hlp_ledgers.apps.HLPLedgersConfig",
    "apps.hlp_contributions.apps.HLPContributionsConfig",
    "apps.hlp_payouts.apps.HLPPayoutsConfig",
    "apps.hlp_notifications.apps.HLPNotificationsConfig",
    "apps.hlp_reports.apps.HLPReportsConfig",
    "apps.hlp_api.apps.HLPAPIConfig",
]
