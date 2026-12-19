"""Sales History for Ardmore: one flat row per Sage sales line, for reporting.

Ardmore only: three Sage entities (Home, Ceramics, Fashion), reached through Pharoh with
each entity's Company Sage Integration. Sage is the golden source. Every row comes from
Sage and sits under the entity the document is booked in, so any period's total per entity
matches Sage to the cent: invoices less credit notes, excluding VAT. Customer adjustments
are held too, marked as not counting as sales. How sales are captured and posted to Sage
is not this app's business.

- load_sage(from_date, to_date): the one-off load (or a repair), by document date, month
  by month, each month checked against Sage.
- nightly (02:00): Sage stock, then every document captured in Sage since the last good
  night (Sage's created date) and the night's check. On the 1st also the month-end stock
  and a full check of last month, which pulls any document that differs again.
- Every night each row is filled from the ERPNext item (category, collection, makers...),
  Sage Stock (Sage category, stock on hand) and the customer list (shop, inter-company),
  so an edit to an item or customer reaches all of history.
Results land on the Sales History Check list; System Managers get an email when one is
not OK.
"""

import html
import time

import frappe
import requests
from frappe.utils import add_days, flt, get_first_day, get_last_day, getdate, now, today

PHAROH = "https://pharoh.co.za/api/"
SAGE_COMPANIES = ("Home", "Ceramics", "Fashion")
SAGE_SOURCE = "Sage"
# Pharoh's documentType -> Sales History's Type.
DOC_TYPES = {"Invoice": "Invoice", "CreditNote": "Credit Note", "Adjustment": "Adjustment"}
JOB_ID = "nest_sales_history_sage"  # one Sage job at a time

STD_FIELDS = ["name", "owner", "creation", "modified", "modified_by", "docstatus", "idx"]
ROW_FIELDS = ["company", "store", "posting_date", "invoice_no", "invoice_type", "line_type", "counts_as_sale",
	"customer", "customer_category", "sales_person", "reference", "sage_created", "doc_status", "source",
	"sage_item_id", "item_code", "item_name", "unit", "qty", "unit_price_excl", "line_discount", "line_discount_pct",
	"amount_excl", "vat_percent", "tax_type_id", "vat", "amount_incl", "cost", "comments", "message",
	"delivery_address", "analysis_category_1", "analysis_category_2", "analysis_category_3",
	"customer_text_1", "customer_text_2", "customer_text_3", "customer_date_1", "customer_date_2",
	"customer_date_3", "sage_doc_id", "sage_line_id", "sales_invoice"]
_NUMBERS = {"counts_as_sale", "qty", "unit_price_excl", "line_discount", "line_discount_pct", "amount_excl",
	"vat_percent", "vat", "amount_incl", "cost"}
_DATES = {"posting_date", "sage_created", "customer_date_1", "customer_date_2", "customer_date_3"}
BLANK_ROW = {f: 0 if f in _NUMBERS else None if f in _DATES else "" for f in ROW_FIELDS}


# ---- the one-off load and the nightly run ---------------------------------------------------


@frappe.whitelist()
def load_sage(from_date="2025-10-01", to_date=None, company=None):
	"""Every Sage document dated from_date..to_date (default today), replacing what the table
	held for those months. Runs in the background; each month's check lands on the list."""
	frappe.only_for("System Manager")
	companies = [company] if company else list(SAGE_COMPANIES)
	if any(c not in SAGE_COMPANIES for c in companies):
		frappe.throw(f"Company must be one of {', '.join(SAGE_COMPANIES)}.")
	start, end = getdate(from_date), getdate(to_date or today())
	if end < start:
		frappe.throw("The end date is before the start date.")
	job = _enqueue("_load_job", start=str(start), end=str(end), companies=companies)
	return {"queued": bool(job), "note": "" if job else "A Sage pull is already running; try again when it ends."}


def nightly():
	"""Scheduler, 02:00."""
	_enqueue("_nightly_job")


def _enqueue(method, **kwargs):
	return frappe.enqueue(f"nest_sales_history.api.{method}", queue="long", timeout=4 * 3600,
		job_id=JOB_ID, deduplicate=True, **kwargs)


