---
sop_id: SOP-SM-001
title: Inventory Replenishment & Out-of-Stock Recovery
version: 3.2
effective_date: 2026-03-01
next_review: 2027-03-01
owner: Director, Store Operations
applies_to: [store_manager, assistant_store_manager, inventory_specialist]
related_kpis: [SM_04, SM_01, SM_02]
related_sops: [SOP-SM-002, SOP-DM-002]
classification: Internal - Store Operations
---

# SOP-SM-001 — Inventory Replenishment & Out-of-Stock Recovery

## 1. Purpose
A customer who cannot find the product leaves without buying, and we lose that sale. Out-of-stocks
(OOS) are the single largest controllable driver of lost conversion in our stores. This SOP sets the
standard for keeping sellable product on the floor, finding gaps early, and recovering quickly when
supply is disrupted.

## 2. Scope
All Cascade Ridge Outfitters stores. Applies to all active SKUs in the store assortment, including
seasonal SKUs until they are formally exited through a clearance event.

## 3. Definitions
| Term | Definition |
|---|---|
| **SKU-day** | One active SKU in one store for one day. |
| **Out-of-stock (OOS) day** | A SKU-day where there is no sellable unit on the sales floor at any gap scan. This includes *true OOS* (system on-hand = 0) and *on-shelf gaps* (units exist in the backroom or system, but not on the floor). |
| **OOS Rate (KPI SM_04)** | OOS SKU-days ÷ total SKU-days × 100. |
| **Weeks of Supply (WOS)** | End on-hand units ÷ forecast weekly unit sales. |
| **Phantom inventory** | System shows on-hand > 0 but no units can be found. Must be corrected via cycle count. |
| **Gap scan** | Handheld scan of empty or low pegs and shelves, done at the times set in Section 5.2. |

## 4. Standards & Thresholds

| KPI | Green | Amber | Red |
|---|---|---|---|
| Out-of-Stock Rate (store, weekly) | **≤ 4.0%** | 4.1% – 6.0% | **> 6.0%** |
| OOS Rate — any single category (weekly) | ≤ 8.0% | 8.1% – 15.0% | > 15.0% |
| Weeks of Supply — core SKUs | 3.0 – 4.0 | 2.0 – 2.9 or 4.1 – 6.0 | < 2.0 or > 6.0 |
| Weeks of Supply — high-theft-tier SKUs | 2.5 – 3.5 | — | > 4.0 (shrink exposure) |

**Minimum presentation quantities:** Footwear: 1 pair per size in run on the wall + 2 in backstock
for sizes 8–11 (M) and 6–9 (W). Outerwear: 2 per size S–XL on floor. Accessories / consumables:
pegs and shelves must be filled to at least 50% capacity at store open.

## 5. Procedure

### 5.1 Daily — Open (before 10:00)
1. The Inventory Specialist pulls the **Low Stock / Zero On-Hand** report from the handheld.
2. Fill every floor gap that has backroom stock **before the store opens**. Priority order:
   Footwear → Outerwear → top-50 SKUs → everything else.
3. Any zero on-hand SKU whose last receipt was within 14 days → mark as **suspected phantom** and
   cycle-count it the same day.

### 5.2 Daily — Gap scans
- **13:00** and **17:00** on weekdays, plus **11:00 / 14:00 / 17:00** on Saturday and Sunday.
- A gap that is found must be filled within **60 minutes**, or logged as true OOS with a reason code
  (`NO-STOCK`, `IN-TRANSIT`, `DAMAGED`, `LOCATION-ERROR`).

### 5.3 Weekly — Replenishment review (Monday)
1. Review the **OOS Rate** for last week by category against Section 4.
2. For any SKU with WOS < 2.0, confirm that an open order exists (`on_order_units > 0`). If no order
   exists, raise a manual replenishment request to the Allocation team by **Tuesday 12:00**.
3. For any SKU that was OOS **3 or more days** last week, document the root cause in the weekly
   replenishment log: vendor, DC allocation, forecast miss, or execution.
4. Seasonal transition: from fiscal week 36, reduce seasonal camping target WOS to **≤ 2.0** and
   do not request manual orders. Excess stock moves to clearance per Merchandising direction.

### 5.4 Vendor or DC supply disruption
When Merchandising or Allocation announces a supply disruption (vendor delay, DC fill rate < 50%):
1. Within **24 hours**, identify the affected SKUs and their current WOS.
2. **Protect the size run:** consolidate the remaining sizes onto a single fixture. Do not leave
   half-empty walls.
3. **Redirect demand:** brief the floor team at the daily huddle on substitute products, e.g.
   Kestrel Summit Mid WP → other waterproof hiking boots in the assortment.
4. **Ship-to-home:** offer ship-from-DC or transfer from another store for any customer who asks
   for an OOS item. Log each one as a `SAVE` in the POS.
5. **Price adjustments are not a recovery tool.** Service-recovery discounts above the store's
   standard authority (see SOP-DM-002 Section 5.3) require DM approval. Recovering a sale with a discount
   swaps a lost-sales problem for a margin problem.
6. Report the expected impact on Net Sales vs Plan in the next weekly business review (WBR).

### 5.5 Escalation
| Condition | Action | Owner | Timeline |
|---|---|---|---|
| Store OOS rate > 6.0% for 1 week | Root-cause log + recovery plan shared with DM | Store Manager | Before WBR |
| Store OOS rate > 6.0% for 2 consecutive weeks | DM review; Allocation team engaged | District Manager | 48 hours |
| Category OOS > 15% caused by vendor/DC | Escalate to Merchandising via DM | District Manager | 24 hours |
| > 5 suspected phantom SKUs in one week | Full-category cycle count | Inventory Specialist | 72 hours |

## 6. Roles & Responsibilities
- **Store Manager** — accountable for the store's OOS Rate. Reviews it daily and owns the weekly
  replenishment review.
- **Inventory Specialist** — does the gap scans, cycle counts and receiving, and keeps the
  replenishment log.
- **Department Leads** — keep their department's floor presentation at the standards in Section 4.
- **District Manager** — reviews OOS in the WBR and escalates systemic issues to Merchandising.

## 7. Records
The replenishment log, cycle count results and gap-scan exceptions are kept for **13 months**.

## 8. Revision History
| Version | Date | Change |
|---|---|---|
| 3.2 | 2026-03-01 | Added Section 5.4.5. Discounts are not a recovery tool. |
| 3.1 | 2025-08-15 | Weekend gap-scan cadence increased to 3 per day. |
| 3.0 | 2024-02-01 | OOS definition expanded to include on-shelf gaps. |
