"""The landing page agents publish for a product: a fixed, platform-owned template filled with the Growth
Director's copy.

Agents choose the words and an accent colour, never markup or scripts: every piece of copy is HTML-escaped, the
page loads only its own stylesheet and script (enforced by a Content-Security-Policy), and its one script talks
only to this ACOS instance's public waitlist endpoints. No cookies, no third-party trackers.

When the owner has approved an offer, the page also shows it with a plain link to its Stripe Payment Link: buyers pay
on Stripe's own checkout page, and nothing about the payment passes through the page.
"""

from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import urlsplit

ACCENTS: dict[str, tuple[str, str]] = {  # light, dark
    "indigo": ("#4f46e5", "#a5b4fc"),
    "teal": ("#0f766e", "#5eead4"),
    "orange": ("#c2410c", "#fdba74"),
    "rose": ("#be123c", "#fda4af"),
    "emerald": ("#047857", "#6ee7b7"),
    "slate": ("#334155", "#cbd5e1"),
}
SIM_MARK = "[Simulated]"


def consent_text(company_name: str, product_name: str) -> str:
    return (f"I agree that {company_name} may email me about {product_name}, and I can ask for my email to be "
            "deleted at any time.")


def public_endpoint(api_base: str, site_key: str) -> str:
    return f"{api_base.rstrip('/')}/api/v1/public/sites/{site_key}"


def supabase_function(api_base: str, name: str) -> str:
    """The URL of a database function that pages call through Supabase's API in serverless mode (no ACOS server).
    See migration 0005."""
    return f"{api_base.rstrip('/')}/rest/v1/rpc/acos_public_{name}"


def _form_attributes(api_base: str, site_key: str, api_key: str) -> str:
    if api_key:  # serverless: the page calls Supabase directly with its public key
        return (f'data-endpoint="{_e(api_base.rstrip("/"))}" data-key="{_e(api_key)}" '
                f'data-site="{_e(site_key)}"')
    return f'data-endpoint="{_e(public_endpoint(api_base, site_key))}"'


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _e(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def _paragraphs(text: str) -> str:
    return "".join(f"<p>{_e(p.strip())}</p>" for p in re.split(r"\n\s*\n", str(text or "")) if p.strip())


def _head(title: str, description: str, api_base: str) -> str:
    csp = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
           f"connect-src {_origin(api_base)}; form-action 'none'; base-uri 'none'")
    icon = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect "
            "width='32' height='32' rx='8' fill='%23334155'/%3E%3C/svg%3E")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{html.escape(csp, quote=False).replace('"', '&quot;')}">
