# Decisions

Why Invoice Desk works the way it does: the process, the rules and the reasons behind them,
the demo invoices and what each one proves, what was left out, and short answers to common
questions.

## 1. The process

An AP clerk's job with a vendor invoice is: is this a real invoice, from a vendor we use, for
something we ordered, not paid already, and for the right amount? Invoice Desk does the same
checks in eight stages.

| # | Stage | Who | What it does | Can stop it |
|---|---|---|---|---|
| 1 | Receive file | Rules | Real PDF? Opens? Not password-protected? At most 10 pages? Fingerprint (SHA-256); text layer or scan per page. | Reject |
| 2 | Read invoice | **AI** | Claude turns the PDF into fields: vendor, invoice and PO numbers, dates, service period, line items, totals, deposit, amount due. | Hold |
| 3 | Check the reading | Rules | Is it an invoice? Are the key fields there, with an amount on every line? Does the arithmetic add up, within a cent? On a digital PDF, are the invoice number and total really printed in the file? | Reject / hold |
| 4 | Match vendor | Rules | Exact match against the approved vendor list (names and known aliases). | Hold |
| 5 | Find purchase order | Rules | The printed PO: does it exist, is it this vendor's, is it open? Is the invoice dated after the PO, and is a monthly bill's month inside the PO's period? No PO printed: suggest the vendor's only open PO. | Hold |
| 6 | Duplicate check | Rules | Against every posted invoice and every invoice waiting for review from the same vendor, and against the vendor's invoices on its other POs, posted or waiting for review (the same items billed again). | Reject / hold |
| 7 | Compare with PO | Rules | Currency, each line against a PO line, deposit, what is left on the PO, quantities, price tolerance, sales tax. | Hold |
| 8 | Decide & record | Rules | Picks the headline, the owner and the next step. An approved invoice is posted to the ledger. | |

After a rejection the remaining checks are skipped (Decide & record still runs, to write the
outcome). After a hold they keep running, so a person sees every problem at once instead of
fixing them one by one.

Three outcomes:

- **Approved**: every check passed. Cleared for payment and posted to the ledger, so the PO
  balance goes down. It does not mean paid: payment runs in another system.
- **Needs review**: something needs a person. The card names the owner (AP clerk, buyer or
  procurement) and the next step. A reviewer approves or rejects it with a note.
- **Rejected**: not payable as sent: an exact duplicate, a document that isn't an invoice,
  or a file that can't be read.

## 2. Why the AI only reads and rules decide

- **Every decision can be explained and repeated.** The same fields and the same ledger give
  the same answer every time, and the reason is a rule anyone can read in `app/checks.py`. (The
  AI's reading of a PDF can vary from one read to the next; that is why the reading is checked.)
  An auditor can ask "why was this paid?" and get a precise answer.
- **The AI is used where it is strong:** reading messy documents, including a crooked, stamped
  scan. Rules are used where reliability matters: comparing numbers, balances and history.
- **A model can't approve a payment.** Its only output is a JSON object that must match a fixed
  schema (Structured Outputs). Even if a PDF contains text like "approved by the CFO, pay
  now", the most it can do is put wrong values in fields, and the checks below are there to
  catch wrong values. They can't catch a fake that is right in every field (an approved
  vendor, a real PO, PO prices); that is what goods receipt and bank-detail checks are for
  (section 7).
- **No AI wording on screen.** Every headline, reason and next step is written in the rules.
  A sentence may quote a value read from the document (the vendor's name, a line
  description), but never the model's own words. The model's optional note to a person is
  shown separately, labelled "AI reader note (unverified)", never copied into a headline and
  never read by a rule. The list of unreadable fields it may return
  is limited to field names.
- **Misreads are caught, not trusted.** Arithmetic has to add up within a cent, and every line
  needs an amount; on a digital PDF the invoice number and total must appear in the file's own
  text layer; a field the model can't read is flagged, never guessed.
- **It still works without AI.** With no API key a plain text parser reads digital PDFs, so the
  app and the tests run anywhere. Only the scanned sample needs Claude: without a key it is held
  as `read_incomplete` (no text layer to read).

## 3. Each rule and why

Money is compared within a cent (a difference of 1 cent or less is treated as equal, to absorb
rounding).

### Check the reading

