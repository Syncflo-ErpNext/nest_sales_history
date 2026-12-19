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
- A clearly wrong item field is left blank (Russell, 17 Dec 2026). Clearly wrong means one of
  these: part of a made-up filler set ("Monkey Weights / Magnolia / Qalakabusha / Wallpaper" or
  "Acacia / Amber / Bonnie / Acrylic / Small") that the item name doesn't mention; a value the
  item's own name contradicts; or a size more than 5% off the name's size. Applied to
  Cheri's Home/Fashion workbook on 17 Dec 2026; run the same rules on Jon's Ceramics workbook.
- Our job ends when every Item field matches Sage, Cheri's workbook or Jon's workbook (a
  workbook blank clears the field). Ardmore then cleans up the rest themselves from a full
  Items export.
- An item in no workbook has its six attribute fields (sub-category, collection, design, colour,
  base cloth, size) blanked, because values we imported may be our own errors (Russell,
  17 Dec 2026). Done for the 929 Home/Fashion items outside Cheri's workbook; do the same for
  Ceramics items outside Jon's.
- Jon's workbook (18 Dec 2026), matched on SKU; SKUs not in ERPNext are ignored, never added:
  - Ceramics rows: his Sub Category 2 is our Type and his Sub Category 1 is our Size.
    Collection, design, colour and base cloth are blanked.
  - Home/Fashion rows: Cheri's values win; Jon only fills fields she left empty.
  - ERPNext Category never changes: it decides which Sage company a sale posts to.
- Items with negative stock on hand or a zero UOM conversion factor refuse to save, so they
  keep their old values. They go on Ardmore's clean-up list; we don't fix them.
- **Item dropdown lists (Type, Size, Collection, Design, Colour, Base Cloth, Sub Category): kept only in Customize Form on Item.** Keep the empty first line, or a blank field can't be saved as blank. The Item Attribute records no longer feed them: `server_scripts` used to overwrite six of the lists from those records every time anyone opened an Item, and that was removed on 18 Dec 2026 (commit 9daec7d). An item holding a value that is not in its list can't be saved at all, by staff or by the Sage sync.
- Sage Stock is for this report only. Never update ERPNext stock from it.
- Data starts 1 Oct 2025.
- **Ceramics Sculptor, Thrower, Painter, Height, Length, Width (agreed 18 Dec 2026):** a piece that came in by kiln sheet (`custom_from_import` = 1) goes ERPNext to Sage and Sage never overwrites it; an older piece goes Sage to ERPNext, and a blank in Sage never clears ERPNext. Done in the site's Server Scripts `get-inventory-for-erpnext`, `post-pending-items-to-sage` and `Kiln Sheet Importer - Import`. Pieces added by hand are Ardmore's to fix. Quantities and prices are never part of this.
- **GP (Russell, 17 Dec 2026):** GP = Amount Excl VAT less Cost, per line, worked out in `_stamp()`. A line with no cost in Sage is 100% profit; we don't correct Sage. Never use price-list prices or artist rates.
- **Jon's Ceramics rule (19 Dec 2026), for pieces not in his workbook:** Type = the form in the last word of the description (Hanger = Christmas Angel, Tealight = Egg Cup, Stopper = Wine Stopper, as in his sheet). Size comes from the retail price incl VAT: under R24,000 Small, under R80,000 Medium, above that Large/Masterworks (cut-offs worked out from his sheet, 99% match). Type matters more than Size. Only fill blanks and made-up types (Apron, Bowl, Vases Large, Butter Dishes on pieces that didn't come by kiln sheet); never overwrite a real value (Russell). Home/Fashion: the form is the first word and goes in Sub Category; Type only where the list has that word.
