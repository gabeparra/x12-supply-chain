# X12 supply chain

A Python translator for three synthetic X12 004010 documents. An order for four paper boxes and two rolls of tape becomes a ship notice and a $16.00 invoice in the sample files. Each file is a separate interchange. The translator reads the business fields into editable JSON, writes the JSON back to X12 and can act as a receiver that returns a 997 functional acknowledgment, or a TA1 interchange acknowledgment when the envelope itself is rejected. It can also check an invoice against its order, line by line.

![Interchange desk showing the purchase order and its functional acknowledgment](docs/interchange-desk.png)

## Inspect an interchange

Open a receiver session in the **Interchange desk**. Its inbox shows the real acknowledgment for each file, the envelope controls and the translated lines. Expand a record to read its source, named JSON, complete 997 or the TA1 for a rejected envelope.

```sh
python3 -m x12 report examples/order.edi examples/shipment.edi examples/invoice.edi > interchanges.html
```

Open `interchanges.html` in a browser. The report runs locally with a temporary ledger. Pass the same file twice to see duplicate handling. The dark panels and blue selection state follow [my portfolio](https://gabrielparra.dev).

![A repeated order rejected with a TA1 duplicate notice](docs/interchange-ta1.png)

## Try it

Python 3.12 and uv run the checks. The translator itself uses only the Python standard library.

```sh
make test
make demo
python3 -m x12 decode examples/order.edi > order.json
python3 -m x12 encode order.json > order.edi
cmp examples/order.edi order.edi
python3 -m x12 receive order.edi --ledger receipts.sqlite
```

In the last command, `AK1*PO*41` identifies the incoming group. `AK2*850*0100` identifies the order. `AK9*A*1*1*1` means one declared, one received and one accepted. A second delivery exits with status 2, prints a duplicate notice on stderr and writes `TA1*000000041*260117*0935*R*025` inside a reply interchange on stdout. Use the same ledger across invocations. It allocates the outbound interchange control and claims the inbound sender, receiver and control number in one SQLite transaction.

## Compare an order with its invoice

`reconcile` reads one 850 and one 810 and checks whether the invoice bills what was ordered. It never writes a ledger or sends an acknowledgment.

```sh
python3 -m x12 reconcile examples/order.edi examples/invoice.edi
```

```text
Order ORDER-12 dated 20260115
Invoice INV-12 cites order ORDER-12 dated 20260115

SKU        Ordered  Invoiced  PO price  Inv price  PO amt  Inv amt
PAPER-BOX        4         4      3.25       3.25   13.00    13.00  ok
RED-TAPE         2         2      1.50       1.50    3.00     3.00  ok

Order total 16.00, invoice lines 16.00, invoice TDS 16.00
MATCH: invoice agrees with the order on reference, lines and total
```

A matching total doesn't settle it. `examples/reconcile/invoice-same-total.edi` is a valid invoice for the same order that also comes to $16.00, and a receiver accepts it with `AK9*A`. The comparison still lists every difference:

```sh
python3 -m x12 reconcile examples/order.edi examples/reconcile/invoice-same-total.edi
```

```text
Order ORDER-12 dated 20260115
Invoice INV-12 cites order ORDER-12 dated 20260115

SKU        Ordered  Invoiced  PO price  Inv price  PO amt  Inv amt
PAPER-BOX        4         4      3.25       3.00   13.00    12.00  DIFF
RED-TAPE         2         4      1.50       1.00    3.00     4.00  DIFF

Order total 16.00, invoice lines 16.00, invoice TDS 16.00
MISMATCH: 5 discrepancies
  PAPER-BOX unit price: ordered 3.25, invoiced 3.00
  PAPER-BOX line amount: ordered 13.00, invoiced 12.00
  RED-TAPE quantity: ordered 2, invoiced 4
  RED-TAPE unit price: ordered 1.50, invoiced 1.00
  RED-TAPE line amount: ordered 3.00, invoiced 4.00
```

Exit status 0 means a match, 1 means at least one discrepancy and 2 means the pair can't be compared. Add `--json` for the same result as named fields.

Both samples arrive from the same interchange sender at the same receiver. The command checks those qualified partner IDs before comparing order references. Two suppliers can use the same order number, so a pair from different senders exits 2.

What it checks:

- The order number and order date in BIG04 and BIG03 against BEG03 and BEG05.
- For each SKU, quantity, unit price and line amount on both sides, plus SKUs that only one side lists.
- The TDS total against the invoice's own lines and against the order total.

Lines pair by SKU, not by line number. Lines that repeat a SKU at the same unit price are added together, so an invoice that splits four boxes into one and three still matches. A SKU listed at two different unit prices in one document is ambiguous, so the command stops with exit 2 instead of guessing which order line each one belongs to. Amounts are exact decimals from the wire text and are never rounded, so three items at 0.3333 total 0.9999 and don't match a TDS of 100 cents.

Each file must hold one functional group with exactly one transaction of the right type that passes the same syntax checks as `decode`. Anything else, such as a ship notice, a group with two invoices, a syntax error or a broken envelope, exits 2 with the reason on stderr. The comparison doesn't depend on the 997 or TA1 outcome, and it doesn't use the 856, because the ship notice in this profile carries no order reference to match on.

## Local trading agreement

| Transaction | Segment sequence inside ST/SE | Fields checked |
| --- | --- | --- |
| 850 purchase order | BEG, one or more PO1, CTT | Order type and date, SKU, quantity, unit, price and line count |
| 856 ship notice | BSN, one shipment HL, one or more item HL/LIN/SN1 loops | Ship date and time, unique hierarchy IDs, item-to-shipment links, SKU and shipped quantity |
| 810 invoice | BIG, one or more IT1, TDS | Invoice and order references, dates, item amounts and a total expressed in cents |

Each interchange has one functional group. A group may carry several transactions of the same type. ISA uses fixed widths, mutually defined partner qualifiers, test mode and no authorization or security information. ISA08 and GS03 name LAB-RECEIVER, and GS02 repeats the ISA06 sender. ISA supplies the separators. JSON preserves padding, empty positions, leading zeros, numeric text and transaction order. Output uses a canonical wire layout with no inter-segment newlines.

An addressable group or transaction error produces a 997 and exit code 2. AK3 and AK4 locate the first failing business segment and field in each rejected set. AK5 reports ST/SE issues. AK9 reports GS/GE issues or partial acceptance. For example, mismatched GS06 and GE02 produce group error 4. [997 reference](https://learn.microsoft.com/en-us/biztalk/core/x12-997-acknowledgment-error-codes)

An envelope the receiver can't accept gets a TA1 instead, also with exit code 2. TA101 to TA103 repeat ISA13, ISA09 and ISA10 exactly as received, and TA105 names the first fault this agreement checks:

| TA105 | Fault |
| --- | --- |
| 001 | ISA13 and IEA02 differ |
| 009 | ISA08 names a receiver other than LAB-RECEIVER |
| 010 to 013 | Authorization or security fields outside this agreement |
| 014, 015 | Impossible interchange date or time |
| 016, 017 | Standards identifier other than U, or a version other than 00401 |
| 019, 020 | ISA14 other than 0, or ISA15 other than T, since this agreement runs in test mode only |
| 021 | IEA01 doesn't match the number of GS segments |
| 022 | An envelope segment inside the functional group |
| 023 | Missing final terminator or IEA |
| 024 | Unusable GS or GE, GS02 or GS03 that differs from the ISA partners, an ST02 that can't be echoed in AK2, an empty or second functional group, composite elements or nonprintable characters |
| 025 | Duplicate interchange control number |

This receiver never processes a group inside a faulty envelope, so TA104 is always R. Azure Logic Apps marks some of these codes E (accepted with errors) under its own engine policy. [TA1 reference](https://learn.microsoft.com/en-us/azure/logic-apps/logic-apps-enterprise-integration-x12-ta1-acknowledgment)

A TA1 goes out only when the separators, ISA field widths, ZZ partner IDs and the digits in ISA09, ISA10 and ISA13 can be echoed as received. Anything less fails locally with no reply, because a response would have to guess who sent it. A rejected interchange never claims its control number, so a corrected resend under the same ISA13 is accepted. The TA1 itself is an outbound interchange and takes the next outbound control number from the ledger.

## Verification

`make test` runs Ruff and pytest. The golden files pair each wire example with its expected named JSON, in both directions. Hypothesis varies document type, control number, separators, SKU and price text and checks exact wire stability. A second property gives the same interchanges a mismatched IEA02 and checks that the TA1 uses the sender's separators and echoes the generated ISA13, date and time. The reconcile tests run the command on the matching sample and on syntactically accepted invoices with a wrong order number, short quantity, changed price, unordered SKU, a TDS that disagrees with its lines and line differences hidden behind an equal total. They also cover split lines, one SKU at two prices and inputs that can't be compared. Other tests check acknowledgment codes and counts, a partially accepted group, concurrent receipt claims, a golden TA1, every TA105 note in the table, readable versus unaddressable envelopes and a CLI round trip with replay from a separate process.

## Limits

Personal lab with invented partners, SKUs and documents, run locally. The implementation covers the trading agreement above. General X12 validation, AS2 transport, trading-partner certification and production traffic are outside the tested scope. `reconcile` compares two sample documents under the rules above. It doesn't handle partial or multiple invoices for one order, credits, allowances, taxes, freight, units other than EA, receipt of goods or any accounting system. A 997 records syntax acceptance under the local agreement. It carries no promise to fulfill an order.

MIT licensed. See [LICENSE](LICENSE).