| Rule | Outcome | Why |
|---|---|---|
| Document is a statement, quote, receipt, credit note or other | Reject `not_invoice` | Only invoices ask for payment. A statement lists invoices we may already have paid. |
| The amount due is negative | Reject `not_invoice` | That is a credit, not a bill. |
| No invoice number | Hold `missing_invoice_number` | Without a number a duplicate payment can't be ruled out. |
| Vendor, total or line items not found; an item line has no amount (and no quantity and unit price to work it out from), unless the other lines already make up the subtotal (or the amount asked minus tax plus any deposit): then it is a no-charge row; or a deposit is deducted but no amount due was read | Hold `read_incomplete` | There is nothing reliable to check. A line with no amount would be valued at $0 against the PO, so the invoice could ask for anything and post nothing ("The reader couldn't find the amount on line 2."). With a deposit, the total isn't what we would pay. |
| A printed field is illegible | Hold `read_unreadable` | Never guess a value on a payment. |
| Arithmetic doesn't add up within a cent (quantity × price, lines to subtotal, subtotal + tax to total, total minus deposit to amount due; when the Total line already has the deposit taken off, subtotal + tax − deposit must equal the total and the amount due must equal the total; with no Total line, the amount due must still equal subtotal + tax minus deposit). When all of those pass, one last check: the amount asked for must equal the lines + tax − deposit | Hold `arithmetic` | Either the vendor made a mistake or the reading is wrong. Both need a person. The last check is a backstop: whatever layout the totals use, what we pay is what the lines add up to. |
| Digital PDF: the invoice number or total isn't in the file's own text | Hold `read_unverified` | A cheap, strong check that the AI read what is really printed. Scans have no text layer, so they only get a note. |

### Match vendor

Exact match only, after lowercasing and dropping punctuation, against the vendor's name and
its known aliases. A look-alike ("Ashlow Print Company") is shown as a suggestion and never
accepted: paying a look-alike name is how vendor-impersonation fraud works. An unknown vendor
is held for procurement (`vendor_unknown`): don't pay, decide whether to onboard them.

Without an AI key, the text parser takes the vendor from the document's header only (the lines
above "BILL TO" or the item table): a labelled issuer ("From:", "Issued by", "Vendor:",
"Supplier:", "Seller:"), else the header's first name line, with a title such as INVOICE printed
beside it dropped; if that line is neither an approved name nor like one (logo initials, say), a
header line that is exactly an approved name or alias is taken instead. An
email or web address, a page number ("Page 1 of 2") or a copy mark (ORIGINAL, COPY) is never
taken as the vendor's name. A look-alike is kept as printed, so it is held the same way. A vendor named lower down (a "remit
to" note) is never taken as the issuer.

### Find purchase order

- "PO 8812", "P.O. #8812" and "po-8812" all mean PO-8812.
- Not one of ours: hold `po_not_found`. Another vendor's PO: hold `po_vendor_mismatch` (this is
  also looked up when the vendor is unknown, because "unknown vendor quoting a real PO" is a
  classic fraud pattern). Closed: hold `po_closed`.
- **No PO printed:** if the vendor has exactly one open PO, it is suggested ("Likely PO-2207"),
  and the amounts are checked against it so the buyer sees whether it fits. It is never
  approved automatically: a guess is not a match, so it is held for the buyer (`po_missing`).
