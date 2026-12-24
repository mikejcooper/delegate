---
kind: Delivery problems
handled by: you
takes: 1-2 weeks
---
# Delivery problems

An order arrives damaged, goes missing, or shows delivered but isn't.

Where: Outlook · Support inbox
Ends: the customer has a working item and the ParcelRun claim is paid or rejected
Learned from: KO-11731, KO-11745, KO-11760, KO-11771

## Spot it
Arrives: Outlook support inbox, then ParcelRun's claim emails
- the item arrived damaged, with a photo
- ParcelRun tracking has not moved for 3 days or more
- tracking says delivered but the customer has nothing
Not this kind: A fault after use is a Warranty fault

## Path
Each step: who does it, how long it usually waits, and whether it asks you first (no; if new: only when the case is new to the tracker; always).
1. **Check tracking** · by the tracker · asks: no
   What: Tracking and the proof-of-delivery photo in ParcelRun
   Where: ParcelRun · Business portal
   Tracker: reads where the parcel is
   Done when: the parcel's state is known
2. **Trace or replace** · by Jamie · waits same day · asks: if new
   What: A stuck parcel gets a trace; damaged or lost gets a replacement from Jamie
   Where: Slack · #warehouse
   Tracker: opens the trace, or asks Jamie to reship
   Done when: a trace is open or Jamie says sent
3. **Reply to the customer** · by the tracker · asks: if new
   What: New tracking, or when we'll update them
   Where: Outlook
   Tracker: sends your approved reply
   Done when: the reply is sent
4. **File the courier claim** · by the tracker · asks: always
   What: A claim in the ParcelRun portal with the photos and the value
   Where: ParcelRun · Claims
   Tracker: drafts the claim for your yes
   Done when: a PR- claim number is logged in Courier claims
5. **Answer ParcelRun** · by the customer · waits 3-7 days · asks: no
   What: Extra evidence ParcelRun asks for (a packaging photo)
   Where: ParcelRun · Claims
   Tracker: asks the customer, uploads it, chases ParcelRun weekly
   Done when: nothing is asked of us
6. **Close the claim** · by ParcelRun · waits 1-2 weeks · asks: no
   What: Paid: mark paid. Rejected: tell Jamie why (packaging)
   Where: Notion · Courier claims
   Tracker: marks the claim paid or rejected and tells Jamie on a rejection
   Done when: Courier claims says Paid or Rejected

## Decisions
- At **Trace or replace**: Reship only when the trace says lost

## Rules
- (Kinds): Lost and damaged parcels are one kind, Delivery problems: both end in a ParcelRun claim [spots/mine]
- At **Trace or replace** (Limits): Reship when ParcelRun's trace says lost, not before (from Lucy Marsh, 8 Dec)

## Example
In: "Tracking hasn't moved since Monday. Order KO-11840." (four days later)
Kind: Delivery problems (tracking not moved for 3 days or more). Step: Check tracking, then Trace or replace.
Does: reads ParcelRun tracking, opens a trace, drafts the reply saying a trace is open.
Asks you: if new; the courier claim later always asks.
