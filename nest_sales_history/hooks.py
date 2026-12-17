app_name        = "nest_sales_history"
app_title       = "Nest Sales History"
app_publisher   = "NestERP / Syncflo"
app_description = "Ardmore: one flat sales-history table for reporting, pulled from the three Sage entities every night so it matches Sage to the cent."
app_email       = "ops@syncflo.co.za"
app_license     = "Proprietary"
app_icon        = "octicon octicon-graph"

required_apps = ["erpnext"]

# Every row comes from Sage (no invoice hooks): at 02:00 the site pulls what was captured
# in Sage the day before, checks it, and on the 1st checks the whole of last month.
scheduler_events = {
	"cron": {
		"0 2 * * *": ["nest_sales_history.api.nightly"],
	},
}