def _load_job(start, end, companies):
	tills, checks = _till_links(), []
	for company in companies:
		try:
			apikey, creds = _creds(company)
		except Exception as e:
			checks.append(_record("Load", company, start, end, error=e))
			continue
		_refresh_stock(company, apikey, creds, since="2000-01-01")
		sel_map = _sel_map(company)
		month = getdate(start)
		while month <= getdate(end):
			month_end = min(get_last_day(month), getdate(end))
			try:
				_, result = _pull_dated(company, "Load", month, month_end, apikey, creds, sel_map, tills)
				checks.append(_record("Load", company, month, month_end, result))
			except Exception as e:
				frappe.db.rollback()
				checks.append(_record("Load", company, month, month_end, error=e))
			month = getdate(add_days(month_end, 1))
	_stamp()
	_email(checks)


def _nightly_job():
	yesterday = getdate(add_days(today(), -1))
	tills, checks = _till_links(), []
	for company in SAGE_COMPANIES:
		# From the day after the last night that pulled, so a failed night is caught up.
		last = frappe.db.get_value("Sales History Check",
			{"kind": "Nightly", "company": company, "status": ["in", ["OK", "Out"]]},
			"period_to", order_by="period_to desc")
		start = max(getdate(add_days(last, 1)), getdate(add_days(yesterday, -31))) if last else yesterday
		if start > yesterday:
			continue
		try:
			apikey, creds = _creds(company)
			_refresh_stock(company, apikey, creds, since=add_days(start, -1))
			result = _pull_created(company, start, yesterday, apikey, creds, _sel_map(company), tills)
			checks.append(_record("Nightly", company, start, yesterday, result))
		except Exception as e:
			frappe.db.rollback()
			checks.append(_record("Nightly", company, start, yesterday, error=e))

	if getdate(today()).day == 1:
		month_end = yesterday
		month = get_first_day(month_end)
		_month_end_stock(month_end)
		for company in SAGE_COMPANIES:
			try:
				apikey, creds = _creds(company)
				before, after = _pull_dated(company, "Monthly", month, month_end, apikey, creds, _sel_map(company), tills)
				checks.append(_record("Monthly", company, month, month_end, after, before))
			except Exception as e:
				frappe.db.rollback()
				checks.append(_record("Monthly", company, month, month_end, error=e))
	_stamp()
	_email(checks)


# ---- pulling from Sage through Pharoh --------------------------------------------------------
#
# POST {PHAROH}TaxInvoice/get-sales-history-for-erpnext
#      ?apikey=..&documentType=Invoice|CreditNote|Adjustment&skipQty=0
#      &fromDate=..&toDate=..   (document date)   or   &createdFrom=..&createdTo=..   (captured date)
# body: the Sage login; reply: {totalResults, returnedResults, items: [document with lines]}.
# Amounts come as Sage holds them: positive on invoices and credit notes, so credit notes
# are signed negative here; an adjustment keeps Sage's sign.


def _pull_dated(company, kind, start, end, apikey, creds, sel_map, tills):
	"""Every document dated start..end, all three types. A Load replaces the period; a Monthly
	check replaces it only when it differs from Sage. Returns (before, after) checks."""
	window = [str(start), str(end)]
	docs = {t: _fetch(apikey, creds, t, fromDate=window[0], toDate=window[1]) for t in DOC_TYPES}
	before = _compare(company, docs, window) if kind == "Monthly" else None
	if not before or before.differ:
		for t, ds in docs.items():
			_replace(company, t, ds, sel_map, tills, window)
		frappe.db.commit()
	return before, _compare(company, docs, window)


def _pull_created(company, start, end, apikey, creds, sel_map, tills):
	"""Invoices and credit notes captured in Sage start..end. Adjustments have no captured
	date in Sage, so they come by their own date; the monthly check catches late ones."""
	s, e = str(start), str(end)
	docs = {t: _fetch(apikey, creds, t, createdFrom=s, createdTo=e) for t in ("Invoice", "CreditNote")}
	docs["Adjustment"] = _fetch(apikey, creds, "Adjustment", fromDate=s, toDate=e)
	for t, ds in docs.items():
		_replace(company, t, ds, sel_map, tills)
	frappe.db.commit()
	return _compare(company, docs)