<meta name="referrer" content="strict-origin-when-cross-origin">
<title>{_e(title)}</title>
<meta name="description" content="{_e(description)}">
<meta property="og:type" content="website">
<meta property="og:title" content="{_e(title)}">
<meta property="og:description" content="{_e(description)}">
<link rel="icon" href="{icon}">
<link rel="stylesheet" href="style.css">
</head>"""


APP_LINK = "app/?utm_source=landing"


def _offer_section(offer: dict[str, Any]) -> str:
    test = ('<p class="test-note">Test mode: this checkout takes no real payments.</p>'
            if not offer.get("livemode") else "")
    return f"""
  <section class="wrap offer" id="buy" aria-labelledby="buy-title">
    <p class="eyebrow">Available now</p>
    <h2 id="buy-title">{_e(offer.get("name"))}</h2>
    {_paragraphs(offer.get("description", ""))}
    <p class="price"><strong>{_e(offer.get("price"))}</strong> <span class="muted">one-time payment</span></p>
    <a class="button" href="{_e(offer.get("url"))}">{_e(offer.get("button_label") or "Buy now")}</a>
    <p class="muted small">You pay on Stripe's secure checkout page. Your card details are never sent to this
       site.</p>
    {test}
  </section>"""


def render_index(copy: dict[str, Any], *, product_name: str, company_name: str, contact_email: str, api_base: str,
                 site_key: str, app_live: bool = False, api_key: str = "",
                 offer: dict[str, Any] | None = None) -> str:
    simulated = SIM_MARK in str(copy) or SIM_MARK in str(offer or "")
    banner = ('<div class="banner">This page was generated in ACOS simulation mode, without a real AI model.</div>'
              if simulated else "")
    benefits = "".join(f"<li><h3>{_e(b.get('title'))}</h3><p>{_e(b.get('description'))}</p></li>"
                       for b in copy.get("benefits", []))
    steps = "".join(f"<li>{_e(step)}</li>" for step in copy.get("how_it_works", []))
    faq = "".join(f"<details><summary>{_e(item.get('question'))}</summary><p>{_e(item.get('answer'))}</p></details>"
                  for item in copy.get("faq", []))
    message_prompt = copy.get("message_prompt") or "Anything you would like us to know?"
    cta = _e(copy.get("cta_label") or "Join the waitlist")
    join = f'<a class="secondary" href="#join">{cta}</a>'
    buy = (f'<a class="secondary" href="#buy">{_e(offer.get("button_label") or "Buy now")} · '
           f'{_e(offer.get("price"))}</a>' if offer else "")
    if app_live:  # the app is out: opening it comes first, the list becomes a way to hear about updates
        top_cta = f'<a class="top-cta" href="{APP_LINK}">Open the app</a>'
        free = "" if offer else "Free while in early access. "
        hero_cta = (f'<div class="actions"><a class="button" href="{APP_LINK}">Open the app</a>{buy or join}</div>'
                    f'<p class="app-note">{free}The app runs in your browser and keeps what you enter on your '
                    'device.</p>')
    elif offer:
        top_cta = f'<a class="top-cta" href="#join">{cta}</a>'
        hero_cta = f'<div class="actions"><a class="button" href="#join">{cta}</a>{buy}</div>'
    else:
        top_cta = f'<a class="top-cta" href="#join">{cta}</a>'
        hero_cta = f'<a class="button" href="#join">{cta}</a>'
    # The spec's pricing note is a plan; once something is on sale, the offer is the only price shown.
    pricing = "" if offer else f'<p class="pricing">{_e(copy.get("pricing_note"))}</p>'
    offer_section = _offer_section(offer) if offer else ""
    return f"""{_head(copy.get("page_title") or product_name, copy.get("meta_description", ""), api_base)}
<body>
{banner}
<header class="wrap top">
  <span class="brand">{_e(product_name)}</span>
  {top_cta}
</header>
<main>
  <section class="wrap hero">
    <p class="eyebrow">Early access</p>
    <h1>{_e(copy.get("headline"))}</h1>
    <p class="lede">{_e(copy.get("subheadline"))}</p>
    {hero_cta}
  </section>
  <section class="wrap problem" aria-labelledby="problem-title">
    <h2 id="problem-title">The problem</h2>
    {_paragraphs(copy.get("problem", ""))}
  </section>
  <section class="wrap" aria-labelledby="benefits-title">
    <h2 id="benefits-title">What you get</h2>
    <ul class="benefits">{benefits}</ul>
  </section>
  <section class="wrap" aria-labelledby="how-title">
    <h2 id="how-title">How it works</h2>
    <ol class="steps">{steps}</ol>
    <p class="audience">{_e(copy.get("audience"))}</p>
    {pricing}
  </section>{offer_section}
  <section class="wrap join" id="join" aria-labelledby="join-title">
    <h2 id="join-title">{_e(copy.get("cta_label") or "Join the waitlist")}</h2>
    <p>{_e(copy.get("signup_prompt"))}</p>
    <form id="waitlist" class="signup" {_form_attributes(api_base, site_key, api_key)} novalidate>
      <label for="email">Email address</label>
      <div class="row">
        <input id="email" name="email" type="email" autocomplete="email" maxlength="254" required
               placeholder="you@company.com">
        <button type="submit">{_e(copy.get("cta_label") or "Join the waitlist")}</button>
      </div>
      <label for="message">{_e(message_prompt)} <span class="muted">(optional)</span></label>
      <textarea id="message" name="message" rows="3" maxlength="1000"></textarea>
      <div class="hp" aria-hidden="true">
        <label for="website">Leave this field empty</label>
        <input id="website" name="website" type="text" tabindex="-1" autocomplete="off">
      </div>
      <label class="consent">
        <input type="checkbox" name="consent" required>
        <span>{_e(consent_text(company_name, product_name))} <a href="privacy.html">Privacy notice</a></span>
      </label>
      <p class="status" role="status" aria-live="polite"></p>
    </form>
  </section>
  <section class="wrap" aria-labelledby="faq-title">
    <h2 id="faq-title">Questions</h2>
    <div class="faq">{faq}</div>
  </section>
