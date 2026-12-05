# X12 supply chain

A Python translator for three synthetic X12 004010 documents. An order for four paper boxes and two rolls of tape becomes a ship notice and a $16.00 invoice in the sample files. Each file is a separate interchange. The translator reads the business fields into editable JSON, writes the JSON back to X12 and can act as a receiver that returns a 997 functional acknowledgment, or a TA1 interchange acknowledgment when the envelope itself is rejected.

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

`make test` runs Ruff and pytest. The golden files pair each wire example with its expected named JSON, in both directions. Hypothesis varies document type, control number, separators, SKU and price text and checks exact wire stability. A second property gives the same interchanges a mismatched IEA02 and checks that the TA1 uses the sender's separators and echoes the generated ISA13, date and time. Other tests check acknowledgment codes and counts, a partially accepted group, concurrent receipt claims, a golden TA1, every TA105 note in the table, readable versus unaddressable envelopes and a CLI round trip with replay from a separate process.

## Limits

Personal lab with invented partners, SKUs and documents, run locally. The implementation covers the trading agreement above. General X12 validation, invoice reconciliation, AS2 transport, trading-partner certification and production traffic are outside the tested scope. A 997 records syntax acceptance under the local agreement. It carries no promise to fulfill an order.

MIT licensed. See [LICENSE](LICENSE).
