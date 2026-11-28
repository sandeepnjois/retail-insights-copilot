# Business Roadmap (private)

How to turn the copilot into a business that delivers real outcomes for clients and is sustainable for me.
Companion to the product [ROADMAP.md](ROADMAP.md). Market notes reflect what I know as of late 2026.
Verify current competitor offerings and prices before relying on them.

---

## The short answer

1. **Start services-led, product-backed.** Sell paid pilots and implementations that deploy *my core
   solution* inside the client's cloud. I keep ownership of the core and **license** it; I never sell the
   IP outright, and I don't do hourly consulting.
2. **Pick one beachhead:** multi-location operations businesses (retail, pharmacy, QSR, distribution) in
   the **mid-market**, with daily operational data and field managers, ideally already on Power BI or a
   cloud data platform.
3. **Convert every pilot into an annual subscription**, deployed in the client's own cloud and sold
   through cloud marketplaces where possible. This answers the "we won't give our data to a SaaS"
   objection directly.
4. **Productise as I go.** Every client requirement becomes configuration or a reusable module in the
   core, never a client-specific fork. Implementation time per client should drop from months, to
   weeks, to days.
5. **Add hosted SaaS later** for smaller businesses, once onboarding is mostly self-serve and there are
   packaged connectors to the systems they use (Shopify, Zoho, Tally, Odoo, QuickBooks and similar).
6. **Expand to other verticals as "vertical packs"**: a KPI catalog, driver tree, SOP templates and
   connectors on the same core. Only do this after the first vertical repeats without me in the room.

**What not to do:** build every roadmap feature before selling; position as a horizontal "chat with any
data" tool; build custom one-off solutions; price per hour.

---

## 1. The opportunity and the gap

Almost every business has transactional and operational data, and most have some analytics. Few get
decisions out of it.

- **Answers stop at "what happened".** Dashboards and BI copilots describe; managers still have to work
  out *why* and *what to do*.
- **KPI logic is scattered.** It's buried in BI reports, spreadsheets and people's heads, so numbers
  don't match and trust erodes.
- **No link to the organisation's standards or to action.** Insights don't reach the SOPs, the field
  manager or the system where work happens.
- **Data isn't AI-ready.** Mid-market firms rarely have a data team to curate semantic models for
  platform AI features.

**The gap to own:** *decisions and outcomes for operations leaders.* That means governed KPIs plus driver
trees plus SOPs plus actions, on top of whatever data and BI stack the client already has, live in
weeks.

### Competitive landscape (verify; this moves fast)

| Category | Examples | Their strength | Where we're different |
|---|---|---|---|
| BI-tool copilots | Copilot in Power BI / Fabric, Tableau (Pulse, agents), Looker with Gemini, Qlik | Already inside the tool people use | Tied to one tool; describe dashboards; no SOPs, driver trees or actions; little vertical depth |
| Data-platform assistants | Databricks Genie / AI-BI, Snowflake Cortex Analyst, Fabric data agents | Close to the data; cheap if already on the platform | Need a data team to curate; built for analysts, not field managers |
| AI analytics vendors | ThoughtSpot and many startups | Polished natural-language analytics | Mostly horizontal; usually SaaS-only; weaker on operational workflows |
| Consultancies / SIs | Big 4, Microsoft partners, boutique data firms | Relationships, delivery capacity | Custom builds, slow and expensive, no reusable product. **Also my best channel partners** |

**Positioning in one line:** *"An operations decision copilot that works on top of your data and BI,
inside your cloud, live in weeks, and shows its work."*

Durable advantages to build:
- Vertical depth: KPI packs, driver trees and SOP grounding.
- Stack-agnostic, in-tenant deployment.
- Speed of implementation through accelerators.
- Trust: citations, audit, evaluation.

---

## 2. Deployment & the data-trust question

You're right that many companies won't send operational data to a third-party SaaS. Larger and regulated
companies especially; smaller businesses much less so. So offer the deployment that fits each buyer from
the same core (ROADMAP theme 15):

