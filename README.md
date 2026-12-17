# Nest Sales History (Ardmore)

One flat table of sales lines for Ardmore's reporting, read by Frappe Insights. Requires
`erpnext`. Ardmore only: the three Sage entities Home, Ceramics and Fashion are fixed in
the code.

## The rule

Sage is the golden source. Every row comes from Sage, under the entity the document is
booked in, so any period's sales per entity (invoices less credit notes, excl VAT) match
Sage to the cent. How sales are captured in ERPNext and posted to Sage is not this app's
business.

## What it holds

- **Sales History**: one row per Sage line, from 1 Oct 2025. Invoice-wide discounts and
  rounding get their own line, so a document's rows add up to its Sage totals. Customer
  adjustments are held but don't count as sales. Each row carries the Sage fields
  (rep, reference, message, delivery address, analysis categories, customer fields, unit
  price, discount, VAT %, Sage category, Sage stock on hand) and the ERPNext item's fields
  (category, sub-category, type, group, collection, design, colour, size, fabric,
  condition, dimensions, created date, sculptor, thrower, painter, item cost).
- **Report Customer**: the customer list. Shop and inter-company are set here; new Sage
  customers are added every night.
- **Sage Stock**: each entity's items in Sage (category, qty on hand, average cost),
  refreshed every night. For this report only.
- **Month End Stock**: Sage Stock saved on the 1st of each month (items with stock).
- **Sales History Check**: one row per entity per check: Sage's total, the table's
  total, the difference, and the documents that differed.

## How rows get in

- `load_sage(from_date, to_date, company)`: the one-off load or a repair, by document
  date, month by month. Replaces those months. System Manager only, runs in the background.
- Nightly at 02:00: Sage stock, then every invoice and credit note captured in Sage since
  the last good night (Sage's created date), plus adjustments by date. On the 1st: the
  month-end stock and a full check of last month, which pulls any differing month again.
- Every night all rows are refreshed from the ERPNext items, Sage Stock and the customer
  list. Results go on Sales History Check; System Managers get an email when one is not OK.

Pharoh endpoint: `TaxInvoice/get-sales-history-for-erpnext` (SageErpNextAPI), contract at
the top of the Sage section in `api.py`.

The previous system's spreadsheet loaders (`load_customers`, `load_items`, `load_sales`,
`delete_source`) are kept for reference loads.