def _fetch(apikey, creds, doc_type, **window):
	docs = _pages("TaxInvoice/get-sales-history-for-erpnext", dict(apikey=apikey, documentType=doc_type, **window), creds)
	return [d for d in docs if _s(d.get("status")).lower() != "draft"]


def _pages(path, params, creds):
	"""Every item of a paged Pharoh reply."""
	skip = 0
	while True:
		resp = _post(path, dict(params, skipQty=skip), creds)
		page = resp.get("items") or []
		total = int(resp.get("totalResults") or 0)
		if not page and skip < total:
			raise Exception(f"Pharoh {path} sent an empty page at {skip} of {total}.")
		yield from page
		skip += int(resp.get("returnedResults") or len(page))
		if not page or skip >= total:
			return


def _post(path, params, creds):
	"""One Pharoh call. Pharoh answers 503 + Retry-After (seconds) while Sage's 100-a-minute
	limit is used up; a long Retry-After means Sage has blocked the IP, so stop."""
	for attempt in range(4):
		try:
			r = requests.post(PHAROH + path, params=params, json=creds, timeout=600)
		except requests.RequestException as e:
			# The URL carries the API key, so the error names only the call.
			raise Exception(f"Pharoh {path} could not be reached ({type(e).__name__}).") from None
		retry_after = r.headers.get("Retry-After", "")
		wait = int(retry_after) if retry_after.isdigit() else 60
		if r.status_code in (429, 503) and attempt < 3 and wait <= 300:
			time.sleep(wait)
			continue
		if not r.ok:
			raise Exception(f"Pharoh {path} replied {r.status_code}: {r.text[:300]}")
		return r.json()


def _creds(company):
	sage = frappe.get_doc("Company Sage Integration", company)
	return sage.get_password("api_key"), {"loginName": sage.username, "loginPwd": sage.get_password("password"),
		"useOAuth": False, "sessionToken": None, "provider": None}


def _sel_map(company):
	"""Sage item id -> ERPNext item, as ERPNext linked them for this entity."""
	return {_id(d.selection_id): d.item_code for d in frappe.get_all("Sage Item Selection",
		filters={"company": company}, fields=["selection_id", "item_code"]) if _id(d.selection_id)}


def _till_links():
	"""Sage document -> the ERPNext sale it was posted from. Posting puts the ERPNext invoice
	name in the Sage Reference and keeps the Sage number on the invoice (one per entity on a
	split sale, in the same order as its companies). Keys: invoice name, (company, number),
	and (None, number) where the entity isn't recorded."""
	links = {}
	for si in frappe.get_all("Sales Invoice", filters={"docstatus": 1},
			fields=["name", "pos_profile", "custom_sage_document_number", "custom_sage_companies"]):
		links[si.name] = si
		nums = [p.strip() for p in (si.custom_sage_document_number or "").split(",") if p.strip()]
		cos = [p.strip() for p in (si.custom_sage_companies or "").split(",") if p.strip()]
		for i, n in enumerate(nums):
			links[(cos[i] if len(cos) == len(nums) else None, n)] = si
	return links


# ---- rows --------------------------------------------------------------------------------------


