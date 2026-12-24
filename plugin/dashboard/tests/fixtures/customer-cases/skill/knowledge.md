# Knowledge
What this workflow has learned from its cases: each entry is a conclusion, where it applies (a kind, or a kind's
step; several split by `;`), and the cases it came from (split by `;`). A run reads this file and never edits it: when a case teaches something new, the
run's report suggests an entry, and it lands here only through a draft you publish. The evidence itself (the emails,
your step-ins) stays in the data folder.

## A stockist purchase is a Warranty fault
Applies to: Warranty faults · Check the order
Evidence: Tom Avery's Go Outdoors receipt; your step-in
Since: v2
The customer bought it from a Kestrel stockist (such as Go Outdoors) and shows a receipt, so there is no KO order.
Key its case by the stockist, the receipt date and the customer's name ("Go Outdoors receipt 2026-09-02, Tom
Avery"), and count the receipt date as the order date for the 2-year warranty.

## A known batch fault skips the photo
Applies to: Warranty faults · Photo in hand?
Evidence: Ridgeline burners from batch R-0322; your step-in
Since: v2
A Ridgeline stove burner from batch R-0322 (sold February to April; the batch shows on the order in the shop admin)
is replaced straight away: draft the ask for Jamie to send a new burner, the reply to the customer that it is on its
way, and an email to Emberline (the stove maker) adding the order to the R-0322 batch claim, all for your yes.

## A shipped parcel can still be redirected
Applies to: Order changes · Make the change
Evidence: Ben Carter's redirect; your step-in
Since: v3
An address change after the parcel has shipped is not too late: read ParcelRun tracking, and while it shows no
out-for-delivery scan, draft the redirect through ParcelRun's Redirect form with the new address and the reply
telling the customer the new delivery day, both for your yes; log the RD- reference on the case. Only once it is
out for delivery, say it can't be changed.

## Another size or model is an exchange, not a refund
Applies to: Returns and refunds · Send a label; Returns and refunds · Refund it
Evidence: Priya Nair's exchange; your step-in
Since: v4
Draft the hold on the new item for the order in the shop admin, the return label marked Exchange, and the email
telling the customer the new item ships as soon as ParcelRun scans their return, with any price difference charged
or refunded then, all for your yes; set the Returns log row to Exchange.
