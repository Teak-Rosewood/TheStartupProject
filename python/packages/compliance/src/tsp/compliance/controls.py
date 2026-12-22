"""The controls an auditor asks about, and where the evidence for each comes from.

``soc2`` are Trust Services Criteria ids (2017) and ``iso27001`` are ISO/IEC 27001:2022 Annex A
ids. The list covers what a product built on the kit can show from its own database and
repository. It is not the whole of either standard: policies, training, supplier reviews and
physical security are the company's to document, and the ones closest to the code are listed here
with ``manual`` set so they are not forgotten.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Control:
    id: str
    title: str
    soc2: tuple[str, ...]
    iso27001: tuple[str, ...]
    how: str  # what the kit already does
    collectors: tuple[str, ...] = ()  # evidence collectors that show it
    manual: str = ""  # what a person still has to do or show


CONTROLS: tuple[Control, ...] = (
    Control(
        "access-review",
        "Who has access, and with what role",
        ("CC6.1", "CC6.3"),
        ("A.5.15", "A.5.18"),
        "Organization roles are stored per member; staff roles come from the staff user pool.",
        ("org-members", "admin-actions"),
        "Review the groups of the staff user pool each period and record who reviewed them.",
    ),
    Control(
        "privileged-actions",
        "Staff and administrator actions are recorded",
        ("CC6.3", "CC7.2"),
        ("A.8.2", "A.8.15"),
        "Every change in the staff console needs a reason and writes an audit entry.",
        ("admin-actions", "access-changes"),
    ),
    Control(
        "audit-log",
        "Security events go to a log that cannot be edited",
        ("CC7.2", "CC7.3"),
        ("A.8.15", "A.8.16"),
        "The audit_log table rejects updates, deletes and truncation with a database trigger.",
        ("audit-summary", "database-controls"),
        "Name who reads the log and alerts, and how often.",
    ),
    Control(
        "tenant-isolation",
        "One customer cannot read another's data",
        ("CC6.1",),
        ("A.8.3",),
        "Row-level security in Postgres, with the app connecting as an ordinary role.",
        ("database-controls",),
    ),
    Control(
        "api-credentials",
        "API keys are issued with scopes and can be revoked",
        ("CC6.1", "CC6.2"),
        ("A.5.16", "A.5.17"),
        "Only a hash of each key is stored; keys carry scopes, expiry and last use.",
        ("api-keys",),
    ),
    Control(
        "authentication",
        "People are authenticated, with single sign-on where a customer asks",
        ("CC6.1",),
        ("A.8.5",),
        "Sign-in is handled by Amazon Cognito; organizations can require their own provider.",
        ("sso-connections",),
        "Show that multi-factor sign-in is required on the staff user pool.",
    ),
    Control(
        "vulnerabilities",
        "Code, dependencies and secrets are scanned",
        ("CC7.1",),
        ("A.8.8", "A.8.28"),
        "The security workflow runs secret, dependency and code scans on changes and weekly.",
        ("security-scans",),
        "Keep a note of each advisory you accept, with the reason and a review date.",
    ),
    Control(
        "backups",
        "Backups exist and restores are tested",
        ("A1.2", "A1.3"),
        ("A.8.13",),
        "Database backups are encrypted and versioned; a monthly workflow restores one.",
        ("backup-drills",),
        "A skipped drill is not evidence: connect the AWS account so that it runs.",
    ),
    Control(
        "privacy-requests",
        "People can export and delete their data",
        ("P4.3", "P5.1"),
        ("A.5.34", "A.8.10"),
        "Self-service export and deletion with a 30 day grace period.",
        ("data-requests",),
    ),
    Control(
        "consent",
        "Consent is recorded by document version",
        ("P2.1",),
        ("A.5.34",),
        "Each acceptance stores the user, document, version and time.",
        ("consents",),
    ),
    Control(
        "change-management",
        "Changes are reviewed and tested before release",
        ("CC8.1",),
        ("A.8.32",),
        "Continuous integration runs on every pull request; releases are tagged.",
        ("security-scans",),
        "Require review on the default branch and keep a copy of that rule.",
    ),
    Control(
        "encryption",
        "Data is encrypted in transit and at rest",
        ("CC6.7",),
        ("A.8.24",),
        "Set by the infrastructure you deploy.",
        manual="Show the TLS and storage encryption settings of the deployed stacks.",
    ),
    Control(
        "incidents",
        "Incidents are handled and recorded",
        ("CC7.4",),
        ("A.5.24", "A.5.26"),
        "Alarms and runbooks describe what to do.",
        manual="Keep the incident record for the period, even when there were none.",
    ),
    Control(
        "suppliers",
        "Suppliers that handle data are reviewed",
        ("CC9.2",),
        ("A.5.19", "A.5.23"),
        "The legal templates list the processors the kit can use.",
        manual="Review each processor yearly and keep their reports and agreements.",
    ),
    Control(
        "training",
        "People are trained in security",
        ("CC1.4",),
        ("A.6.3",),
        "Nothing in the code covers this.",
        manual="Keep a dated list of who completed security training.",
    ),
)
