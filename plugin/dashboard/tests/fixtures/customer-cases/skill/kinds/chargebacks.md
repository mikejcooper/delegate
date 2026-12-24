---
kind: Chargebacks
handled by: you
takes: 6-8 weeks
---
# Chargebacks

Stripe emails that a customer's bank opened a dispute.

Where: Stripe · Disputes
Ends: the bank decides
Learned from: KO-11420

## Spot it
Arrives: Stripe dispute emails
- Stripe says a dispute was opened on a payment
Not this kind: A customer asking us for money back is a Return or an Order change

## Path
Each step: who does it, how long it usually waits, and whether it asks you first (no; if new: only when the case is new to the tracker; always).
1. **Gather the evidence** · by the tracker · asks: no
   What: Proof of delivery, tracking and the customer's emails
   Where: ParcelRun · Proof of delivery
   Tracker: collects them into the dispute folder
   Done when: each piece is saved
2. **Submit before the due date** · by you · asks: always
   What: The evidence form in Stripe
   Where: Stripe · Disputes
   Tracker: drafts it and reminds you 3 days before the due date
   Done when: Stripe shows it submitted
3. **Wait for the bank** · by the bank · waits up to 60 days · asks: no
   What: The decision
   Where: Stripe · Disputes
   Tracker: checks weekly
   Done when: Stripe shows won or lost

## Example
In: Stripe: "A dispute was opened on a payment for KO-11420."
Kind: Chargebacks (Stripe says a dispute was opened). Step: Gather the evidence.
Does: collects proof of delivery, tracking and the emails into the dispute folder; notes the due date.
Asks you: submitting always asks; it reminds you 3 days before the due date.