</main>
<footer class="wrap foot">
  <p>{_e(product_name)} is being built by {_e(company_name)}. Contact:
     <a href="mailto:{_e(contact_email)}">{_e(contact_email)}</a> · <a href="privacy.html">Privacy</a></p>
  <p class="muted">No cookies. Visits are counted anonymously.</p>
</footer>
<script src="site.js"></script>
</body>
</html>
"""


def render_privacy(*, product_name: str, company_name: str, contact_email: str, api_base: str,
                   app_live: bool = False, offer: dict[str, Any] | None = None) -> str:
    contact = f'<a href="mailto:{_e(contact_email)}">{_e(contact_email)}</a>'
    payments_section = f"""
  <h2>Payments</h2>
  <p>If you buy {_e(offer.get("name"))}, you pay on a checkout page run by Stripe, which processes your payment under
     its own privacy policy. Your card details go to Stripe, not to this site. {_e(company_name)} sees your purchase
     in its Stripe account, including the name and email address you give at checkout, to provide what you bought,
     handle refunds and keep the records the law requires.</p>""" if offer else ""
    sharing = ("We do not sell your information. Payments are processed by Stripe, as described above; everything "
               "else is stored in the operator's own workspace." if offer else
               "We do not sell or share your information. It is stored in the operator's own workspace.")
    app_section = f"""
  <h2>The {_e(product_name)} app</h2>
  <p>The app runs in your browser. What you enter is kept in your browser's storage on your device; we do not
     receive it. The app's security policy stops it from making requests to any server, with one exception: each
     time the app is opened it adds one to an anonymous daily count per traffic source, which identifies no one
     (browsers that send Do Not Track or Global Privacy Control are not counted). Clearing your browser's data for
     this site deletes what the app stored.</p>""" if app_live else ""
    return f"""{_head(f"Privacy notice · {product_name}", f"How {product_name} handles waitlist data.", api_base)}
<body>
<header class="wrap top"><a class="brand" href="./">{_e(product_name)}</a></header>
<main class="wrap prose">
  <h1>Privacy notice</h1>
  <p>This page explains what happens to the information you give when you join the {_e(product_name)} waitlist.
     {_e(product_name)} is being built by {_e(company_name)}, which you can contact at {contact}.</p>
  <h2>What we collect</h2>
  <ul>
    <li>Your email address.</li>
    <li>Your message, if you write one.</li>
    <li>Where you came from (for example the name of the site that linked here), and when you agreed to be
        contacted.</li>
  </ul>
  <h2>Why</h2>
  <p>To tell you when {_e(product_name)} is ready, and to answer your message. We rely on your consent, which you
     can withdraw at any time.</p>
  <h2>What we do not collect</h2>
  <p>This site sets no cookies and uses no third-party trackers. Page visits are counted as anonymous daily totals
     per traffic source; nothing that identifies you is stored with them, and browsers that send Do Not Track or
     Global Privacy Control are not counted. The page is hosted by GitHub Pages, which may process technical data
     such as your IP address to deliver it.</p>
{app_section}{payments_section}
  <h2>Sharing</h2>
  <p>{sharing}</p>
  <h2>Your rights</h2>
  <p>Write to {contact} to see, correct or delete your information, or to leave the waitlist.</p>
  <p><a href="./">Back to {_e(product_name)}</a></p>
