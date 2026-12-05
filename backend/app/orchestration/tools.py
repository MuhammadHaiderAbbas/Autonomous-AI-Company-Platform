"""Agents' tools and who may use them.

A tool is something an agent's work does beyond thinking: fetching from the web, pushing code, publishing a page,
creating a Stripe Payment Link, reading or adding to the company's memory. Each agent has a set of tools: its role's
defaults until the owner changes them on the Organisation page. The engine checks a task's tools before it runs, so
taking a tool away stops that kind of work, whatever the agent's prompt says.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Tool:
    key: str
    name: str
    description: str
    risk: str  # low: reads or drafts; medium: changes the company's own repositories; high: public or money


TOOLS: dict[str, Tool] = {t.key: t for t in [
    Tool("web.research", "Web research",
         "Search the research sources (Hacker News, GitHub, Stack Exchange, GitHub issues, npm). The platform runs "
         "the searches and stores every result before an agent may cite it.", "low"),
    Tool("memory.read", "Read memory",
         "See the company's memory that is relevant to the task: your notes, past decisions, outcomes and lessons.",
         "low"),
    Tool("memory.write", "Write memory",
         "Record lessons in the company's memory for later tasks. They are marked as the agent's own notes.", "low"),
    Tool("drafts.write", "Write drafts",
         "Draft posts, replies and emails for you to edit and send. Nothing is sent by an agent.", "low"),
    Tool("github.read", "Read GitHub",
         "Read the company's repositories, pull requests and CI results.", "low"),
    Tool("github.write", "Write to GitHub",
         "Create the product repository, push branches and open pull requests. Changes are checked before they are "
         "pushed, and .github/ stays off limits.", "medium"),
    Tool("github.merge", "Merge pull requests",
         "Merge pull requests that passed CI and review (and, unless auto-merge is on, your approval).", "medium"),
    Tool("pages.publish", "Publish on GitHub Pages",
         "Publish landing pages and apps that you approved (or that automatic publishing allows).", "high"),
    Tool("stripe.sell", "Sell with Stripe",
         "Create the Stripe product, price and Payment Link of an offer you approved, and switch old links off.",
         "high"),
]}

# The tools each kind of task uses. A kind not listed needs none (the agent only thinks and writes).
KIND_TOOLS: dict[str, tuple[str, ...]] = {
    "research.discover": ("web.research",),
    "build.plan": ("github.write",),
    "code.implement": ("github.write",),
    "code.fix": ("github.write",),
    "code.ci": ("github.read",),
    "code.review": ("github.read",),
    "code.merge": ("github.merge",),
    "build.complete": ("github.read",),
    "site.deploy": ("pages.publish",),
    "site.check": ("pages.publish",),
    "app.publish": ("pages.publish",),
    "app.check": ("pages.publish",),
    "marketing.drafts": ("drafts.write",),
    "support.reply": ("drafts.write",),
    "app.invite": ("drafts.write",),
    "offer.create": ("stripe.sell",),
}

ROLE_TOOLS: dict[str, tuple[str, ...]] = {
    "ceo": ("memory.read", "memory.write"),
    "research_director": ("web.research", "memory.read", "memory.write"),
    "product_director": ("memory.read", "memory.write"),
    "cto": ("github.read", "github.write", "github.merge", "pages.publish", "memory.read", "memory.write"),
    "finance_director": ("stripe.sell", "memory.read", "memory.write"),
    "software_engineer": ("github.read", "github.write", "memory.read"),
    "growth_director": ("pages.publish", "drafts.write", "memory.read", "memory.write"),
    "support_specialist": ("drafts.write", "memory.read"),
}
DEFAULT_TOOLS: tuple[str, ...] = ("memory.read",)


def default_tools(role: str) -> list[str]:
    return list(ROLE_TOOLS.get(role, DEFAULT_TOOLS))


def agent_tools(agent: Any) -> list[str]:
    """The agent's tools: what the owner set, or its role's defaults."""
    if agent.tools is not None:
        return [t for t in agent.tools if t in TOOLS]
    return default_tools(agent.role)


def has_tool(agent: Any, tool: str) -> bool:
    return tool in agent_tools(agent)


def missing_tools(agent: Any, kind: str) -> list[str]:
    granted = set(agent_tools(agent))
    return [t for t in KIND_TOOLS.get(kind, ()) if t not in granted]


def normalise(tools: list[str]) -> list[str]:
    """Validate a list from the owner: known tools only, in the registry's order, without repeats."""
    unknown = sorted(set(tools) - set(TOOLS))
    if unknown:
        raise ValueError(f"Unknown tool(s): {', '.join(unknown)}")
    return [key for key in TOOLS if key in set(tools)]


def describe(agent: Any) -> str:
    """One line for the agent's prompt, so it does not plan work it is not allowed to do."""
    names = [TOOLS[t].name for t in agent_tools(agent)]
    return "Tools the owner allows you: " + (", ".join(names) if names else "none") + "."


def registry() -> list[dict[str, Any]]:
    return [{"key": t.key, "name": t.name, "description": t.description, "risk": t.risk,
             "task_kinds": sorted(k for k, tools in KIND_TOOLS.items() if t.key in tools),
             "default_roles": sorted(r for r, tools in ROLE_TOOLS.items() if t.key in tools)}
            for t in TOOLS.values()]