| Model | How it works | Fits | Trust | My operating burden | Margin |
|---|---|---|---|---|---|
| **Customer-managed licence** | Deployed in their cloud or on-premises; their IT runs it; I provide releases and support | Enterprises with strict policies and an IT team | Highest | Low ops, higher support | Good |
| **BYOC / managed in their cloud** | Runs in *their* subscription; I operate it through a scoped role | Mid-market without a platform team | High: data never leaves their tenant | Medium | Good |
| **Single-tenant hosted** | My cloud, one isolated stack per client | Mid-market comfortable with a vendor | Medium | Medium to high | Medium |
| **Multi-tenant SaaS** | Shared platform, isolated tenants | Small businesses, self-serve | Lowest for big firms, fine for SMEs | Low per client at scale | Highest at scale |

**Recommendation:** lead with **"in your cloud"** (BYOC or customer-managed) for mid-market and
enterprise. Add multi-tenant SaaS only for the small-business tier later.

- **Use their LLM endpoint** (Azure OpenAI, Bedrock or Vertex in *their* subscription), so prompts and
  data never leave their boundary. This is already possible thanks to the gateway abstraction.
- **Sell through cloud marketplaces** (Azure Marketplace, AWS Marketplace) as private offers. Clients can
  often pay from existing cloud commitments, which shortens procurement noticeably.
- **Have a "trust kit" ready before the first pilot:**
  - Architecture and data-flow diagram, and a security overview (the existing audit and tracing are
    strong talking points).
  - A data processing agreement and a "no training on your data" commitment.
  - Penetration-test results.
  - Later, SOC 2 / ISO 27001 as enterprise deals require.
  - Comply with the local privacy law where I sell, e.g. India's DPDP Act and GDPR for EU clients.

---

## 3. Who to sell to first (ideal customer profile)

**Beachhead:** multi-location operations businesses. The existing demo, persona model and SOP grounding
fit them directly.

| Attribute | Target |
|---|---|
| Industry | Specialty retail, pharmacy chains, supermarkets, QSR / restaurant chains, consumer distributors |
| Size | Mid-market: about 20-500 locations (or equivalent business units) |
| Data | POS / ERP data in a database, warehouse or lakehouse; ideally Power BI already in use |
| Pain | Field managers drowning in reports; slow weekly reviews; recurring leakage (stock-outs, shrink, labor overspend, markdowns) |
| Economic buyer | COO, Head of Retail / Operations, CFO |
| Champion | Regional / district operations lead, or the BI / analytics lead |
| Users | Store, district and area managers; category and merchandising teams |

**Value drivers to quantify in every deal** (these are where money is visible):
- Lost sales from out-of-stocks
- Shrink
- Labor cost versus traffic
- Markdown and discount leakage
- Hours spent preparing weekly reviews
- How fast an issue is noticed and acted on

**Why not tiny businesses first:** their data is scattered (spreadsheets, accounting tools, e-commerce
platforms), budgets are small, and they need fully self-serve onboarding. Good market, but a later
phase (Phase 3), with packaged connectors and SaaS pricing.

**Later verticals** (same core, new vertical pack):

| Vertical | KPI tree example | Typical sources |
|---|---|---|
| Manufacturing | OEE = availability × performance × quality | MES, ERP, maintenance |
| Distribution / logistics | On-time-in-full, cost per order | WMS, TMS |
| Healthcare clinics / diagnostics | Utilisation, turnaround time, revenue per visit | HIS / LIS, billing |
| Hospitality | RevPAR = occupancy × ADR | PMS, POS |
| Branch banking / NBFC | Productivity per branch, collections | Core banking, CRM |

Choose the next vertical by where the first clients' peers and my partners pull, not by size alone.

---

## 4. How the business model evolves

| Phase | Timing (indicative) | Goal | Offer | Revenue | Exit criteria |
|---|---|---|---|---|---|
| **0. Validate** | 0-3 months | Confirm the pain and willingness to pay | Demo, discovery calls, a free "data readiness check" | None or minimal | 20-30 discovery conversations; 3 design partners; 1 signed paid pilot |
| **1. Paid pilots → implementations** | 3-12 months | First paying clients; learn what repeats | Fixed-price pilot (4-6 weeks, clear success criteria), then implementation plus annual licence | Pilot fees, implementation fees, first subscriptions | 3-5 paying clients; 2 reference cases with measured outcomes |
| **2. Productised vertical** | 12-24 months | Make it repeatable | A packaged "Ops Decision Copilot" for the vertical, marketplace listing, standard tiers | Mostly recurring licences; implementation shrinks | Implementation under 4 weeks; partner-led delivery on at least 1 deal |
| **3. Scale** | 24+ months | Breadth | Partner channel, SaaS tier for SMEs, second vertical pack | Recurring revenue dominates | Growth without me on every deal |