def _doc_rows(company, doc_type, doc, sel_map, tills):
	"""One row per Sage line, plus a line for any gap between the lines and the document's
	totals (invoice-wide discount, rounding), so the rows add up to the document exactly."""
	kind = DOC_TYPES[doc_type]
	sign = -1 if kind == "Credit Note" else 1
	number, ref = _s(doc.get("documentNumber")), _s(doc.get("reference"))
	till = tills.get(ref) or tills.get((company, number)) or tills.get((None, number))
	head = dict(BLANK_ROW,
		company=company, store=(till.pos_profile or "") if till else "", posting_date=_date(doc.get("date")),
		invoice_no=number, invoice_type=kind, counts_as_sale=0 if kind == "Adjustment" else 1,
		customer=_s(doc.get("customerName")), customer_category=_s(doc.get("customerCategory")),
		sales_person=_s(doc.get("salesRep")), reference=ref, sage_created=_date(doc.get("created")),
		doc_status=_s(doc.get("status")), source=SAGE_SOURCE, message=_s(doc.get("message")),
		delivery_address=_s(doc.get("deliveryAddress")),
		customer_text_1=_s(doc.get("customerTextField1")), customer_text_2=_s(doc.get("customerTextField2")),
		customer_text_3=_s(doc.get("customerTextField3")), customer_date_1=_date(doc.get("customerDateField1")),
		customer_date_2=_date(doc.get("customerDateField2")), customer_date_3=_date(doc.get("customerDateField3")),
		sage_doc_id=_id(doc.get("sageId")), sales_invoice=till.name if till else "")

	lines = doc.get("lines") or []
	rows = []
	for ln in lines:
		item_line = int(ln.get("lineType") or 0) == 0
		sid = _id(ln.get("selectionId")) if item_line else ""
		qty = flt(ln.get("quantity"))
		rows.append(dict(head,
			line_type="Item" if item_line else "Account", sage_item_id=sid,
			item_code=sel_map.get(sid) or _s(ln.get("itemCode")),
			item_name=html.unescape(_s(ln.get("description")))[:140], unit=_s(ln.get("unit")),
			qty=sign * qty, unit_price_excl=flt(ln.get("unitPriceExclusive")),
			line_discount=sign * flt(ln.get("discount")), line_discount_pct=flt(ln.get("discountPercentage")),
			amount_excl=sign * flt(ln.get("exclusive")), vat_percent=flt(ln.get("taxPercentage")),
			tax_type_id=_id(ln.get("taxTypeId")), vat=sign * flt(ln.get("tax")),
			amount_incl=sign * flt(ln.get("total")), cost=round(sign * qty * flt(ln.get("unitCost")), 2),
			comments=_s(ln.get("comments")), analysis_category_1=_s(ln.get("analysisCategory1")),
			analysis_category_2=_s(ln.get("analysisCategory2")), analysis_category_3=_s(ln.get("analysisCategory3")),
			sage_line_id=_id(ln.get("id"))))

	gap_excl = round(flt(doc.get("exclusive")) - sum(flt(ln.get("exclusive")) for ln in lines), 2)
	gap_vat = round(flt(doc.get("tax")) - sum(flt(ln.get("tax")) for ln in lines), 2)
	gap_incl = round(flt(doc.get("total")) - sum(flt(ln.get("total")) for ln in lines) - gap_excl - gap_vat, 2)
	if gap_excl or gap_vat:
		discount = bool(flt(doc.get("discount")))
		rows.append(dict(head, line_type="Invoice Discount" if discount else "Rounding",
			item_name="Invoice discount" if discount else "Rounding", line_discount_pct=flt(doc.get("discountPercentage")),
			amount_excl=sign * gap_excl, vat=sign * gap_vat, amount_incl=sign * round(gap_excl + gap_vat, 2),
			sage_line_id="discount"))
	if gap_incl:
		rows.append(dict(head, line_type="Rounding", item_name="Rounding", amount_incl=sign * gap_incl,
			sage_line_id="rounding"))
	return rows


def _replace(company, doc_type, docs, sel_map, tills, window=None):
	"""Swap the rows of these documents (and, given a date window, of every document dated in
	it) for fresh ones. The caller commits once every type is in, so a failure leaves the
	period as it was."""
	filters = {"source": SAGE_SOURCE, "company": company, "invoice_type": DOC_TYPES[doc_type]}
	if window:
		frappe.db.delete("Sales History", dict(filters, posting_date=["between", window]))
	ids = [_id(d.get("sageId")) for d in docs]
	for i in range(0, len(ids), 500):
		frappe.db.delete("Sales History", dict(filters, sage_doc_id=["in", ids[i:i + 500]]))
	stamp, user = now(), frappe.session.user
	values = [[frappe.generate_hash(length=12), user, stamp, stamp, user, 0, 0] + [r[f] for f in ROW_FIELDS]
		for d in docs for r in _doc_rows(company, doc_type, d, sel_map, tills)]
	if values:
		frappe.db.bulk_insert("Sales History", fields=STD_FIELDS + ROW_FIELDS, values=values, chunk_size=2000)


# ---- checks ------------------------------------------------------------------------------------


