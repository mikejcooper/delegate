---
kind: Returns and refunds
handled by: you
takes: 1-2 weeks
---
# Returns and refunds

A customer wants to send something back.

Where: Outlook · Support inbox
Ends: refunded, or store credit given, and the Returns log row closed
Learned from: KO-11655, KO-11610, KO-11530

## Spot it
Arrives: Outlook support inbox
- the customer asks to return or send back an item
- Jamie posts in #warehouse that a return came in
Not this kind: Faulty items are Warranty faults

## Path
Each step: who does it, how long it usually waits, and whether it asks you first (no; if new: only when the case is new to the tracker; always).
1. **Within 30 days?** · by the tracker · asks: no
   What: The order date against the 30-day returns window
   Where: Kestrel shop admin
   Tracker: checks the date
   Done when: in or out of the window is known
2. **Send a label** · by the tracker · asks: if new
   What: A free ParcelRun return label, or store credit when past 30 days
   Where: ParcelRun · Returns
   Tracker: creates the label and drafts the email
   Done when: the label is sent, or the gift card is offered
3. **Laura's OK** · by Laura · waits same day · asks: always
   What: Refunds over £150, and how much for a worn item
   Where: Slack · DM with Laura Kent
   Tracker: asks Laura in one line with the order and amount
   Done when: Laura has answered
4. **Wait for the return** · by Jamie · waits 3-7 days · asks: no
   What: Jamie posts the return and its condition
   Where: Slack · #warehouse
   Tracker: watches #warehouse for the order number
   Done when: Jamie says it's back, and whether worn
5. **Refund it** · by the tracker · asks: always
   What: The refund in Stripe, then a reply with why when it's partial
   Where: Stripe · Refunds
   Tracker: drafts the refund for your yes
   Done when: Stripe shows the refund and the Returns log says Refunded

## Decisions
- At **Laura's OK**: Over £150, or worn: Laura says how much
- At **Within 30 days?**: Past 30 days: store credit, not a refund

## Rules
- At **Laura's OK** (Limits): Refunds over £150, and any partial refund for a worn item, go to Laura first (from Mark Ellison, 4 and 9 Dec)
- At **Send a label** (Yardstick): Past 30 days: store credit, not a refund (from Grace Lin, 11 Dec)

## Example
In: "Can I send the jacket back? It's too warm for me. Order KO-11861." (ordered 12 days ago)
Kind: Returns and refunds (asks to send it back). Step: Within 30 days?, then Send a label.
Does: checks the date (in the window), drafts the label email.
Asks you: if new; the refund itself always asks, and over £150 goes to Laura first.
