"""Role-permission matrix. The server is the only enforcement point."""

ROLES = (
    "relationship_manager",
    "advisor",
    "portfolio_manager",
    "research_analyst",
    "compliance_officer",
    "investment_committee",
    "auditor",
    "platform_owner",
)

_CLIENT_WORK = {
    "queue:read",
    "portfolio:read",
    "recommendation:read",
    "recommendation:decide",
    "analysis:run",
    "insight:read",
    "grounding:validate",
    "grounding:read",
}

PERMISSIONS: dict[str, frozenset[str]] = {
    "relationship_manager": frozenset(_CLIENT_WORK),
    "advisor": frozenset(_CLIENT_WORK | {"client:pii"}),
    "portfolio_manager": frozenset(
        {"portfolio:read", "recommendation:read", "config:read", "insight:read", "grounding:read"}
    ),
    "research_analyst": frozenset({"report:upload", "report:read", "insight:approve", "insight:read"}),
    "compliance_officer": frozenset(
        {
            "portfolio:read",
            "recommendation:read",
            "compliance:decide",
            "approvals:read",
            "config:read",
            "client:pii",
            "insight:read",
            "grounding:read",
            "llm:read",
        }
    ),
    "investment_committee": frozenset({"recommendation:read", "committee:decide", "approvals:read"}),
    "auditor": frozenset(
        {
            "audit:read",
            "audit:verify",
            "governance:read",
            "governance:run",
            "recommendation:read",
            "portfolio:read",
            "config:read",
            "insight:read",
            "grounding:read",
            "llm:read",
        }
    ),
    "platform_owner": frozenset(
        {"config:read", "config:write", "health:read", "governance:read", "governance:run", "llm:read"}
    ),
}

# Every role may ask the Assistant; what it sees is still filtered by the role's other permissions (sme-assistant spec).
PERMISSIONS = {role: perms | {"assistant:use"} for role, perms in PERMISSIONS.items()}

# Copilot Functions are bound for Advisors only: other roles keep Questions and Answers (advisor-copilot spec: Tools).
PERMISSIONS["advisor"] = PERMISSIONS["advisor"] | {"copilot:act"}

assert set(PERMISSIONS) == set(ROLES)


def can_read_client_names(user) -> bool:
    """Whether the user's role may read Client names and emails (`client:pii`); other roles see them masked."""
    return "client:pii" in PERMISSIONS[user.role]