def _compare(company, docs_by_type, window=None):
	"""Each Sage document's excl-VAT total against the rows held for it. With a date window,
	every row dated in it counts, so a row Sage no longer has shows as a difference."""
	sage, numbers = {}, {}
	for doc_type, docs in docs_by_type.items():
		kind = DOC_TYPES[doc_type]
		sign = -1 if kind == "Credit Note" else 1
		for d in docs:
			key = (kind, _id(d.get("sageId")))
			sage[key] = round(sign * flt(d.get("exclusive")), 2)
			numbers[key] = _s(d.get("documentNumber"))

	sql = """SELECT invoice_type, sage_doc_id, MAX(invoice_no) AS invoice_no, SUM(amount_excl) AS total
		FROM `tabSales History` WHERE source = %(src)s AND company = %(company)s AND {} GROUP BY invoice_type, sage_doc_id"""
	params = {"src": SAGE_SOURCE, "company": company}
	if window:
		rows = frappe.db.sql(sql.format("posting_date BETWEEN %(start)s AND %(end)s"),
			dict(params, start=window[0], end=window[1]), as_dict=True)
	elif sage:
		rows = frappe.db.sql(sql.format("sage_doc_id IN %(ids)s"), dict(params, ids=tuple({k[1] for k in sage})), as_dict=True)
	else:
		rows = []
	held = {(r.invoice_type, r.sage_doc_id): r for r in rows if window or (r.invoice_type, r.sage_doc_id) in sage}

	differ = sorted({numbers.get(k) or held[k].invoice_no for k in set(sage) | set(held)
		if abs(sage.get(k, 0) - flt(held[k].total if k in held else 0)) >= 0.005})
	return frappe._dict(
		documents=len(sage),
		sage_total=round(sum(v for k, v in sage.items() if k[0] != "Adjustment"), 2),
		table_total=round(sum(flt(r.total) for k, r in held.items() if k[0] != "Adjustment"), 2),
		differ=differ)


def _record(kind, company, start, end, result=None, before=None, error=None):
	if error:
		frappe.log_error(title=f"Sales History: {kind} {company} {start}..{end}")
		status, details = "Failed", str(error)[:1000]
	elif result.differ:
		status, details = "Out", ", ".join(result.differ)
	elif before and before.differ:
		status = "Repaired"
		details = (f"Before the re-pull Sales History was out by {before.table_total - before.sage_total:,.2f} "
			f"on: {', '.join(before.differ)}")
	else:
		status, details = "OK", ""
	check = frappe.get_doc({"doctype": "Sales History Check", "kind": kind, "company": company,
		"period_from": start, "period_to": end, "status": status, "details": details,
		"documents": result.documents if result else 0, "sage_total": result.sage_total if result else 0,
		"table_total": result.table_total if result else 0,
		"difference": round(result.table_total - result.sage_total, 2) if result else 0,
	}).insert(ignore_permissions=True)
	frappe.db.commit()
	return check


def _email(checks):
	bad = [c for c in checks if c.status != "OK"]
	if not bad:
		return
	from frappe.utils.user import get_users_with_role

	to = [u for u in get_users_with_role("System Manager") if u != "Administrator"]
	items = "".join(f"<li>{c.kind} check, {c.company}, {c.period_from} to {c.period_to}: <b>{c.status}</b>"
		f"{f', difference {c.difference:,.2f}' if c.status == 'Out' else ''}</li>" for c in bad)
	frappe.sendmail(recipients=to, subject="Sales History: a check against Sage is not OK",
		message=f"<p>Sales History was checked against Sage.</p><ul>{items}</ul>"
		"<p>The documents involved are on the Sales History Check list.</p>")


# ---- Sage stock and filling the rows ---------------------------------------------------------