</main>
</body>
</html>
"""


def render_thanks(*, product_name: str, company_name: str, contact_email: str, api_base: str) -> str:
    """Where Stripe sends buyers after checkout. It confirms nothing by itself: Stripe's receipt does."""
    contact = f'<a href="mailto:{_e(contact_email)}">{_e(contact_email)}</a>'
    return f"""{_head(f"Thank you · {product_name}", f"Thank you for supporting {product_name}.", api_base)}
<body>
<header class="wrap top"><a class="brand" href="./">{_e(product_name)}</a></header>
<main class="wrap prose">
  <h1>Thank you</h1>
  <p>Thank you for supporting {_e(product_name)}. Your payment was made on Stripe's checkout page; any receipt
     comes from Stripe or from {_e(company_name)}.</p>
  <p>Questions about your purchase, or a refund: write to {contact}.</p>
  <p><a href="./">Back to {_e(product_name)}</a></p>
</main>
</body>
</html>
"""


STYLE_CSS = """:root {
  --accent: ACCENT_LIGHT;
  --bg: #ffffff;
  --surface: #f6f7f9;
  --text: #0f172a;
  --muted: #5b6475;
  --border: #e2e5ea;
  --on-accent: #ffffff;
  color-scheme: light dark;
}
@media (prefers-color-scheme: dark) {
  :root {
    --accent: ACCENT_DARK;
    --bg: #0b0f17;
    --surface: #141a24;
    --text: #e8ecf2;
    --muted: #9aa4b2;
    --border: #253041;
    --on-accent: #0b0f17;
  }
}
* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body { margin: 0; background: var(--bg); color: var(--text); font: 17px/1.6 system-ui, -apple-system, "Segoe UI",
  Roboto, sans-serif; -webkit-font-smoothing: antialiased; }
a { color: var(--accent); }
.wrap { width: 100%; max-width: 760px; margin: 0 auto; padding: 0 20px; }
.banner { background: #fef3c7; color: #78350f; text-align: center; font-size: 14px; padding: 8px 16px; }
.top { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding-top: 20px;
  padding-bottom: 20px; }
.brand { font-weight: 700; color: var(--text); text-decoration: none; }
.top-cta { font-size: 15px; font-weight: 600; text-decoration: none; }
.hero { padding-top: 48px; padding-bottom: 8px; }
.eyebrow { color: var(--accent); font-weight: 600; font-size: 14px; letter-spacing: .04em; text-transform: uppercase;
  margin: 0 0 12px; }
h1 { font-size: clamp(32px, 6vw, 48px); line-height: 1.12; letter-spacing: -0.02em; margin: 0 0 16px;
  text-wrap: balance; }
h2 { font-size: 24px; line-height: 1.25; margin: 0 0 16px; letter-spacing: -0.01em; }
h3 { font-size: 17px; margin: 0 0 4px; }
.lede { font-size: 20px; color: var(--muted); margin: 0 0 28px; max-width: 40em; }
.button, button { display: inline-block; background: var(--accent); color: var(--on-accent); border: 0;
  border-radius: 10px; padding: 12px 20px; font: inherit; font-weight: 600; text-decoration: none; cursor: pointer; }
button:disabled { opacity: .6; cursor: progress; }
.actions { display: flex; flex-wrap: wrap; gap: 12px 20px; align-items: center; }
.secondary { font-weight: 600; text-decoration: none; padding: 12px 4px; }
.app-note { color: var(--muted); font-size: 15px; margin: 14px 0 0; }
main > .wrap + .wrap { margin-top: 56px; }  /* beats .wrap's margin: 0 auto */
.problem p { font-size: 18px; }
.benefits { list-style: none; padding: 0; margin: 0; display: grid; gap: 14px;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); }
.benefits li { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 18px; }
.benefits p { margin: 0; color: var(--muted); font-size: 15px; }
.steps { padding-left: 22px; margin: 0 0 20px; }
.steps li { margin-bottom: 8px; }
.audience, .pricing { color: var(--muted); margin: 8px 0 0; }
.offer { border: 2px solid var(--accent); border-radius: 16px; padding: 28px 24px; max-width: 720px; }
.offer .price { font-size: 22px; margin: 16px 0 18px; }
.small { font-size: 14px; margin: 14px 0 0; }
.test-note { background: #fef3c7; color: #78350f; border-radius: 8px; padding: 8px 12px; font-size: 14px;
  margin: 12px 0 0; }
.join { background: var(--surface); border: 1px solid var(--border); border-radius: 16px; padding: 28px 24px;
  max-width: 720px; }
.signup label { display: block; font-weight: 600; font-size: 15px; margin: 14px 0 6px; }
.signup .row { display: flex; gap: 10px; flex-wrap: wrap; }
input[type=email], textarea { flex: 1 1 240px; width: 100%; min-width: 0; font: inherit; color: var(--text);
  background: var(--bg); border: 1px solid var(--border); border-radius: 10px; padding: 11px 13px; }
input:focus-visible, textarea:focus-visible, button:focus-visible, a:focus-visible { outline: 3px solid var(--accent);
  outline-offset: 2px; }
.signup .consent { display: flex; gap: 10px; align-items: flex-start; font-weight: 400; font-size: 14px;
  color: var(--muted); }
.consent input { margin-top: 4px; }
.hp { position: absolute; left: -10000px; width: 1px; height: 1px; overflow: hidden; }
.status { min-height: 1.6em; margin: 12px 0 0; font-weight: 600; }
.status.error { color: #dc2626; }
.done .row, .done textarea, .done .consent, .done label { display: none; }
.faq details { border-bottom: 1px solid var(--border); padding: 14px 0; }
.faq summary { cursor: pointer; font-weight: 600; }
.faq p { color: var(--muted); margin: 8px 0 0; }
.muted { color: var(--muted); font-weight: 400; }
.foot { margin-top: 56px; border-top: 1px solid var(--border); padding-top: 20px; padding-bottom: 40px; font-size: 14px;
  color: var(--muted); }
.foot p { margin: 4px 0; }
.prose { padding-bottom: 48px; }
.prose h1 { font-size: 34px; margin-top: 24px; }
.prose h2 { font-size: 20px; margin-top: 28px; }
@media (max-width: 520px) {
  body { font-size: 16px; }
  .hero { padding-top: 24px; }
  .lede { font-size: 18px; }
  .join, .offer { padding: 22px 20px; border-radius: 0; border-left: 0; border-right: 0; }
  .signup .row button { width: 100%; }
}
"""