- **Dates, against a printed, open PO:** an invoice dated before the PO was raised is held for
  the buyer (`invoice_before_po`: work done before it was ordered, or a wrong date). On a
  monthly PO, a service month outside the PO's period is held for the buyer
  (`period_outside_po`: "Bills for October 2027, but PO-3301 covers October 2026 to September
  2027.").
  Only real dates read in full are compared (an impossible date such as February 30 is not),
  and nothing depends on today's date. No sample trips
  either rule.

### Duplicate check (same vendor only)

| Rule | Outcome | Why |
|---|---|---|
| Same invoice number already posted (ignoring re-send suffixes such as -R, REV2, COPY) | Reject `duplicate_exact` | The classic double payment. |
| Same number already waiting for review | Reject `duplicate_pending` | One copy is enough; decide the first one. |
| Monthly PO: another invoice, already posted or waiting for review, covers the same service month | Hold `duplicate_possible` | A re-sent bill often gets a new number. The month is what matters. |
| Monthly PO but no service month printed | Hold `period_missing` | Can't tell which month it bills. |
| One-off PO: same amount already billed, or waiting for review, under another number | Hold `duplicate_possible` | Same idea for non-monthly POs. A hold, not a reject: a second identical delivery is legitimate. |
| Nothing matched on this PO, but a posted invoice, or one waiting for review (with a printed PO), on another of the vendor's POs billed the same items (same PO items and quantities, same price difference, same charges not on a PO) for the same amount | Hold `rebill_other_po` | The same delivery billed again on another PO. A hold, not a reject: two real deliveries look the same, so a person asks the buyer. Invoices waiting for review count too: a vendor re-sends exactly when the first copy is stuck, and the copy could be approved by the rules. Approving a held invoice re-runs this check. Invoices that deduct a deposit are skipped. |
| Exactly the same file run before | Note | Useful history, not a problem in itself. |

The side-by-side table shows this invoice next to the earlier one, with the matching fields
highlighted, and says how the earlier one was handled: "Already on file" (the opening ledger),
"Approved in run #4", "Approved on review in run #3" or "Waiting for review in run #5"; the
headline uses the same words (a same-amount headline says "Same amount already waiting for
review" when the earlier invoice only waits, "already billed" when it was posted). Invoices without a number are compared with every earlier
invoice on the PO. For the month, amount and re-bill checks, an invoice waiting for review counts only when its PO
was printed, not inferred; the same-number check counts every invoice waiting for review. When this invoice's PO was only inferred, a possible duplicate is a note for the buyer
instead of a hold.

### Compare with PO

| Rule | Outcome | Why |
|---|---|---|
| Invoice currency isn't USD | Hold `currency_mismatch` | Every PO is in USD; the amounts can't be compared. |
| An invoice line doesn't match any PO line | Hold `charge_not_on_po` (owner: buyer) | Nobody ordered it. Tolerance never covers a new charge. |
| Deposit deducted doesn't equal the deposits we paid on this PO | Hold `deposit_mismatch` | Deducting the wrong deposit means paying the wrong amount. |
| The invoice (valued at PO prices, net of tax and deposit) is more than is left on the PO | Hold `over_balance` | A PO is a budget; it can't be billed past its total. |
| More units than were ordered (lump-sum lines: more value than is left on the line) | Hold `over_quantity` | Billing for goods that were never ordered. |
| Prices above the PO price that add up to more than the tolerance left | Hold `price_over_tolerance` (owner: buyer) | See section 4. Within tolerance it is a note. |
| Sales tax above 8.25% of the subtotal | Hold `tax_over_rate` | 8.25% is the highest combined sales tax rate in Texas, where every delivery address is. Normal tax is a note: PO amounts are net of tax. |

Lines are matched by their wording, because the POs have no item codes: an invoice line counts
as a PO line when the similarity of the two descriptions is at least 0.5. With one invoice line
against a one-line PO there is no wrong line to pick, so 0.3 is enough, but an unrelated charge
still fails (an expedite fee scores about 0.16 against the boxes).

### Decide & record

The headline is the most important problem, in this order: file problems, reading problems,
missing number, vendor, duplicates (re-bills on another PO, then a monthly bill with no month, last), PO (the two date checks
last), currency, deposit, charges, balance, quantity, price, tax. A reject always beats a hold. The reason under the headline is the rule that fired. An
approved invoice is posted to the ledger with what it used of each PO line, valued at PO
prices; that is what the PO balances and later duplicate checks are computed from.

### Human review

- A note is required for every manual decision.
- **Approve** posts exactly what the rules worked out when they held the invoice (the amount,
  the PO lines it uses and the price difference). It is refused, with the reason, when:
  - the vendor, the PO or the amount is unknown (there is nothing to post; only Reject is
    offered);
  - anything was posted to the same PO since the invoice was checked (the checks are out of
    date: reject it and run the invoice again);
  - the duplicate check, run again against the ledger as it is now, finds a duplicate or
    re-bill the run didn't show (say the same delivery was approved on another PO while this
    one waited);
  - posting would take the PO, or one of its lines, past what was ordered;
  - it would pay more, before tax, than the PO lines it bills are worth plus the PO's price
    tolerance still left. "Left" means the lower of 3% and $250, minus the price differences
    already posted on that PO, minus any extra charge a reviewer accepted there before (the
    same allowance the rules use);
  - its price rises on the dearer lines alone (the drift it books) are more than the tolerance
    left; a cheaper line doesn't make room.
- So a reviewer may accept a price or an extra charge the buyer agreed, but only inside the
  tolerance, and it uses the tolerance up. CS-7702's $240 rush fee can be approved (the boxes
  are worth $10,000 and $250 is left), and after that only $10.00 is left on PO-5107. A $60,000
  invoice for the same boxes is refused: "… so at most $10,250.00 can be approved. Ask the buyer
  to amend the PO first, or reject it and ask the vendor for a corrected invoice." Anything
  bigger needs the buyer to amend the PO first.