def _refresh_stock(company, apikey, creds, since):
	"""Sage Stock for one entity: every item changed in Sage since `since` (a sale changes an
	item). For this report only; ERPNext stock is not touched. A failure is logged and the
	sales pull goes on: the rows keep last night's stock."""
	params = {"apikey": apikey, "lastDate": str(since), "InclZeroOnHand": "true"}
	stamp, user = now(), frappe.session.user
	try:
		for it in _pages("InventorySync/get-inventory-for-erpnext", params, creds):
			sid = _id(it.get("custom_sage_selection_id"))
			if sid:
				frappe.db.sql("""INSERT INTO `tabSage Stock` (name, creation, modified, modified_by, owner, docstatus, idx,
						company, sage_item_id, item_code, sage_category, average_cost)
					VALUES (%s, %s, %s, %s, %s, 0, 0, %s, %s, %s, %s, %s)
					ON DUPLICATE KEY UPDATE item_code = VALUES(item_code), sage_category = VALUES(sage_category),
						average_cost = VALUES(average_cost), modified = VALUES(modified)""",
					(f"{company}-{sid}", stamp, stamp, user, user, company, sid, _s(it.get("item_code")),
						_s(it.get("item_group")), flt(it.get("valuation_rate"))))
		for it in _pages("InventorySync/get-inventory-qtyonhand-for-erpnext", params, creds):
			frappe.db.sql("""UPDATE `tabSage Stock` SET qty_on_hand = %s, average_cost = %s, modified = %s
				WHERE company = %s AND item_code = %s""",
				(flt(it.get("quantityOnHand")), flt(it.get("averageCost")), stamp, company, _s(it.get("code"))))
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		frappe.log_error(title=f"Sales History: Sage stock for {company}")


def _month_end_stock(month_end):
	"""Copy Sage Stock as it stands into Month End Stock (items with stock only). Safe to rerun."""
	frappe.db.sql("""INSERT IGNORE INTO `tabMonth End Stock` (name, creation, modified, modified_by, owner, docstatus, idx,
			month_end, company, item_code, sage_item_id, sage_category, qty_on_hand, average_cost)
		SELECT CONCAT(%(d)s, '-', name), %(now)s, %(now)s, %(user)s, %(user)s, 0, 0,
			%(d)s, company, item_code, sage_item_id, sage_category, qty_on_hand, average_cost
		FROM `tabSage Stock` WHERE qty_on_hand != 0""", {"d": str(month_end), "now": now(), "user": frappe.session.user})
	frappe.db.commit()


def _stamp():
	"""Fill every Sage row from the ERPNext item, Sage Stock and the customer list, and work
	out its GP. Customers not yet on the list are added to it, ready to be given a shop. Base
	cloth is for fabric: a ceramic piece has none (Russell, 10 Dec 2026)."""
	frappe.db.sql("""UPDATE `tabSales History` sh JOIN `tabItem` i ON i.name = sh.item_code
		SET sh.item_entity = IFNULL(i.custom_category, ''), sh.item_group = IFNULL(i.item_group, ''),
			sh.sub_category = IFNULL(i.custom_sub_category, ''), sh.item_type = IFNULL(i.custom_type, ''),
			sh.collection = IFNULL(i.custom_collection, ''), sh.design = IFNULL(i.custom_design, ''),
			sh.colour = IFNULL(i.custom_colour, ''), sh.size = IFNULL(i.custom_size, ''),
			sh.base_cloth = IF(i.custom_category = 'Ceramics', '', IFNULL(i.custom_base_cloth, '')), sh.item_condition = IFNULL(i.custom_condition, ''),
			sh.item_height = IFNULL(i.custom_item_height, 0), sh.item_length = IFNULL(i.custom_item_length, 0),
			sh.item_width = IFNULL(i.custom_item_width, 0), sh.item_created_date = i.custom_created_date,
			sh.sculptor = IFNULL(i.custom_sculptor_c, ''), sh.thrower = IFNULL(i.custom_thrower_c, ''),
			sh.painter = IFNULL(i.custom_painter_c, ''), sh.item_cost = IFNULL(i.custom_item_cost, 0)
		WHERE sh.source = %s""", SAGE_SOURCE)
	frappe.db.sql("""UPDATE `tabSales History` sh JOIN `tabSage Stock` ss ON ss.name = CONCAT(sh.company, '-', sh.sage_item_id)
		SET sh.item_category = IFNULL(ss.sage_category, ''), sh.stock_on_hand = ss.qty_on_hand
		WHERE sh.source = %s AND sh.sage_item_id != ''""", SAGE_SOURCE)
	frappe.db.sql("""INSERT IGNORE INTO `tabReport Customer` (name, creation, modified, modified_by, owner, docstatus, idx,
			customer_name, customer_category, company, active, inter_company)
		SELECT customer, %(now)s, %(now)s, %(user)s, %(user)s, 0, 0, customer, MAX(customer_category), MIN(company), 1, 0
		FROM `tabSales History` WHERE source = %(src)s AND customer != '' GROUP BY customer""",
		{"now": now(), "user": frappe.session.user, "src": SAGE_SOURCE})
	frappe.db.sql("""UPDATE `tabSales History` sh
		LEFT JOIN `tabSales Invoice` si ON si.name = sh.sales_invoice
		LEFT JOIN `tabReport Customer` rc ON rc.name = sh.customer
		SET sh.store = COALESCE(NULLIF(si.pos_profile, ''), NULLIF(rc.shop, ''), ''),
			sh.is_intercompany = IFNULL(rc.inter_company, 0),
			sh.customer_category = IF(IFNULL(sh.customer_category, '') = '', IFNULL(rc.customer_category, ''), sh.customer_category)
		WHERE sh.source = %s""", SAGE_SOURCE)
	# A line Sage holds no cost for is all profit (Russell, 17 Dec 2026).
	frappe.db.sql("""UPDATE `tabSales History` SET gp = ROUND(amount_excl - cost, 2),
			gp_percent = IF(amount_excl = 0, 0, ROUND((amount_excl - cost) / amount_excl * 100, 2))
		WHERE source = %s""", SAGE_SOURCE)
	frappe.db.commit()