SITE_JS = """(function () {
  "use strict";
  var form = document.getElementById("waitlist");
  if (!form) return;
  var endpoint = form.getAttribute("data-endpoint");
  // With a key, the page calls database functions through Supabase's API (ACOS without a server); errors come back
  // as {ok: false, status} there. Without one, it calls the ACOS server's public endpoints.
  var apiKey = form.getAttribute("data-key");
  var siteKey = form.getAttribute("data-site");
  function send(kind, payload) {
    if (!apiKey) {
      // A text/plain body keeps this a simple cross-origin request (no preflight).
      return fetch(endpoint + "/" + kind, { method: "POST", body: JSON.stringify(payload) })
        .then(function (res) { return res.ok ? 200 : res.status; });
    }
    payload.site_key = siteKey;
    var headers = { "Content-Type": "application/json", apikey: apiKey };
    if (/^eyJ/.test(apiKey)) headers.Authorization = "Bearer " + apiKey;
    return fetch(endpoint + "/rest/v1/rpc/acos_public_" + kind, {
      method: "POST", headers: headers, body: JSON.stringify(payload)
    }).then(function (res) {
      if (!res.ok) return res.status;
      return res.json().then(function (data) { return data && data.ok === false ? data.status || 500 : 200; });
    });
  }
  var params = new URLSearchParams(window.location.search);
  function clean(value) {
    return String(value || "").toLowerCase().replace(/[^a-z0-9._-]/g, "").slice(0, 60);
  }
  var source = clean(params.get("utm_source") || params.get("ref"));
  if (!source && document.referrer) {
    try {
      var host = new URL(document.referrer).hostname.replace(/^www\\./, "");
      if (host && host !== window.location.hostname) source = clean(host);
    } catch (e) { /* ignore a malformed referrer */ }
  }
  source = source || "direct";

  // Anonymous visit count. Browsers that ask not to be tracked are not counted.
  var optedOut = navigator.globalPrivacyControl === true || navigator.doNotTrack === "1";
  if (!optedOut) {
    var visit = { source: source, path: window.location.pathname.slice(0, 200) };
    try {
      if (apiKey || !(navigator.sendBeacon && navigator.sendBeacon(endpoint + "/visit", JSON.stringify(visit)))) {
        send("visit", visit).catch(function () {});
      }
    } catch (e) { /* counting is best effort */ }
  }

  var status = form.querySelector(".status");
  var button = form.querySelector("button");
  function show(text, isError) {
    status.textContent = text;
    status.classList.toggle("error", Boolean(isError));
  }
  form.addEventListener("submit", function (event) {
    event.preventDefault();
    var email = form.elements.email;
    if (!email.value.trim() || !email.checkValidity()) {
      show("Please enter a valid email address.", true);
      email.focus();
      return;
    }
    if (!form.elements.consent.checked) {
      show("Please tick the box to agree to be contacted.", true);
      return;
    }
    button.disabled = true;
    show("Joining\\u2026", false);
    var body = {
      email: email.value.trim(),
      message: form.elements.message.value,
      source: source,
      consent: true,
      website: form.elements.website.value
    };
    send("signup", body)
      .then(function (code) {
        if (code === 200) {
          form.reset();
          form.classList.add("done");
          show("Thanks, you're on the list. We'll be in touch.", false);
        } else if (code === 429) {
          show("Too many attempts. Please try again in a few minutes.", true);
        } else if (code === 410) {
          show("This waitlist is closed.", true);
        } else if (code === 422) {
          show("Please check your email address.", true);
        } else {
          show("Something went wrong. Please try again later.", true);
        }
      }, function () {
        show("We could not reach the server. Please try again later.", true);
      })
      .then(function () { button.disabled = false; });
  });
})();
"""


