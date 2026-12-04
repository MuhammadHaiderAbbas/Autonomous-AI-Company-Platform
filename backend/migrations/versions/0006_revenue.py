"""Revenue phase: offers sold through Stripe Payment Links on the owner's Stripe account, and the payments, refunds
and disputes read back from Stripe.

Revision ID: 0006_revenue
Revises: 0005_serverless
Create Date: 2026-12-04
"""

from alembic import op

revision = "0006_revenue"
down_revision = "0005_serverless"
branch_labels = None
depends_on = None

SCHEMA_SQL = r"""
-- The owner's Stripe key is stored like the GitHub token: encrypted, bound to its owner, never returned.
ALTER TABLE integrations DROP CONSTRAINT integrations_provider_check;
ALTER TABLE integrations ADD CONSTRAINT integrations_provider_check CHECK (provider IN ('github', 'stripe'));
-- Non-secret facts about the connection, e.g. {"mode": "test"} for a Stripe test key.
ALTER TABLE integrations ADD COLUMN details JSONB NOT NULL DEFAULT '{}';

-- Something a company sells on a product's landing page: proposed by the Finance Director, approved by the owner,
-- then created in Stripe as a Product, a Price and a Payment Link. Prices are in minor units (pence).
CREATE TABLE offers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    launch_id UUID NOT NULL,
    product_id UUID NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'awaiting_approval'
        CHECK (status IN ('awaiting_approval', 'rejected', 'creating', 'live', 'stopped', 'replaced')),
    name VARCHAR(120) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    button_label VARCHAR(40) NOT NULL DEFAULT '',
    unit_amount BIGINT NOT NULL CHECK (unit_amount > 0),
    currency VARCHAR(3) NOT NULL,
    proposal JSONB NOT NULL DEFAULT '{}',
    simulated BOOLEAN NOT NULL DEFAULT false,
    livemode BOOLEAN,
    stripe_product_id VARCHAR(255),
    stripe_price_id VARCHAR(255),
    stripe_payment_link_id VARCHAR(255),
    payment_link_url TEXT,
    synced_at TIMESTAMPTZ,
    sync_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    live_at TIMESTAMPTZ,
    stopped_at TIMESTAMPTZ,
    UNIQUE (company_id, id),
    FOREIGN KEY (company_id, launch_id) REFERENCES launches (company_id, id),
    FOREIGN KEY (company_id, product_id) REFERENCES products (company_id, id)
);
-- One offer on sale per landing page, and one waiting for the owner or being created.
CREATE UNIQUE INDEX offers_one_live ON offers (launch_id) WHERE status = 'live';
CREATE UNIQUE INDEX offers_one_pending ON offers (launch_id) WHERE status IN ('awaiting_approval', 'creating');
CREATE UNIQUE INDEX offers_payment_link ON offers (stripe_payment_link_id) WHERE stripe_payment_link_id IS NOT NULL;

-- A completed, paid Checkout Session of an offer's Payment Link, as read from Stripe. No customer details are kept:
-- they stay in the owner's Stripe account.
CREATE TABLE payments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    offer_id UUID NOT NULL,
    stripe_session_id VARCHAR(255) NOT NULL UNIQUE,
    stripe_payment_intent_id VARCHAR(255),
    amount BIGINT NOT NULL CHECK (amount >= 0),
    currency VARCHAR(3) NOT NULL,
    livemode BOOLEAN NOT NULL,
    paid_at TIMESTAMPTZ NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (company_id, id),
    FOREIGN KEY (company_id, offer_id) REFERENCES offers (company_id, id)
);
CREATE INDEX payments_company_paid ON payments (company_id, paid_at DESC);
CREATE INDEX payments_payment_intent ON payments (stripe_payment_intent_id);

-- Refunds and disputes of those payments, kept up to date from Stripe (their status changes over time).
CREATE TABLE payment_adjustments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id),
    payment_id UUID NOT NULL,
    kind VARCHAR(10) NOT NULL CHECK (kind IN ('refund', 'dispute')),
    stripe_id VARCHAR(255) NOT NULL UNIQUE,
    amount BIGINT NOT NULL CHECK (amount >= 0),
    currency VARCHAR(3) NOT NULL,
    status VARCHAR(40) NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (company_id, payment_id) REFERENCES payments (company_id, id)
)
"""

TABLES = ("offers", "payments", "payment_adjustments")


def _statements(sql: str) -> list[str]:
    lines = [line for line in sql.splitlines() if not line.strip().startswith("--")]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


def upgrade() -> None:
    for statement in _statements(SCHEMA_SQL):
        op.execute(statement)
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (acos_company_visible(company_id)) WITH CHECK (acos_company_visible(company_id))"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("DELETE FROM integrations WHERE provider = 'stripe'")
    op.execute("ALTER TABLE integrations DROP COLUMN details")
    op.execute("ALTER TABLE integrations DROP CONSTRAINT integrations_provider_check")
    op.execute("ALTER TABLE integrations ADD CONSTRAINT integrations_provider_check CHECK (provider IN ('github'))")