def _id(v):
	"""A Sage id as text; 0 or blank is no id."""
	n = int(flt(v))
	return str(n) if n else ""


def _date(v):
	return getdate(str(v)[:10]) if v else None


# ---- loading the previous system's exports --------------------------------------------
#
# Three spreadsheets, uploaded as Files on the site, then one call each:
#   load_customers(file_url)                  Customer Category.xlsx  -> Report Customer
#   load_items(file_url)                      Product Category.xlsx   -> Report Item
#   load_sales(file_url, company, source)     Sales by Customer.xlsx  -> Sales History
# load_sales runs in the background (135k lines) and stamps every row from the two
# lists, so load the lists first. Rows carry `source`, so one delete removes a load:
#   delete_source("Spreadsheet")


def _sheet_rows(file_url, sheet=None):
	"""Rows of one sheet of an uploaded .xlsx (the active sheet when none is named)."""
	from openpyxl import load_workbook

	path = frappe.get_doc("File", {"file_url": file_url}).get_full_path()
	wb = load_workbook(filename=path, read_only=True, data_only=True)
	ws = wb[sheet] if sheet else wb.active
	rows = [list(r) for r in ws.iter_rows(values_only=True) if any(v not in (None, "") for v in r)]
	wb.close()
	if not rows:
		frappe.throw("The sheet is empty.")
	return rows


def _s(v):
	return str(v).strip() if v is not None else ""


@frappe.whitelist()
def load_customers(file_url):
	"""Customer Category.xlsx: Name, Category, Balance, Contact Name, Tel, Mobile, Active."""
	frappe.only_for("System Manager")
	rows = _sheet_rows(file_url)
	created = updated = 0
	for r in rows[1:]:
		name = _s(r[0])
		if not name:
			continue
		cat = _s(r[1]) if len(r) > 1 else ""
		active = 0 if (len(r) > 6 and _s(r[6]).lower() == "no") else 1
		if frappe.db.exists("Report Customer", name):
			frappe.db.set_value("Report Customer", name, {"customer_category": cat, "active": active}, update_modified=False)
			updated += 1
		else:
			frappe.get_doc({"doctype": "Report Customer", "customer_name": name, "customer_category": cat, "active": active}).insert(ignore_permissions=True)
			created += 1
	frappe.db.commit()
	return {"created": created, "updated": updated}


@frappe.whitelist()
def load_items(file_url):
	"""Product Category.xlsx (Sheet1): Code, Description, Collection, Design, Colour, Size,
	Base Cloth, Category, Price Excl, Price Incl, Avg Cost, Last Cost, Qty On Hand, Active."""
	frappe.only_for("System Manager")
	rows = _sheet_rows(file_url, "Sheet1")
	created = updated = 0
	for r in rows[1:]:
		code = _s(r[0])
		if not code:
			continue
		g = lambda i: _s(r[i]) if len(r) > i else ""  # noqa: E731
		vals = {
			"item_name": g(1), "collection": g(2), "design": g(3), "colour": g(4), "size": g(5),
			"base_cloth": g(6), "item_category": g(7),
			"item_entity": "Ceramics" if g(7) == "Ceramics" else "Home",
			"active": 0 if g(13).lower() == "no" else 1,
		}
		if frappe.db.exists("Report Item", code):
			frappe.db.set_value("Report Item", code, vals, update_modified=False)
			updated += 1
		else:
			vals.update({"doctype": "Report Item", "item_code": code})
			frappe.get_doc(vals).insert(ignore_permissions=True)
			created += 1
	frappe.db.commit()
	return {"created": created, "updated": updated}


