from dataclasses import dataclass

from app.core.enums import ConnectorAvailability, ConnectorCategory


@dataclass(frozen=True, slots=True)
class ConnectorDefinition:
    slug: str
    name: str
    description: str
    category: ConnectorCategory
    availability: ConnectorAvailability
    requires_bridge: bool = False


CONNECTOR_CATALOG: tuple[ConnectorDefinition, ...] = (
    ConnectorDefinition(
        slug="cursor",
        name="Cursor",
        description="Sync your workspace and feed scoped context into Cursor via MCP.",
        category=ConnectorCategory.AI_ASSISTANT,
        availability=ConnectorAvailability.AVAILABLE,
        requires_bridge=True,
    ),
    ConnectorDefinition(
        slug="claude",
        name="Claude",
        description="Export structured prompts and context blocks to Claude.",
        category=ConnectorCategory.AI_ASSISTANT,
        availability=ConnectorAvailability.COMING_SOON,
    ),
    ConnectorDefinition(
        slug="chatgpt",
        name="ChatGPT",
        description="Copy-ready prompts with constraints for ChatGPT.",
        category=ConnectorCategory.AI_ASSISTANT,
        availability=ConnectorAvailability.COMING_SOON,
    ),
    ConnectorDefinition(
        slug="jira",
        name="Jira",
        description="Pull tickets, sprint scope, and acceptance criteria into Prism.",
        category=ConnectorCategory.DEV_TOOL,
        availability=ConnectorAvailability.COMING_SOON,
    ),
    ConnectorDefinition(
        slug="slack",
        name="Slack",
        description="Bring thread context and decisions from Slack into your runs.",
        category=ConnectorCategory.DEV_TOOL,
        availability=ConnectorAvailability.COMING_SOON,
    ),
    ConnectorDefinition(
        slug="sentry",
        name="Sentry",
        description="Merge stack traces and error trends with your codebase context.",
        category=ConnectorCategory.OBSERVABILITY,
        availability=ConnectorAvailability.COMING_SOON,
    ),
)


def get_connector(slug: str) -> ConnectorDefinition | None:
    for connector in CONNECTOR_CATALOG:
        if connector.slug == slug:
            return connector
    return None