def render_site(copy: dict[str, Any], *, product_name: str, company_name: str, contact_email: str, api_base: str,
                site_key: str, site_url: str | None = None, app_live: bool = False,
                api_key: str = "", offer: dict[str, Any] | None = None) -> dict[str, str]:
    """All files of the landing page, by path (the app, when there is one, lives under app/ and is separate).

    ``thanks.html`` is written once something is on sale and stays in the repository afterwards, so a buyer who was
    already at checkout when the offer stopped still lands on it."""
    light, dark = ACCENTS.get(str(copy.get("accent")), ACCENTS["indigo"])
    common = {"product_name": product_name, "company_name": company_name, "contact_email": contact_email,
              "api_base": api_base}
    where = f" at {site_url}" if site_url else ""
    files = {
        "index.html": render_index(copy, site_key=site_key, app_live=app_live, api_key=api_key, offer=offer,
                                   **common),
        "privacy.html": render_privacy(app_live=app_live, offer=offer, **common),
        "style.css": STYLE_CSS.replace("ACCENT_LIGHT", light).replace("ACCENT_DARK", dark),
        "site.js": SITE_JS,
        ".nojekyll": "",
        "README.md": (f"# {product_name}: landing page\n\nPublished with GitHub Pages{where}. This repository is "
                      "generated by ACOS: changes made here are overwritten the next time ACOS publishes the page. "
                      "Waitlist signups go to the owner's ACOS workspace, not to this repository."
                      + (" The app under app/ is built in the product's own repository (web/) and published here "
                         "by ACOS." if app_live else "")
                      + (" Payments go through a Stripe Payment Link on the owner's Stripe account." if offer else "")
                      + "\n"),
    }
    if offer:
        files["thanks.html"] = render_thanks(**common)
    return files
