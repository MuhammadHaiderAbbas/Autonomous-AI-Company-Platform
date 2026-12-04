# Selling with Stripe

ACOS can sell what a company built, using your own Stripe account. The Finance Director proposes an offer. Nothing is
sold until you approve it. ACOS then creates a Stripe [Payment Link](https://docs.stripe.com/payment-links) and puts a
**Buy** button on the landing page. Revenue is what ACOS reads back from Stripe, never what an agent reports.

- **Your account, your money.** Payments go straight to your Stripe account. ACOS never handles card details, and
  buyers pay on Stripe's own checkout page.
- **You approve every offer.** You can change the price when you approve it, and stop selling at any time.
- **Revenue comes only from Stripe.** ACOS reads completed, paid checkouts and takes refunds and disputes off. Agents
  cannot record a payment, and nothing a visitor's browser sends counts.
- **Test mode is kept apart.** Payments made with a test key are shown separately and never counted as revenue.
- **No webhook.** ACOS asks Stripe for new payments every few minutes, so it works the same on a server, on a VPS and
  in serverless mode, with no public endpoint for Stripe to call.

## How it works

1. **You connect Stripe** under **Integrations** with a restricted key. ACOS checks it with Stripe, then stores it
   encrypted (AES-256-GCM, bound to your account). It is never returned by the API or shown to agents.
2. **You ask for an offer** on a company's **Revenue** page, for a landing page that is live, optionally with
   instructions ("a founding-supporter offer under £20").
3. **Ledger (Finance Director)** proposes what to sell: a name, a description, a button label and a one-time price,
   with its reasoning. The brief includes the product, the app's status, and the visits and signups ACOS counted. The
   platform caps the price at the company's highest proposable price (Settings, £100 by default).
4. **You decide** on the approval card:
   - **Approve and start selling**, at the proposed price or one you type in;
   - **Rethink it** with a note, and Ledger proposes again with your note;
   - **Don't sell**, and nothing happens.
5. **ACOS creates the product, its price and the Payment Link** in your Stripe account, then republishes the landing
   page with a **Buy** section. After paying, buyers return to a `thanks.html` page on the same site.
6. **ACOS reads the payments back** from Stripe every 10 minutes (`REVENUE_SYNC_SECONDS`), and whenever you press
   **Read now** on the Revenue page.

The Buy button is a plain link to `buy.stripe.com`. The landing page loads no Stripe script, so its
Content-Security-Policy and its privacy (no cookies, no trackers) stay as they were. The privacy page gains a
"Payments" section that says Stripe handles the payment.

## Setup

### 1. Create a restricted key

Start in test mode: nothing real is charged, and you can try the whole flow with Stripe's test cards.

In the Stripe Dashboard, go to **Developers → API keys → Create restricted key**
([Stripe's guide](https://docs.stripe.com/keys/restricted-api-keys)). Name it `ACOS` and give it only these
permissions, leaving everything else at **None**:

| Permission | Access | Why ACOS needs it |
| --- | --- | --- |
| Products | Write | create the product each offer sells |
| Prices | Write | create the offer's one-time price |
| Payment Links | Write | create the Buy link, and switch it off when you stop selling |
| Checkout Sessions | Read | read completed, paid checkouts: this is where revenue comes from |
| Refunds | Read | take refunds off revenue |
| Disputes | Read | take chargebacks off revenue |

The names follow [Stripe's permissions reference](https://docs.stripe.com/keys/permissions-reference). The Dashboard
groups some of them differently (for example, Prices may sit with Products). If a permission is missing, Stripe's
error names the one it needs, and ACOS shows that error on the Revenue page.

A full secret key (`sk_…`) also works, but ACOS warns you: it can do far more than ACOS needs. Publishable keys
(`pk_…`) are refused.

### 2. Connect it

Open **Integrations → Stripe**, paste the key (`rk_test_…`) and press **Connect**. Do this only in the dashboard,
never in a chat or a file. ACOS checks that the key works and can read checkouts, refunds and disputes, and warns you
if it cannot. The card then shows the account's name and the mode: **Test** or **Live**.

### 3. Set the maximum price

Each company's **Settings → Autonomy limits** has **Highest price agents may propose** (£100 by default, up to
£10,000). The Finance Director's proposal is capped at it. You can still approve a different price yourself, up to
£10,000.

### 4. Ask for an offer

On the company's **Revenue** page, each live landing page is listed under **Sell on a landing page**. Add
instructions for the Finance Director if you like, and press **Propose an offer**. The company must not be busy with
other work, and any pending approvals must be resolved first. While the offer waits for you, the company is paused.

### 5. Approve it and try a test payment

Approve the offer, from the Revenue page or **Approvals**. Within a minute or two the landing page is republished with
the Buy section. In test mode it says that no real money moves.

Open the landing page, press **Buy**, and pay with Stripe's test card `4242 4242 4242 4242`, any future expiry date
and any CVC ([Stripe's test cards](https://docs.stripe.com/testing)). You come back to the thanks page. Press
**Read now** on the Revenue page: the payment appears under **Test mode**, and **Revenue** stays £0.00.

### 6. Go live

When you are ready to take real money:

1. **Stop selling** the test offer on the Revenue page.
2. Create the same restricted key in **live mode** (`rk_live_…`). Your Stripe account must be activated to accept
   live payments.
3. Connect it under **Integrations**. It replaces the test key.
4. Ask for an offer again and approve it. The Buy section no longer has the test-mode note.

An offer belongs to the mode and the account it was created in. A live key cannot read a test offer's payments, so
ACOS warns you if you switch keys while something is on sale. Offers proposed in simulation mode (with no AI provider
configured) can only be sold with a test key.

## How revenue is counted

For each offer, ACOS lists the Checkout Sessions of its Payment Link and records each one that is **complete** and
**paid**: its amount, currency, mode, time and Stripe IDs. It then reads the refunds and disputes of those payments.

**Revenue = paid checkouts − refunds − disputes**, per currency, never below zero:

- **Refunds count** while they are `pending`, `requires_action` or `succeeded`. Failed and cancelled refunds do not.
- **Disputes count** while they are `needs_response`, `under_review`, `appeal_needs_response` or
  `appeal_under_review`, and once `lost`. A dispute that is `won` or `prevented` no longer counts, and inquiries
  (`warning_…`) never count ([how disputes work](https://docs.stripe.com/disputes/how-disputes-work)).
- **Stripe's fees are not deducted.** The figure is what buyers paid, not what reaches your bank account.
- **Test-mode payments are kept apart.** The dashboard shows them as "test, not counted"; they never enter revenue,
  finance reviews or the overview.
- **Other currencies** (if a payment was made in one other than the company's) are not converted or added to
  revenue. They appear in the payments list with their own currency.

Revenue appears on the company's **Revenue** page, its **Finance** tab, the dashboard **Overview**, and in the
Finance Director's reviews, which are told it is what Stripe reported.

### What ACOS stores

Only the amount, currency, mode, time and Stripe IDs of each payment, refund and dispute. Buyers' names, email
addresses and card details stay in Stripe: look the payment up in the Stripe Dashboard to see them. Agents never see
payments individually, only the totals.

### How often it reads

- **On a server or VPS**, the worker reads every `REVENUE_SYNC_SECONDS` (600 by default) for each company that sells
  something.
- **In serverless mode**, each run of the agents' workflow reads once: on its schedule (every 20 minutes) and when you
  use the dashboard.
- **Read now** on the Revenue page reads at once.

Each read looks back a little (a checkout can complete up to 24 hours after it starts), so nothing is missed between
reads. After you stop selling, ACOS keeps reading that offer's refunds and disputes for 180 days.

If Stripe is unreachable or rate-limits ACOS, the read is retried later. If the key lacks a permission, the error
is shown on the Revenue page and stays until a read succeeds.

## Stopping and replacing an offer

- **Stop selling** (Revenue page, two clicks) switches the Payment Link off in Stripe straight away, then republishes
  the landing page without the Buy section. If Stripe cannot be reached, nothing changes and you are told; you can
  also switch the link off in the Stripe Dashboard under **Payment Links**.
- **Asking for a new offer** while one is on sale replaces it once you approve the new one: ACOS switches the old link
  off and the page shows the new offer.
- **Closing a waitlist** that is selling is refused until you stop selling.
- **Disconnecting Stripe** is refused while an offer is on sale or being created, because ACOS needs the key to switch
  the link off. Stop selling first.

Payments recorded before an offer stopped stay in the books.

## Limitations

- **One-time prices only.** There are no subscriptions, coupons, taxes, shipping or quantities. Stripe's checkout
  handles receipts if you turn them on in your Stripe settings.
- **One offer per landing page at a time**, in the company's currency (GBP unless you changed it).
- **Fulfilment is up to you.** ACOS does not unlock anything after a payment: a shipped app stays free to open, and
  there are no accounts or licence keys. The Finance Director is told to offer only terms that are true today (such
  as early-access or founding-supporter terms) or that you asked for; delivering them is up to you.
- **Not tested against the real Stripe.** The code follows Stripe's documented API and is tested against a fake
  Stripe (`backend/tests/fake_stripe.py`). Stripe's API hosts were not reachable from where it was built, so try test
  mode first and check that a test payment appears before you go live.
- **Restricted-key permission names are taken from Stripe's documentation** and were not checked in the Stripe
  Dashboard. If a permission is named differently there, Stripe's error says which one is missing.
- **Inquiries are not counted.** ACOS does not take Stripe's inquiries (`warning_needs_response`, `warning_under_review`,
  `warning_closed`) off revenue. Check your Stripe Dashboard if an inquiry turns into a dispute: ACOS counts it from
  then on.
- **Stripe's fees and payouts are not tracked.**

## Trying it locally without a Stripe account

The tests use a fake Stripe that you can also run by hand (inside `backend`):

```bash
uv run python -m tests.fake_stripe --port 8766
```

Then start the API and the worker with `STRIPE_API_URL=http://127.0.0.1:8766` set in both terminals. Any well-formed
key works, for example `rk_test_` followed by twenty letters and digits. Its Payment Links open a fake checkout page
at `http://127.0.0.1:8766/pay/<id>`, whose **Pay** button records a paid checkout and goes on to the landing page's
thanks page.

With the fake GitHub from the README's [Tests](../README.md#tests) section, you can try the whole flow offline:
publish a landing page, connect the fake Stripe, ask for an offer, approve it, pay, and read the payment back.

## Configuration

| Variable | Default | What it does |
| --- | --- | --- |
| `REVENUE_SYNC_SECONDS` | `600` | How often the worker reads new payments for each company that sells something |
| `STRIPE_API_URL` | `https://api.stripe.com` | Only for testing against the fake Stripe |
| `STRIPE_TIMEOUT_SECONDS` | `30` | Timeout for each Stripe request |

The Stripe key is not a setting: connect it in the dashboard. It is encrypted with `SECRETS_KEY`, like the GitHub
token, so changing `SECRETS_KEY` means connecting Stripe again.
