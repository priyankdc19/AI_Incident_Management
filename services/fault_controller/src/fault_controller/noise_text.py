"""Frozen text for background noise and decoy change events. Reviewed by hand; do not generate at
runtime. The leak-word test checks every string here.

Each change is (kind, description, actor), in the same shape as the demo app's own change events.
"""

ROUTINE_CHANGES: tuple[tuple[str, str, str], ...] = (
    ("deploy", "deploy: statements-service 3.8.2 (PDF footer wording)", "deploy-bot"),
    ("deploy", "deploy: notification-service 1.22.0 (email template refresh)", "deploy-bot"),
    ("deploy", "deploy: customer-portal 5.4.1 (accessibility fixes)", "deploy-bot"),
    ("deploy", "deploy: auth-gateway 2.11.3 (dependency updates)", "deploy-bot"),
    ("deploy", "deploy: reporting-ui 0.19.0 (new export button)", "deploy-bot"),
    ("deploy", "deploy: audit-exporter 1.6.4 (log format tweak)", "deploy-bot"),
    ("cert_rotation", "certificate rotated for portal.example.internal", "cert-manager"),
    ("cert_rotation", "certificate rotated for auth.example.internal", "cert-manager"),
    ("cert_rotation", "certificate rotated for reports.example.internal", "cert-manager"),
    ("scaling", "scaling: customer-portal replicas 3 -> 4", "autoscaler"),
    ("scaling", "scaling: customer-portal replicas 4 -> 3", "autoscaler"),
    ("scaling", "scaling: notification-service replicas 2 -> 3", "autoscaler"),
    ("scaling", "scaling: reporting-ui replicas 2 -> 1", "autoscaler"),
    ("rate_limit", "partner API quota for partner-17 raised to 600 requests/min", "platform-team"),
    ("rate_limit", "partner API quota for partner-04 lowered to 120 requests/min", "platform-team"),
    ("rate_limit", "login attempt quota per IP set to 20/min", "security-team"),
    ("config_change", "config update: email sender display name", "comms-team"),
    ("config_change", "config update: statement retention 84 -> 96 months", "compliance-team"),
    ("config_change", "config update: portal session banner text", "web-team"),
    ("network", "network policy updated for the reporting namespace", "platform-team"),
    ("network", "DNS TTL for portal.example.internal set to 300 s", "platform-team"),
    ("maintenance", "OS security patches applied to bastion hosts", "platform-team"),
    ("maintenance", "log retention for audit-exporter set to 30 days", "platform-team"),
    ("maintenance", "backup verification completed for the document store", "backup-bot"),
)

# Changes placed 1-5 minutes before a run: plausible, close to the affected services, and harmless.
DECOY_CHANGES: tuple[tuple[str, str, str], ...] = (
    ("config_change", "config update: logging settings", "config-sync"),
    ("config_change", "config update: cache settings", "config-sync"),
    ("config_change", "config update: http client settings", "config-sync"),
    ("deploy", "deploy: financial-api sidecar 1.4.2 (metrics exporter update)", "deploy-bot"),
    ("deploy", "deploy: worker base image refreshed (OS packages)", "deploy-bot"),
    ("maintenance", "scheduled database statistics refresh (ANALYZE)", "dba-team"),
    ("maintenance", "database minor version patch scheduled for next weekend", "dba-team"),
    ("network", "network policy updated for the payments namespace", "platform-team"),
    ("cert_rotation", "certificate rotated for api.example.internal", "cert-manager"),
    ("rate_limit", "partner API quota for partner-09 raised to 900 requests/min", "platform-team"),
)

# Flags no code path reads (see demo_app.seed.FEATURE_FLAGS). Toggling them changes nothing.
HARMLESS_FLAGS: tuple[str, ...] = (
    "new_statement_layout",
    "beta_dashboard_widgets",
    "async_audit_export",
    "extended_session_timeout",
    "compact_json_responses",
)
FLAG_ACTORS: tuple[str, ...] = ("web-team", "growth-team", "compliance-team")

# Ordinary client mistakes. Each produces one warning line in the API log and no other effect.
WARNING_REQUESTS: tuple[tuple[str, str, dict[str, object] | None], ...] = (
    ("GET", "/api/accounts/9999999/transactions", None),
    ("GET", "/api/financials/9999999", None),
    ("GET", "/api/fx/quote?from=USD&to=SEK&amount=10", None),
    ("GET", "/api/companies?limit=5000", None),
    ("GET", "/api/processing-jobs/99999999", None),
    ("POST", "/api/transfers", {"from_account_id": 1, "to_account_id": 501, "amount": "900000.00"}),
    ("POST", "/api/transfers", {"from_account_id": 1, "to_account_id": 2, "amount": "5.001"}),
)