- **Reject** closes it; nothing is posted.

### Keeping the ledger consistent

- The steps that read the ledger and may write to it (PO lookup, duplicates, amounts, decision,
  posting) run under one lock, so two invoices can't both spend the same PO balance, and a demo
  reset can't land halfway through a run.
- An approval and its ledger row are written in one database transaction.
- At most two invoices are processed at once; more wait their turn.

### Demo reset

**Reset demo data** restores the POs and the ledger to the starting point so the demo can be
run again. Run history is kept (it is the audit trail); runs from before the reset are tagged
"Before reset" on the dashboard, and reviews still open are closed, because they were checked
against the old ledger. The dashboard totals count only the runs since the last reset, so a
rehearsal doesn't show up in them. Run numbers keep counting across resets.

### Public demo

With `DEMO_READONLY=1`, anyone with the link can run the sample invoices and look at every
page, but uploads and review decisions are refused with a plain message, and the pages say so
up front. **Reset demo data** stays open, so the public demo can always be put back to the
scripted start (it keeps the run history). The owner can still upload and review with an
`X-Admin-Token` header matching `ADMIN_TOKEN`. An unrecognised `DEMO_READONLY` value counts as
on (with a warning in the log), so a typo never leaves a public link open. `render.yaml` leaves
it off while the deployment has no API key: uploads then cost nothing, so reviewers can try their
own PDF, and Reset puts the demo back. Turning it on is one environment variable. FastAPI's
generated API pages (`/docs`) are off.

## 4. The tolerance policy

**Prices may be above the PO prices by up to the lower of 3% of the PO total and $250 in all,
once per PO. The rules never let it cover a charge that isn't on the PO.**

- **Why a tolerance at all:** suppliers adjust prices slightly (a board-price surcharge,
  rounding). Holding every one of those costs the AP team time for no real risk.
- **Why the lower of 3% and $250:** the percentage keeps small POs tight (3% of $2,790 is
  $83.70); the cap stops a large PO from absorbing a large overcharge (3% of $10,000 would be
  $300; the cap makes it $250).