**The services-trap rule:** services exist to *fund and teach* the product. If a client asks for
something, it goes into the core as configuration or a module. If it can't, it's a separately priced
custom job, and I'm wary of taking it.

---

## 5. Pricing & packaging (hypotheses to test)

**Structure**
- **Paid pilot:** fixed fee for 4-6 weeks on the client's data, with agreed success criteria. The fee is
  credited against year one if they convert. A paid pilot filters out tyre-kickers.
- **Implementation:** fixed scope covering connect, map KPIs, load SOPs, set up SSO and deploy. This
  should fall over time as the accelerators mature.
- **Annual subscription:** priced by **locations / business units** (scales with the client's value),
  with user bands, rather than per seat. Per-seat pricing discourages rollout to field managers.
- **Modules:** forecasting and simulation, connectors and actions, embedded BI, automated insights and
  alerts.
- **Model usage:** included up to a fair-use limit, or none at all when the client brings their own LLM
  endpoint.
- **Support tiers:** standard and premium (SLA, success manager).

**Anchor on value, not cost.** An illustrative example (replace with real client numbers):
- A 100-store retailer with about $50M in annual sales.
- If the copilot helps recover 0.5% of sales through fewer stock-outs and less shrink, that is about
  $250k a year of value.
- A subscription at roughly 10-20% of the value *demonstrated in the pilot* is an easy decision for
  them, and a strong business for me.

In India the absolute numbers will be lower; keep the same value logic and test price points across the
first deals.

**Outcome-based pricing** (a share of measured gains) is attractive but hard to measure and dispute-prone.
Use it at most as a bonus component once value tracking (ROADMAP theme 20) is solid.

---

## 6. Go-to-market

1. **Founder-led sales first.** Personal network, former colleagues and LinkedIn. Every early deal
   teaches the product.
2. **Content that shows outcomes.** Short screen recordings, for example "Why did sales drop at store
   S101? Answered in 40 seconds, with the SOP action". Write about operations problems, not about AI.
3. **The demo:** the Cascade Ridge tenant with a scripted path per persona, plus the admin and trace
   screens to prove trust and governance.
4. **Partner channel:** Microsoft / Power BI partners and data consultancies. They have the clients and
   the data access but no AI product. Offer referral or resale margins, or a delivery-partner licence.
   This is the fastest route to scale without a big sales team.
5. **Cloud marketplaces:** listing plus private offers (Azure first if clients are Power BI-heavy). Join
   partner programmes for co-selling.
6. **Industry presence:** retail and operations associations, meetups and webinars, e.g. the Retailers
   Association of India if starting in India.

**Pilot playbook**
1. Discovery call: pain, data, stack, decision-maker.
2. Data readiness check (1-2 weeks): connect read-only, profile the data, extract KPIs from their BI.
3. Pilot (4-6 weeks):
   - 1-2 personas and 5-10 governed KPIs, with their SOPs loaded.
   - Weekly check-ins with users.
   - Success criteria agreed upfront, for example:
     - accuracy of at least 90% on an agreed set of questions;
     - managers use it weekly;
     - weekly-review preparation time cut in half;
     - at least one issue found and acted on, with a measurable impact.
4. Close-out: present the measured value, then propose the annual subscription and the rollout plan.

---

## 7. Protecting the business

- **IP ownership:**
  - I own the core platform, accelerators and vertical packs.
  - The client owns their data and their tenant configuration.
  - Contracts grant a *licence* to use the core and contain no work-for-hire on the core.
  - Have a lawyer draft a master services agreement plus a licence template early.
- **Current employment:** if I'm employed, check my contract's IP-assignment and outside-business clauses
  *before* selling. Be careful that the core was built on my own time and equipment.
- **Company setup:** incorporate (e.g. a private limited company) before the first paid deal; get proper
  invoicing, tax registration and a business bank account.
- **Open-source licence hygiene:** the core is distributed into client environments, so avoid copyleft
  (AGPL/GPL) components. The current choices are permissive (e.g. RustFS is Apache-2.0, and pypdf was
  chosen over AGPL PyMuPDF). Keep a dependency licence report in CI.
- **LLM and cloud terms:** use enterprise API terms with no training on client data. Pass client data only
  to providers the client has approved.
- **Insurance:** professional indemnity and cyber cover, once contracts are signed.

---

## 8. Product priorities driven by the business

What a first paying pilot actually needs (the numbers refer to [ROADMAP.md](ROADMAP.md) themes):

| Must have for pilot 1 | Why |
|---|---|
| 13 SSO and authorisation (real login, their identity provider) | No enterprise pilot runs on a dev login |
| 15 In-client deployment (infrastructure-as-code for their cloud) | Answers the data-trust objection |
| 16 Connector to their data platform, with schema discovery | Their data, not the demo data |
| 17 Power BI KPI extraction | Their numbers match their reports, which builds instant trust and speeds onboarding |
| 10 Semantic layer and 9 Verified queries | Accuracy; one wrong number loses the client |
| Evaluation on *their* questions (grow `eval/`) | Proves accuracy in the pilot report |
| 20 (light) Value tracking: decisions and actions logged | Evidence for the renewal |

**Strong differentiators to have soon after:**
- 2 Driver-tree diagnostics
- 3 Automated insights
- 4 Alerts

**Defer until clients ask:**
- 8 Memory
- 5 Infographics
- Many connectors
- 1 Full simulation

---

## 9. Team & capacity

- **Phase 0-1:** solo is workable for 1-2 pilots at a time. Keep scope tight and reuse everything.
- **First additions,** as revenue allows:
  - a domain and sales partner with an operations background, who opens doors and speaks the client's
    language;
  - a data engineer for implementations.
- **Delivery partners** (an SI or consultancy) for implementation capacity, so I can stay on product and
  key deals.
- **Advisers:** one retail operations leader and one person who has sold enterprise software. Offer small
  equity or a fee.

---

## 10. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Platform vendors bundle "chat with your data" for free | Compete on vertical depth, SOP and action workflows, multiple BI tools, in-tenant deployment and implementation speed, not on generic Q&A |
| A wrong number destroys trust | Semantic layer, verified queries, citations, evaluation gates, and "show your work" explainability |
| Becoming a consultancy | The services-trap rule; track implementation days per client and drive them down |
| Client data isn't ready | A paid data-readiness check; prefer clients with a basic warehouse or BI; offer data cleanup only as a scoped add-on |
| Long enterprise sales cycles | Start mid-market; use marketplaces and partners; keep pilots small and paid |
| LLM cost and latency | Bring-your-own endpoint, model tiering (smaller models for suggestions and summaries), caching and verified queries |
| Founder bandwidth | Partners for delivery; strict prioritisation (section 8); say no to off-strategy deals |
| IP or employment conflicts | Legal review before the first sale (section 7) |

---

## 11. Scorecard

| Horizon | Targets (suggested) |
|---|---|
| 90 days | 25 discovery conversations · 3 design partners · 1 paid pilot signed · trust kit ready · SSO and in-client deployment working |
| 6 months | 2-3 pilots done · 2 converted to annual subscriptions · first measured-outcome case study |
| 12 months | 5+ paying clients · implementation under 4 weeks · 1 partner actively reselling · marketplace listing live |
| 24 months | Recurring revenue is the majority · second vertical pack · SaaS tier for smaller businesses launched |

**Metrics to watch:**
- Pilot-to-subscription conversion
- Time to first insight on client data
- Weekly active managers
- Decisions and actions logged
- Measured KPI impact per client
- Implementation days per client (should fall)
- Gross margin
- Renewal rate

---

## 12. Next 30 days

- [ ] Write the one-page offer: the problem, outcome, pilot scope, price range, deployment options
- [ ] Record 3 demo videos (store manager "why", district manager "where to focus", uploads and ad-hoc
      analysis)
- [ ] List 50 target companies in the beachhead and 10 warm introductions; start discovery calls
- [ ] Identify 3 Power BI or data consultancies to approach as partners
- [ ] Draft the trust kit: architecture and data-flow diagram, security overview, data processing
      agreement template
- [ ] Legal check: employment contract and IP; plan incorporation
- [ ] Build: SSO, an in-client deployment template and a Power BI KPI extractor prototype (themes 13, 15
      and 17)
