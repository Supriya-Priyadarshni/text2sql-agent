"""Optional domain hints appended to the prompt (kept out of the core prompt)."""

CHINOOK_HINTS = [
    "Revenue / sales / spending = SUM(Invoice.Total), or SUM(InvoiceLine.UnitPrice * InvoiceLine.Quantity) when broken down by track, album, artist or genre.",
    "Track length is Track.Milliseconds. InvoiceDate is text like '2011-01-01 00:00:00'; use strftime('%Y', InvoiceDate) for the year.",
    "Sales support agents are Employee rows; Customer.SupportRepId points at Employee.EmployeeId.",
    "Artist -> Album -> Track -> InvoiceLine -> Invoice -> Customer is the main join chain.",
]