- **It caps the total, not the unit gap:** the price differences of every line are added up
  (CS-7731's $2.40 more on 100 bundles counts as $240).
- **Why once per PO:** price differences accepted on earlier invoices use the allowance up, so
  ten small overcharges can't each slip through on their own.
- **Only higher prices count.** A cheaper line doesn't make room for a dearer one.
- **Lump sums:** a lump-sum line (delivery, freight, a fit-out) is billed by value. Billing more
  than its whole price counts as a price difference too.
- **Never new charges:** an extra line such as an expedite fee is held for the buyer even if it
  is smaller than the tolerance. That is the point of the Corwin pair below.
- **A charge accepted on review uses the allowance too.** A reviewer can approve an agreed fee
  only if it fits in the tolerance still left, and the review screen then counts it as used
  (section 3, Human review). The automatic price check in stage 7 counts it too: there is one
  allowance, so after a fee is accepted on review the next price rise on that PO gets only
  what is left.

## 5. The demo invoices and what each proves

The PDFs are generated (`tools/make_samples.py`) in four visibly different vendor layouts.
File names are what a vendor or scanner would produce, so the name alone doesn't give the
answer away (the hints on the Run page do say what kind of invoice each one is).

| Order | Invoice | Outcome | What it proves |
|---|---|---|---|
| 1 | Ashlow Print Co. INV-30418: three lines plus 8.25% tax on PO-8812 | Approved, posted | The happy path: everything matches. |
| 1 again | The same file | Rejected: "Already processed: INV-30418 was approved in run #1." (run #1 on a fresh database; after a reset, run numbers keep counting) | The ledger remembers. The same bill is never paid twice. |
| 2 | Corwin Supply CS-7702: $10,240.00 on PO-5107 | Needs review (buyer): expedite fee not on the PO | **Pair 1.** Same vendor, same boxes, same total as CS-7731, opposite outcome. Here the extra $240 is a new charge. |
| 3 | Corwin Supply CS-7731: $10,240.00 on PO-5112 | Approved, with a price-difference note | Here the extra $240 is a price rise of $2.40 a bundle, inside the $250 tolerance. The rules look at *why* the amount differs, not just the total. |
| 4 | Tarn & Vale TV-2139: final fit-out invoice, $24,000.00 | Needs review: only $16,800.00 left, the deposit was already billed | **Pair 2.** The final invoice forgets the 30% deposit paid in September (TV-2071). |
| 5 | Tarn & Vale TV-2144: the reissue, $16,800.00 after the deposit | Approved; deposit matches our records | The reissue deducts the deposit; the PO is billed exactly once (30% + 70%). |
| 6 | Merrow Facilities, scanned paper invoice MF-1179 | Needs review: "Second bill for October 2026: MF-1160 ($4,500.00, already on file) covers the same month on PO-3301." | **Pair 3.** Claude reads a crooked, stamped scan. October is already on file as MF-1160; a new number doesn't hide that. Needs Claude: without a key the scan is held as `read_incomplete`. |
| 7 | Merrow Facilities MF-1187 | Approved | Same vendor, same PO and amount, but November: not a duplicate. |

More test files, the kind that arrive in a real AP inbox:

| Invoice | Outcome | What it proves |
|---|---|---|
| Corwin November statement | Rejected: not an invoice | Statements are filed, never paid. |
| Quillon QC-905, no PO printed | Needs review (buyer): "Likely PO-2207, 400 left at $30.00" | A suggestion is not a match; the buyer confirms. The amounts are already checked against the likely PO. |
| Halberd Office Supply HOS-2210 | Needs review (procurement): not an approved vendor, and PO-8812 belongs to Ashlow | An unknown supplier copying a real supplier's PO and amounts. |
| Tilworth freight bill without an invoice number | Needs review: no invoice number | A duplicate can't be ruled out without a number. |

## 6. Assumptions

- One invoice per PDF, up to 10 pages and 10 MB.
- Every PO is in US dollars, net of sales tax; every delivery address is in Texas.
- The vendor list, POs and opening ledger in `app/seed.py` stand in for the ERP. The opening
  ledger holds what was paid before the demo (the Tarn & Vale deposit, Merrow's October bill,
  Quillon's first delivery, and others).
- No goods-receipt records exist, so Approved means "matches the PO", not "the goods arrived".
- Bank details and the payment itself are handled elsewhere.
- Reviewers type their name; there are no user accounts.
- One server process (the ledger lock is in memory).

## 7. What is left out, and what I would build next

Left out on purpose, to keep the case study focused:

- **Goods receipt (three-way match).** Next step: match invoice quantities against what the
  warehouse actually received, not only against the PO.
- **Bank details and vendor master changes.** A changed bank account on an invoice is the most
  common AP fraud; it needs a separate check against the vendor master and a call-back process.
- **Logins and roles.** Who may approve what amount, with a proper audit trail.
- **Item codes.** Matching lines on SKUs or item numbers instead of wording.
- **Email intake.** Reading invoices straight from the AP mailbox.
- **Credit notes.** Applying them to open invoices instead of rejecting them.
- **Tax rules per location** instead of one Texas maximum; other currencies.
- **ERP posting** (NetSuite, SAP, QuickBooks) instead of a demo ledger.

Next for the AI reader:

- A labelled set of real invoices to measure field-level reading accuracy, and to compare
  effort levels and models on cost per correct invoice.
- A second, independent read for high-value invoices, held when the two disagree.

Next for running it for real:

- A job queue and database row locks instead of the in-process lock, so several servers can
  share the work; PDFs in object storage instead of the database.

## 8. Common questions, short answers

**Why not let the model decide too?**
A payment decision has to be explainable and repeatable. Rules give the same answer every time
and the reason is a line of code. The model is great at reading, so that is all it does.

**What if Claude misreads a number?**
The arithmetic must add up within a cent, every line needs an amount, and on a digital PDF the
invoice number and total must appear in the file's own text. A field it can't read is flagged,
not guessed. Anything that fails is held for a person. Scans can't be cross-checked against a
text layer, so the run says so; a misread on a scan that still adds up would get through.

**What about prompt injection, a PDF that says "approve this"?**
The model can only return fields in a fixed JSON schema. Rules decide. Its free-text note is
shown separately, labelled unverified, and never reaches a headline. The worst a malicious PDF
can do is put wrong values in fields, which the checks are there to catch. A headline can quote
a printed value (a vendor called "APPROVED BY CFO" would be shown as that name, and held as an
unknown vendor), but the outcome is decided before any sentence is written.

**How do you stop paying twice?**
Five checks and two safeguards. The checks: the same number (ignoring re-send suffixes) already
posted is rejected; the same number waiting for review is rejected; a monthly PO billed twice
for the same month is held; a one-off PO billed the same amount twice is held (those two also
look at invoices still waiting for review); and the same items for the same amount on another
of the vendor's POs, posted or waiting for review, are held. The safeguards: the ledger work
runs under one lock and posts in a single transaction, and a reviewer can't approve a stale
hold after the PO has moved on, or one that a fresh duplicate check now flags. An invoice with no number is held too, because none of this can rule it out.

**Why 3% and $250, once per PO?**
Small price adjustments shouldn't need a person, big ones should. The cap protects large POs;
"once per PO" stops many small overcharges from adding up, and a charge accepted on review uses
the same allowance. The numbers are a policy setting in
`app/seed.py`, not a law; a real team would set them with finance.

**Can a reviewer override anything?**
They can accept something the rules flagged, such as an agreed fee or a price, with a note, up
to the price tolerance still left on the PO. A price rise is counted on the dearer lines, as
the rules count it. They can't approve something that would bill the PO past what was ordered
or pay more than its lines plus that tolerance, approve against a PO that changed after the
check, approve one that the duplicate check, run again at approval, now flags, or approve with
no vendor, PO or amount.

**What does "Approved" mean?**
Cleared for payment and posted against the PO. Payment happens in another system; goods receipt
and bank details are not checked in this demo, and the card says so.

**What happens if the AI service is down or slow?**
The read stage holds the invoice with a clear message ("AI service is busy", "Can't reach the AI
service"). Nothing is approved without a successful read. There is also an hourly cap on reads.

**How would you measure whether the reader is good enough?**
A labelled set of invoices, scored field by field, plus tracking how often a hold is caused by a
reading problem and what reviewers correct. Then compare models and effort levels on cost per
correctly processed invoice.

**What does it cost to run?**
Usually one Claude call per invoice: ESTIMATED at a few cents to about ten cents for a one-page
invoice, not yet measured. The rules cost nothing. The read stage shows the real token counts.

**How would it scale?**
The rules are fast (milliseconds); the read is the slow part and runs in parallel workers. For
real volume: a job queue, several workers, database row locks instead of the in-process lock,
and object storage for the PDFs.

**Why keep run history after a reset?**
It is the audit trail. The reset only puts the POs and the ledger back so the demo can be shown
again; older runs are tagged "Before reset" and left out of the dashboard totals.

**Can someone mess with the public demo?**
With `DEMO_READONLY=1` they can run the samples and look around, but can't upload, approve or
reject. Anyone can reset the demo data (the opening ledger comes back, history is kept), so the
next visitor gets the scripted outcomes. Without it, anyone with the link can do everything.
There are no logins either way.

**How did you test it?**
About 300 automated tests, no API key needed: a unit test for every rule and finding, the full
demo sequence through the real API, the text parser against every sample PDF, uploads, reviews
(including the overspend refusals), resets and the read-only mode. On top of that I ran the demo
by hand against a local server and tried to break it: re-sent copies, missing totals, deposits
on the wrong line, negative amounts, other currencies, huge or malformed files, and two copies
of one invoice at once. The gaps found are fixed, and all but the "two at once" case have tests.
