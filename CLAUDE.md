# nest_sales_history — rules (Ardmore only)

- Sage is the golden source. Every Sales History row comes from Sage, under the Sage entity
  (Home, Ceramics, Fashion) the document is booked in. Sales per entity for any period
  (invoices less credit notes, excl VAT) must equal Sage to the cent. Never write rows
  from ERPNext invoices.
- Capture and posting (tills, Online, Hyde Park, posting to Sage) are not this app's
  business. Don't change them for reporting.
- Every Sage line is stored as Sage holds it. Invoice-wide discounts and rounding get their
  own line, so a document's rows add up to its header totals. Credit notes are signed
  negative here; adjustments keep Sage's sign and have counts_as_sale = 0.
- The nightly pull uses Sage's Created date (not the invoice date), from the day after
  the last good Nightly check, so a failed night catches up. Adjustments have no Created
  date and come by their own Date.
- A failed Sage read must be an error, never "no documents": month pulls replace whole
  months. Pharoh returns 502 when Sage didn't answer, and `_pages` raises on a short page.
- Item fields come from the ERPNext Item, while Sage category and stock on hand come from
  Sage Stock. Shop and inter-company come from Report Customer. `_stamp()` refreshes every
  row from these nightly. Blank stays blank.
- Sage Stock is for this report only. Never update ERPNext stock from it.
- Data starts 1 Oct 2025.
