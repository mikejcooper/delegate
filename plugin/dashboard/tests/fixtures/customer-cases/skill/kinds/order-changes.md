---
kind: Order changes
handled by: you
takes: same day
---
# Order changes

A customer asks to change the address, cancel, or says they were charged wrongly.

Where: Outlook · Support inbox
Ends: the order is changed or cancelled, or the charge put right
Learned from: KO-11790, KO-11794, KO-11802

## Spot it
Arrives: Outlook support inbox
- a new address or a cancel request before the parcel ships
- two charges for one order in Stripe
Not this kind: A card dispute opened by the bank is a Chargeback

## Path
Each step: who does it, how long it usually waits, and whether it asks you first (no; if new: only when the case is new to the tracker; always).
1. **Check the order state** · by the tracker · asks: no
   What: Unfulfilled, picked or shipped, in the shop admin; the charges in Stripe
   Where: Kestrel shop admin
   Tracker: reads the state
   Done when: the state is known
2. **Pull it if picked** · by Jamie · waits same day · asks: if new
   What: A picked order needs Jamie to pull it from the collection
   Where: Slack · #warehouse
   Tracker: asks Jamie
   Done when: Jamie says pulled
3. **Make the change** · by the tracker · asks: always
   What: Change the address, cancel (which refunds), or refund the duplicate charge
   Where: Kestrel shop admin
   Tracker: drafts the change for your yes
   Done when: the shop admin or Stripe shows it
4. **Reply to the customer** · by the tracker · asks: if new
   What: What was done
   Where: Outlook
   Tracker: sends your approved reply
   Done when: the reply is sent

## Rules
- (Kinds): Added a kind the finder missed, Order changes: address changes, cancellations and a double charge, all same day (from my read of 2, 3 Dec) [spots/mine]

## Example
In: "I've moved, please send it to my new address. Order KO-11877." (not shipped yet)
Kind: Order changes (a new address before it ships). Step: Check the order state, then Make the change.
Does: reads the order state (unfulfilled), drafts the address change and the reply.
Asks you: the change always asks.