@frappe.whitelist()
def load_sales(file_url, company, source="Spreadsheet", sheet="Sheet1", vat_rate=15):
	"""Sales by Customer.xlsx: Customer, Date, Invoice, Code, Quantity, Total Selling Price.
	Runs in the background; check Sales History for rows with this source."""
	frappe.only_for("System Manager")
	frappe.enqueue(
		"nest_sales_history.api._load_sales_job",
		queue="long", timeout=7200,
		file_url=file_url, company=company, source=source, sheet=sheet, vat_rate=float(vat_rate),
	)
	return {"queued": True}


def _load_sales_job(file_url, company, source, sheet, vat_rate):
	from frappe.utils import getdate, now

	rows = _sheet_rows(file_url, sheet)
	items = {d.name: d for d in frappe.get_all("Report Item", fields=["name", "item_name", "item_entity", "item_category", "collection", "design", "colour", "size", "base_cloth"])}
	custs = {d.name: d.customer_category for d in frappe.get_all("Report Customer", fields=["name", "customer_category"])}
	stamp = now()
	user = frappe.session.user
	fields = ["name", "owner", "creation", "modified", "modified_by", "docstatus", "idx",
		"company", "store", "posting_date", "invoice_no", "invoice_type", "customer", "customer_category",
		"source", "item_code", "item_name", "item_entity", "item_category", "collection", "design", "colour",
		"size", "base_cloth", "qty", "amount_excl", "vat", "amount_incl"]
	batch, done, skipped = [], 0, 0
	for r in rows[1:]:
		inv = _s(r[2]) if len(r) > 2 else ""
		if not inv or r[1] in (None, ""):
			skipped += 1
			continue
		try:
			d = getdate(r[1])
		except Exception:
			skipped += 1
			continue
		code = _s(r[3]) if len(r) > 3 else ""
		qty = flt(r[4]) if len(r) > 4 else 0
		excl = flt(r[5]) if len(r) > 5 else 0
		incl = round(excl * (1 + vat_rate / 100.0), 2)
		it = items.get(code)
		cust = _s(r[0])
		# Russell, 2026-10-20: a line whose product category is Ceramics belongs to the
		# Ceramics entity; everything else in this export is Home (the company passed in).
		row_company = "Ceramics" if (it and it.item_category == "Ceramics") else company
		batch.append([
			frappe.generate_hash(length=10), user, stamp, stamp, user, 0, 0,
			row_company, "", d, inv, "Credit Note" if inv.upper().startswith("CRN") or excl < 0 else "Invoice", cust, custs.get(cust, ""),
			source, code, (it.item_name if it else ""), (it.item_entity if it else row_company), (it.item_category if it else ("Non-stock line" if not it and code else "")),
			(it.collection if it else ""), (it.design if it else ""), (it.colour if it else ""), (it.size if it else ""), (it.base_cloth if it else ""),
			qty, excl, round(incl - excl, 2), incl,
		])
		if len(batch) >= 2000:
			frappe.db.bulk_insert("Sales History", fields=fields, values=batch)
			frappe.db.commit()
			done += len(batch)
			batch = []
	if batch:
		frappe.db.bulk_insert("Sales History", fields=fields, values=batch)
		frappe.db.commit()
		done += len(batch)
	frappe.log_error(message=f"Loaded {done} rows into Sales History from {file_url} (company {company}, source {source}); skipped {skipped}.", title="Sales History load finished")
	return {"loaded": done, "skipped": skipped}


@frappe.whitelist()
def delete_source(source):
	"""Remove every Sales History row loaded with this source (e.g. Spreadsheet)."""
	frappe.only_for("System Manager")
	n = frappe.db.count("Sales History", {"source": source})
	frappe.db.delete("Sales History", {"source": source})
	frappe.db.commit()
	return {"deleted": n}

