"""Offline simulation provider.

Lets the whole platform run end to end at zero cost and without API keys (development, demos, tests).
Its outputs are deterministic, schema-valid and clearly labelled "[Simulated]" so they can never be
mistaken for real model analysis. Research *sources* are still fetched from the real web APIs; only the
model reasoning is simulated.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.ai.providers import mock_web
from app.ai.types import LLMRequest, LLMResult, ProviderError
from app.orchestration import outputs as o

SIM = "[Simulated] "

_ARCHETYPES = [
    ("Infrastructure monitoring", "Uptime and cron-job monitoring for small engineering teams",
     "Small teams discover broken scheduled jobs and outages from customers instead of alerts.",
     "Engineering leads at startups with 2-20 developers"),
    ("Developer tools", "Flaky test detector for CI pipelines",
     "Intermittently failing tests waste CI minutes and erode trust in the test suite.",
     "Developer productivity owners at software companies"),
    ("Cybersecurity", "Secrets-leak scanner for small development teams",
     "API keys and credentials are committed to repositories and discovered too late.",
     "CTOs of small SaaS companies without a security team"),
    ("Data analytics", "Plain-language reporting on top of Postgres",
     "Non-technical staff wait days for engineers to write ad-hoc SQL reports.",
     "Operations managers at SMEs that run on PostgreSQL"),
    ("AI workflow automation", "Inbox triage assistant for IT support desks",
     "Support desks spend hours manually sorting and routing repetitive tickets.",
     "IT support managers at companies with 50-500 staff"),
    ("Cloud computing", "Cloud cost anomaly alerts for startups",
     "Unexpected cloud bills are noticed only at month end.",
     "Founders and engineering managers at cloud-native startups"),
]


def _seed(*parts: Any) -> int:
    return int(hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:8], 16)


class MockProvider:
    name = "mock"

    def is_configured(self) -> bool:
        return True

    async def health_check(self) -> bool:
        return True

    async def generate(self, request: LLMRequest, model: str) -> LLMResult:
        builder = getattr(self, "_" + request.purpose.replace(".", "_"), None)
        if builder is None:
            raise ProviderError(f"simulation provider has no generator for purpose '{request.purpose}'")
        result = builder(request.hints)
        text = json.dumps(result.model_dump() if hasattr(result, "model_dump") else result)
        return LLMResult(
            text=text,
            input_tokens=max(1, len(request.system + request.prompt) // 4),
            output_tokens=max(1, len(text) // 4),
            provider=self.name,
            model=model,
            stop_reason="end_turn",
            latency_ms=5,
        )

    # --- generators, one per purpose -------------------------------------------------------------

    def _ceo_plan(self, h: dict) -> o.CEOPlan:
        start = _seed(h.get("company_name"), "plan") % len(_ARCHETYPES)
        focus = [_ARCHETYPES[(start + i) % len(_ARCHETYPES)][0] for i in range(3)]
        return o.CEOPlan(
            situation_summary=SIM + f"{h.get('company_name')} has no product yet and a small AI budget.",
            strategy=SIM + "Find a narrow, evidenced IT problem we can solve with a low-cost SaaS MVP.",
            research_brief=o.ResearchBrief(
                focus_categories=focus,
                key_questions=[SIM + "Which pains appear repeatedly in developer communities?",
                               SIM + "How crowded is the existing tooling?"],
                exclusions=[SIM + "Regulated sectors (health, finance) that need legal review first"],
            ),
            success_criteria=[SIM + "One opportunity scoring at least 70 with evidence from 2+ providers"],
            notes_for_owner=SIM + "Simulation mode: configure a real AI provider for genuine analysis.",
        )

    def _research_queries(self, h: dict) -> o.ResearchQueries:
        providers = h.get("providers") or ["github"]
        queries = []
        for i, category in enumerate(h.get("focus_categories") or ["developer tools"]):
            for provider in providers:
                queries.append(o.SearchQuery(source=provider, query=category.lower()[:60],
                                             rationale=SIM + f"Signal for {category}"))
            if i >= 1:
                break
        return o.ResearchQueries(queries=queries[:8])

    def _research_findings(self, h: dict) -> o.ResearchFindings:
        sources: list[dict] = h.get("sources") or []
        seed = _seed(h.get("company_name"), h.get("round"))
        by_provider: dict[str, list[str]] = {}
        for s in sources:
            by_provider.setdefault(s["provider"], []).append(s["ref"])
        # The lead opportunity cites one source from each provider first, then fills up to three citations, so it can
        # meet the evidence rules whenever the fetched sources allow it (and only then).
        all_refs = [s["ref"] for s in sources]
        lead_refs = [refs[0] for refs in by_provider.values()][:3]
        lead_refs += [r for r in all_refs if r not in lead_refs][: 3 - len(lead_refs)]
        opportunities = []
        for i in range(3):
            category, title, problem, customer = _ARCHETYPES[(seed + i) % len(_ARCHETYPES)]
            lead = i == 0
            base = 74 + seed % 8 if lead else 52 + (seed + i) % 14
            refs = lead_refs if lead else all_refs[i : i + 1]
            opportunities.append(
                o.OpportunityProposal(
                    title=SIM + title,
                    category=category,
                    problem=SIM + problem,
                    target_customer=customer,
                    proposed_solution=SIM + f"A focused SaaS product: {title.lower()}.",
                    mvp_description=SIM + "Web dashboard, one integration, email alerts, Stripe-ready pricing page.",
                    mvp_feasible=True,
                    ratings=o.Ratings(
                        market_demand=min(100, base + 4), problem_severity=base, revenue_potential=base - 2,
                        competition_differentiation=base - 8, development_feasibility=min(100, base + 10),
                        operating_costs=min(100, base + 6), acquisition_feasibility=base - 4,
                        security_legal_risk=min(100, base + 8),
                    ),
                    evidence=[o.EvidenceCitation(source_ref=r, supports=SIM + "Shows related demand or tooling")
                              for r in refs],
                    critical_risks=[],
                    assumptions=[SIM + "Teams will pay a small monthly fee for this"],
                    uncertainty=SIM + "Demand signals are indirect; willingness to pay is unverified.",
                )
            )
        return o.ResearchFindings(market_summary=SIM + f"Reviewed {len(sources)} sources.", opportunities=opportunities)

    def _ceo_evaluate(self, h: dict) -> o.CEOEvaluation:
        candidates = sorted((x for x in h.get("opportunities", []) if x["qualifies"]),
                            key=lambda x: -x["score"])
        brief = o.ResearchBrief(focus_categories=["Developer tools", "Cybersecurity"],
                                key_questions=[SIM + "Where is evidence stronger?"], exclusions=[])
        if candidates:
            best = candidates[0]
            name = best["title"].replace(SIM, "").split(" for ")[0][:40] or "Product"
            return o.CEOEvaluation(
                action="select", selected_opportunity_ref=best["ref"],
                rationale=SIM + f"{best['ref']} has the highest evidenced score ({best['score']}).",
                product_name=name, product_tagline=SIM + best["title"].replace(SIM, ""),
                next_research_brief=brief, risks_accepted=[SIM + "Willingness to pay not yet validated"],
            )
        return o.CEOEvaluation(
            action="continue_research", selected_opportunity_ref="",
            rationale=SIM + "No opportunity met the evidence and score threshold.",
            product_name="", product_tagline="", next_research_brief=brief, risks_accepted=[],
        )

    def _product_spec(self, h: dict) -> o.ProductSpec:
        name = h.get("product_name") or "Product"
        return o.ProductSpec(
            name=name,
            tagline=h.get("tagline") or SIM + name,
            problem_statement=SIM + (h.get("problem") or "Customers lack a simple tool for this job."),
            target_users=[o.Segment(segment=h.get("target_customer") or "Small software teams",
                                    pains=[SIM + "Manual work", SIM + "Late discovery of problems"])],
            value_proposition=SIM + "Set up in five minutes; know about problems before customers do.",
            mvp_scope=[SIM + "Sign-up and team workspace", SIM + "Core monitoring check", SIM + "Email alerts"],
            out_of_scope=[SIM + "Mobile apps", SIM + "Enterprise SSO"],
            user_stories=[o.UserStory(as_a="team lead", i_want="to get alerted when a check fails",
                                      so_that="I can fix issues before customers notice",
                                      acceptance_criteria=["Alert email sent within 2 minutes of failure"])],
            pricing_hypothesis=o.PricingHypothesis(
                model="Monthly subscription",
                price_points=[o.PricePoint(tier="Starter", price_gbp_per_month=9, includes=["10 checks"]),
                              o.PricePoint(tier="Team", price_gbp_per_month=29, includes=["100 checks"])],
                rationale=SIM + "Priced below established competitors to win small teams.",
            ),
            success_metrics=[SIM + "20 active teams within 60 days of launch"],
            risks=[SIM + "Established competitors with free tiers"],
        )

    def _cto_architecture(self, h: dict) -> o.Architecture:
        return o.Architecture(
            summary=SIM + f"Modular monolith for {h.get('product_name')}: FastAPI, PostgreSQL, React.",
            components=[o.Component(name="API", responsibility="Accounts, checks, alerts", technology="FastAPI"),
                        o.Component(name="Scheduler", responsibility="Runs checks", technology="Python worker"),
                        o.Component(name="Web app", responsibility="Dashboard", technology="React + Vite")],
            data_entities=[o.DataEntity(name="Team", fields=["id", "name", "plan"]),
                           o.DataEntity(name="Check", fields=["id", "team_id", "target", "interval"])],
            api_endpoints=[o.Endpoint(method="POST", path="/api/v1/checks", purpose="Create a check")],
            infrastructure=SIM + "Single container on a free-tier host plus managed PostgreSQL.",
            estimated_monthly_cost_gbp=0,
            security_considerations=[SIM + "Tenant isolation per team", SIM + "Rate-limit public endpoints"],
            build_plan=[o.Milestone(name="MVP", deliverables=[SIM + "Accounts", SIM + "Checks", SIM + "Alerts"])],
            open_questions=[SIM + "Which integrations do early customers need first?"],
        )

    def _finance_review(self, h: dict) -> o.FinanceReview:
        return o.FinanceReview(
            summary=SIM + f"Spent {h.get('spend')} of a {h.get('budget')} AI budget.",
            spend_assessment=SIM + "Spend is within budget (simulation provider costs nothing).",
            forecast_next_cycle_gbp=0,
            forecast_basis=SIM + "Simulation mode has zero model cost.",
            recommendations=[SIM + "Use the economy model tier for research extraction."],
        )

    def _pricing_propose(self, h: dict) -> o.PricingProposal:
        price = float(h.get("suggested_price") or 19)
        return o.PricingProposal(
            offer_name=SIM + f"Founding supporter of {h.get('product_name') or 'the product'}"[:60],
            description=SIM + "A one-time payment that supports early development. You keep using the app as it "
                              "is today, and we will email you about new features first.",
            price=price,
            button_label="Support early access",
            rationale=SIM + f"{h.get('signups', 0)} waitlist signups so far; a modest one-time price tests "
                            "willingness to pay without a subscription.",
            evidence=[SIM + f"Waitlist signups: {h.get('signups', 0)}"],
            risks=[SIM + "Willingness to pay is unproven; this is a test with real money."],
        )

    def _ceo_review(self, h: dict) -> o.CycleReview:
        return o.CycleReview(
            company_report=SIM + f"Cycle complete: {h.get('product_name')} is specified and architected.",
            achievements=[SIM + "Selected an evidenced opportunity", SIM + "Product spec and architecture ready"],
            open_risks=[SIM + "No customer interviews yet"],
            next_objective=SIM + f"Build the {h.get('product_name')} MVP and validate with 5 design partners.",
            recommended_next_phase="build",
            lessons=[SIM + f"Opportunities with sources from several providers qualified faster; "
                           f"{h.get('product_name')} was chosen on that evidence."],
        )

    # --- build phase --------------------------------------------------------------------------------
    # Simulated code is small but real: it passes the generated CI, so a simulated build can run against a
    # real GitHub repository end to end.

    def _build_plan(self, h: dict) -> o.BuildPlan:
        name = str(h.get("product_name") or "Product")
        if h.get("kind") == "web_app":
            change = bool(h.get("change"))
            return o.BuildPlan(
                summary=SIM + (f"Make the requested change to the {name} app in one pull request." if change else
                               f"Build {name} as a browser app in three pull requests: storage, logic, main screen."),
                stack="web",
                repo_name=name,
                repo_description=SIM + f"{name}, built by ACOS coding agents",
                testing_strategy=SIM + "node:test unit tests for the app's logic and markup; the platform's web "
                                       "check runs in CI on every pull request.",
                work_items=[o.WorkItem(title=t, description=SIM + d,
                                       acceptance_criteria=[SIM + "Unit tests cover the new behaviour",
                                                            SIM + "Works under the app's security policy"],
                                       files_hint=hint)
                            for t, d, hint in mock_web.plan_items(change)],
            )
        items = [
            ("Add the core domain module", "The product's core logic as plain functions with unit tests."),
            ("Add input validation", "Validate and normalise user input before it reaches the core logic."),
            ("Add a command-line entry point", "A small CLI that exercises the core logic end to end."),
        ]
        return o.BuildPlan(
            summary=SIM + f"Build {name} as a small Python package in three pull requests, each with tests.",
            stack="python",
            repo_name=name,
            repo_description=SIM + f"{name}, built by ACOS coding agents",
            testing_strategy=SIM + "pytest unit tests for every work item; CI runs them on every pull request.",
            work_items=[o.WorkItem(title=t, description=SIM + d,
                                   acceptance_criteria=[SIM + "Unit tests cover the new behaviour"],
                                   files_hint=[f"product/item_{i + 1:02d}.py", f"tests/test_item_{i + 1:02d}.py"])
                        for i, (t, d) in enumerate(items)],
        )

    @staticmethod
    def _sim_files(h: dict, revision: str = "") -> list[o.FileChange]:
        n = int(h.get("item_index", 0)) + 1
        title = str(h.get("item_title") or f"Work item {n}")
        label = json.dumps(title)
        note = f" ({revision})" if revision else ""
        if h.get("stack") == "web":
            return mock_web.files(h, revision)
        if h.get("stack") == "node":
            return [
                o.FileChange(path=f"src/item_{n:02d}.js", action="write",
                             content=f"// [Simulated] {title}{note}\nexport function describe() {{\n"
                                     f"  return {label};\n}}\n"),
                o.FileChange(path=f"test/item_{n:02d}.test.js", action="write",
                             content="import test from 'node:test';\nimport assert from 'node:assert';\n"
                                     f"import {{ describe }} from '../src/item_{n:02d}.js';\n\n"
                                     f"test('describes work item {n}', () => {{\n"
                                     f"  assert.strictEqual(describe(), {label});\n}});\n"),
            ]
        return [
            o.FileChange(path="product/__init__.py", action="write", content='"""[Simulated] product package."""\n'),
            o.FileChange(path=f"product/item_{n:02d}.py", action="write",
                         content=f'"""[Simulated] {title}{note}"""\n\n\ndef describe() -> str:\n'
                                 f"    return {label}\n"),
            o.FileChange(path=f"tests/test_item_{n:02d}.py", action="write",
                         content=f"from product.item_{n:02d} import describe\n\n\n"
                                 f"def test_describes_work_item_{n}():\n    assert describe() == {label}\n"),
        ]

    def _code_implement(self, h: dict) -> o.ChangeSet:
        title = str(h.get("item_title") or "Work item")
        return o.ChangeSet(
            summary=SIM + f"Implemented '{title}' with a unit test.",
            commit_message=f"{title} [simulated]",
            pr_title=title,
            pr_body=SIM + f"Implements '{title}'. Generated in simulation mode: replace with real work by "
                          "configuring an AI provider.",
            files=self._sim_files(h),
            test_notes=SIM + "One unit test checks the new module.",
        )

    def _code_fix(self, h: dict) -> o.ChangeSet:
        reason = str(h.get("reason") or "ci")
        return o.ChangeSet(
            summary=SIM + f"Revised the change after {reason} feedback.",
            commit_message=f"Address {reason} feedback [simulated]",
            pr_title=str(h.get("item_title") or "Work item"),
            pr_body=SIM + "Revision.",
            files=self._sim_files(h, revision=f"revised after {reason} feedback"),
            test_notes=SIM + "Tests unchanged.",
        )

    def _code_review(self, h: dict) -> o.CodeReview:
        return o.CodeReview(
            verdict="approve",
            summary=SIM + "The change is small, tested and matches the work item.",
            meets_acceptance_criteria=True,
            issues=[o.ReviewIssue(severity="minor", file="README.md",
                                  description=SIM + "Simulated review: no real analysis was performed.")],
        )

    # --- launch phase -------------------------------------------------------------------------------

    def _launch_plan(self, h: dict) -> o.LaunchPlan:
        name = str(h.get("product_name") or "Product")
        return o.LaunchPlan(
            positioning=SIM + f"{name} helps small software teams catch problems before their customers do.",
            target_audience=SIM + "Engineering leads at startups with 2-20 developers",
            key_message=SIM + "Set up in five minutes; hear about problems before customers do.",
            channels=[
                o.LaunchChannel(channel="hacker_news", target="Show HN",
                                rationale=SIM + "The research found this problem discussed on Hacker News."),
                o.LaunchChannel(channel="reddit", target="r/devops",
                                rationale=SIM + "Practitioners discuss monitoring pain there."),
                o.LaunchChannel(channel="linkedin", target="Founder's own profile",
                                rationale=SIM + "Reaches engineering managers in the founder's network."),
            ],
            visit_goal=500,
            signup_goal=25,
            success_criteria=[SIM + "25 waitlist signups in 30 days", SIM + "At least 5 signups describe a use case"],
            risks=[SIM + "No existing audience", SIM + "Communities may see the post as self-promotion"],
        )

    def _launch_copy(self, h: dict) -> o.LandingCopy:
        name = str(h.get("product_name") or "Product")
        revised = " (revised)" if h.get("revision") else ""
        return o.LandingCopy(
            page_title=f"{name}: early access"[:70],
            meta_description=(SIM + f"{name} is in early access. Join the waitlist.")[:170],
            headline=(SIM + f"Know before your customers do{revised}")[:90],
            subheadline=(SIM + f"{name} watches the checks and scheduled jobs your team depends on and alerts you "
                               "the moment one fails.")[:240],
            problem=SIM + "Small teams often find out about broken scheduled jobs and outages from their customers.",
            benefits=[o.Benefit(title="Five-minute setup", description=SIM + "Add a check with a URL or a cron line."),
                      o.Benefit(title="Alerts that matter", description=SIM + "One alert per incident, not a flood."),
                      o.Benefit(title="Built for small teams", description=SIM + "Simple pricing, no sales calls.")],
            how_it_works=[SIM + "Add the checks you care about", SIM + "We run them around the clock",
                          SIM + "You get an email when something breaks"],
            audience=SIM + "For engineering leads at startups with 2-20 developers.",
            pricing_note=SIM + "Planned pricing starts at £9 a month. Not final.",
            faq=[o.FAQItem(question="Can I use it today?",
                           answer=SIM + f"Not yet. {name} is in early access; join the waitlist to hear first."),
                 o.FAQItem(question="What will you do with my email?",
                           answer=SIM + f"Only tell you about {name}. You can ask us to delete it at any time.")],
            cta_label="Join the waitlist",
            signup_prompt=SIM + "Be first to try it. One email when it is ready, nothing else.",
            message_prompt="What would you use it for?",
            accent="teal",
        )

    def _launch_drafts(self, h: dict) -> o.LaunchDrafts:
        name = str(h.get("product_name") or "Product")
        channels = h.get("channels") or ["hacker_news"]
        targets = {"hacker_news": ("Show HN", f"Show HN: {name} - know before your customers do"),
                   "reddit": ("r/devops", f"I built {name} to catch failed cron jobs early - feedback welcome"),
                   "linkedin": ("Founder's own profile", ""), "x": ("Founder's own account", "")}
        drafts = []
        for channel in channels:
            target, title = targets.get(channel, (channel, f"{name}: early access"))
            drafts.append(o.DraftPost(
                channel=channel, target=target, title=title,
                body=SIM + f"Hi! We are building {name} for small software teams who learn about outages from "
                           "customers. It is in early access and we would love feedback on the idea: {link}",
                posting_notes=SIM + "Post it yourself, reply to comments personally and never ask for upvotes.",
            ))
        return o.LaunchDrafts(summary=SIM + f"Drafted {len(drafts)} launch posts for {name}.", drafts=drafts)

    def _support_reply(self, h: dict) -> o.SupportReplies:
        name = str(h.get("product_name") or "Product")
        return o.SupportReplies(replies=[
            o.SupportReply(message_ref=ref, category="use_case", subject=f"Thanks for joining the {name} waitlist",
                           body=SIM + f"Hi,\n\nThank you for writing. We read every message while we build {name}, "
                                      "and yours helps us decide what to build first. We will email you as soon as "
                                      f"early access opens.\n\n— The {name} team",
                           needs_owner_attention=False)
            for ref in h.get("refs", [])
        ])

    def _launch_review(self, h: dict) -> o.LaunchReview:
        visits, signups, goal = int(h.get("visits") or 0), int(h.get("signups") or 0), int(h.get("goal") or 1)
        return o.LaunchReview(
            summary=SIM + f"{visits} recorded visits and {signups} signups against a goal of {goal}.",
            assessment=SIM + ("Too few visits to judge the page yet." if visits < 100 else
                              f"Conversion so far is {signups / visits:.1%}."),
            recommendation="build_app" if signups >= goal else "keep_promoting",
            next_actions=[SIM + "Post the remaining launch drafts", SIM + "Reply to every waitlist message"],
            copy_suggestions=[SIM + "Name the alert channels in the subheadline"],
            lessons=[SIM + f"With {visits} visits, launch posts matter more than page copy right now."],
        )

    # --- ship phase ---------------------------------------------------------------------------------

    def _app_invite(self, h: dict) -> o.AppInvite:
        name = str(h.get("product_name") or "the product")
        return o.AppInvite(
            summary=SIM + f"Invitation to the {name} waitlist drafted.",
            subject=f"[Simulated] {name} is ready to try",
            body=(SIM + f"Hi,\n\nYou joined the waitlist for {name}. The first version is ready, free while it is "
                        "in early access: {link}\n\nIt runs in your browser and keeps what you enter on your device. "
                        "It is early, so some things are still missing. Reply to this email and tell us what you "
                        f"need most.\n\nThanks,\nThe {name} team"),
            notes=SIM + "Send it on a weekday morning and reply to every answer yourself.",
        )
