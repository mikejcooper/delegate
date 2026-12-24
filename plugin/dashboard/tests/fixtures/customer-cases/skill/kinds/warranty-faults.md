---
kind: Warranty faults
handled by: you
takes: same day to 2 weeks
---
# Warranty faults

A customer emails that something they bought broke or stopped working.

Where: Outlook · Support inbox
Ends: replaced, repaired or declined, and the Warranty claims row closed
Learned from: KO-11702, KO-11688, KO-09412, KO-11590

## Spot it
Arrives: Outlook support inbox
- the email says a product broke, split, leaks or stopped working, with an order number
- a reply in the thread of an open Warranty claims row
Not this kind: Damage on arrival is a Delivery problem; a change of mind is a Return

## Path
Each step: who does it, how long it usually waits, and whether it asks you first (no; if new: only when the case is new to the tracker; always).
1. **Check the order** · by the tracker · asks: no
   What: Order date and price from the shop admin; earlier claims from the same customer in Warranty claims
   Where: Kestrel shop admin
   Tracker: reads the order and any earlier claim
   Done when: the order date is known
2. **Photo in hand?** · by the customer · waits 1-5 days · asks: if new
   What: A photo of the fault is needed, unless the item is under £50
   Where: Outlook
   Tracker: asks for the photo and chases once after 2 working days
   Done when: a photo is in the thread
   Template: «Sorry to hear the <product> <fault>. Could you send a photo of <what shows it>? Then we'll sort out a repair or replacement.» (from Owen Pryce, KO-11688, 3 Dec)
3. **Decide the answer** · by you · asks: always
   What: Within 2 years: replace, or repair when the part can be fixed; past 2 years: decline with KESTREL15
   Where: Notion · Warranty claims
   Tracker: drafts the answer for your yes
   Done when: the row says Replace, Repair or Declined
4. **Ship the replacement** · by Jamie · waits same day · asks: no
   What: Jamie posts the replacement
   Where: Slack · #warehouse
   Tracker: asks Jamie in #warehouse and waits for his 'sent'
   Done when: Jamie says it is sent
5. **Reply to the customer** · by the tracker · asks: always
   What: The answer, with the repair address or the delivery time
   Where: Outlook
   Tracker: sends your approved reply
   Done when: the reply is sent
   Template: «Your <product> (order <order>) is within our 2-year warranty, so we'll send a replacement <part>. It should reach you in 3-5 working days.» (from Isla Grant, KO-11702, 2 Dec)
6. **Tell the supplier** · by Fellpole · waits 2-3 days · asks: no
   What: Pole and tent faults go to Fellpole for an RMA and a credit
   Where: Outlook
   Tracker: forwards the photo and order, then logs the RMA and credit when Fellpole replies
   Done when: the RMA and credit are on the row

## Decisions
- At **Decide the answer**: In warranty (2 years)? Replace or repair; past it decline with KESTREL15; more goodwill only with Laura

## Rules
- At **Decide the answer** (Yardstick): 2 years from the order date is in warranty; past it, decline with KESTREL15 (from Freya Hall, 4 Dec)
- At **Photo in hand?** (Limits): Under £50, no photo needed: replace straight away (from Dev Patel, 8 Dec)
- At **Decide the answer** (Limits): Goodwill above KESTREL15's 15% only with Laura's OK (from Freya Hall's call, 4 Dec)
- At **Decide the answer** (Alert rule): A second fault on the same order: send the full set and flag it to Fellpole as a repeat (from Isla Grant, 15 Dec (Laura's call))

## Example
In: "My Ridgeline stove's burner cracked after three trips. Order KO-11812." (Hannah Reid)
Kind: Warranty faults (a product broke, with an order number). Step: Check the order, then Photo in hand?
Does: reads the order (March, £89, so in warranty), drafts the photo request from the template in her thread.
Asks you: no, unless the case is new to it.
