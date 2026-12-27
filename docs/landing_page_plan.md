# AutoSys landing page: plan

> **Second version (December 2026).** After review the user found the first page too
> wordy and too "AI generated", and asked for a red / blue / black / white palette.
> The page was cut to: hero (*Know the fault / Have the part*, one line, one button,
> the live model card on a red plate), a black numbers band (85.0% · 31.7% · 907 since the December 2026 retrain; 84.1% · 31.7% · 898 at the time), three
> one-line steps, the tagline *Diagnose / Repair / Restock*, four short questions and
> a final button. Visible words went from 949 to 262, measured on the rendered page (a test keeps it under
> 300). The plan below is the first version, kept for the report.

Written before any code (Part A). Every number on
the page comes from the project's own results; nothing is invented. No testimonials or
prices exist yet, so the page has none rather than made-up ones.

## Intake (answers and stated assumptions)

| Question | Answer |
|---|---|
| Primary action | **Try the live demo** (sign in with a demo account) |
| Offer | A workshop system that suggests the likely fault and keeps parts stock and reorders in step |
| Conversion | Demo sign-in |
| Audience | Written for small workshop owners and technicians in Oman; the action serves examiners first (professor, viva panel) |
| Objections | "AI will guess wrong" · "it won't know our Gulf cars" · "another system to keep updated" |
| Traffic | Direct link from the project report and the viva demo (no ads) |
| Proof | Offline evaluation results, test suite (no customers yet, so no logos or testimonials) |
| Voice | Professional, plain, calm |
| Direction | Modern and precise, light and dark with a toggle, one safety orange accent |
| Mobile | Yes: checked at 390px |

Assumption: visitors know nothing about the project when they land, so the page explains
the loop (diagnose → confirm → stock → forecast) before asking for anything.

## 1. Page outline

1. Floating navigation: logo · How it works · Results · FAQ · theme toggle · **Try the live demo**
2. Hero: headline, subheadline, CTA, proof line, **live diagnosis card** (real model output)
3. Problem to solution
4. Benefits (four, bento layout)
5. Tagline reveal (large type, words light up on scroll)
6. How it works (three steps)
7. Results (proof beside each claim)
8. FAQ (nine questions)
9. Risk reversal and final CTA (identical to the hero CTA)
10. Footer: privacy, terms, project credit

## 2. Hero copy

- **Headline:** Find the likely fault / Have the part ready (shortened from "Have the right part
  ready", which at Heading 1 is wider than the hero column and left "ready" alone on a line)
- **Subheadline:** AutoSys suggests the three most likely faults from the symptoms your
  technician ticks, takes the parts out of stock when the repair is confirmed, and
  forecasts what to reorder. Built for small workshops in Oman.
- **CTA:** Try the live demo
- **Proof line:** The right fault was in the top three for 85.0% of 3,822 test complaints (read live from the model files).

## 3. Benefits

1. **Three likely faults, not one guess.** Learned from 19,107 real vehicle complaints, it
   shows the top three with the symptoms that weighed most. Your technician confirms.
2. **Stock that always adds up.** Every sale, repair and delivery is a ledger entry.
   Confirming a repair takes its parts out in one step, and nothing is ever half saved.
3. **Reorder before the shelf is empty.** A three month forecast for each part sets its
   reorder point and suggests how many to order.
4. **Made for Gulf workshops.** 37 makes and 898 models, including the Hilux, Patrol and
   Pajero. Prices in OMR. No customer personal data is stored.

## 4. How it works

1. **Tick the symptoms.** Choose the make, model and year, then tick what you see, hear and smell.
2. **Confirm the fault.** Check the three suggestions, pick the actual fault and the parts you used.
3. **Stock and forecast update.** The parts leave stock at once, and the usage feeds next
   month's forecast.

Tagline reveal: *Every confirmed repair / makes the next forecast / a little sharper*

## 5. FAQ

1. Does AutoSys replace the technician?
2. Where does the diagnosis model learn from?
3. Will it know Gulf models like the Hilux or Patrol?
4. What does it store about customers?
5. How does the forecast decide what to reorder?
6. What happens if a part runs out while I confirm a repair?
7. Who can see and change what?
8. Can I try it without touching real data?
9. What does it need to run?

## 6. SEO / AEO

**noindex.** The page runs on a local demo server with sample data and published demo
accounts, so it must not appear in search. Title and description are still set for
sharing: *AutoSys · Fault diagnosis and parts forecasting for workshops*. The FAQ is
plain question and answer text, so it is ready for FAQ schema if the page is ever
deployed publicly.

## 7. Layout

**A. Classic hero plus sections.** The product is understandable from one visual: a live
diagnosis card showing the top three faults and the parts in stock. The argument is short
enough not to need the long form story layout.
