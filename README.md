# X12 supply chain

A Python translator for three synthetic X12 004010 documents. An order for four paper boxes and two rolls of tape becomes a ship notice and a $16.00 invoice in the sample files. Each file is a separate interchange. The translator reads the business fields into editable JSON, writes the JSON back to X12 and can act as a receiver that returns a 997 functional acknowledgment.

![Interchange desk showing the purchase order and its functional acknowledgment](docs/interchange-desk.png)

## Inspect an interchange

Open a receiver session in the **Interchange desk**. Its inbox shows the real acknowledgment for each file, the envelope controls and the translated lines. Expand a record to read its source, named JSON or complete 997.

```sh
python3 -m x12 report examples/order.edi examples/shipment.edi examples/invoice.edi > interchanges.html
```

Open `interchanges.html` in a browser. The report runs locally with a temporary ledger. Pass the same file twice to see duplicate handling. The dark panels and blue selection state follow [my portfolio](https://gabrielparra.dev).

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

In the last command, `AK1*PO*41` identifies the incoming group. `AK2*850*0100` identifies the order. `AK9*A*1*1*1` means one declared, one received and one accepted. A second delivery exits with status 2 and a duplicate notice on stderr. Use the same ledger across invocations. It allocates the outbound interchange control and claims the inbound sender, receiver and control number in one SQLite transaction.

## Local trading agreement

| Transaction | Segment sequence inside ST/SE | Fields checked |
| --- | --- | --- |
| 850 purchase order | BEG, one or more PO1, CTT | Order type and date, SKU, quantity, unit, price and line count |
| 856 ship notice | BSN, one shipment HL, one or more item HL/LIN/SN1 loops | Ship date and time, unique hierarchy IDs, item-to-shipment links, SKU and shipped quantity |
| 810 invoice | BIG, one or more IT1, TDS | Invoice and order references, dates, item amounts and a total expressed in cents |

Each interchange has one functional group. A group may carry several transactions of the same type. ISA uses fixed widths, mutually defined partner qualifiers, test mode and no authorization or security information. ISA supplies the separators. JSON preserves padding, empty positions, leading zeros, numeric text and transaction order. Output uses a canonical wire layout with no inter-segment newlines.

An addressable group or transaction error produces a 997 and exit code 2. AK3 and AK4 locate the first failing business segment and field in each rejected set. AK5 reports ST/SE issues. AK9 reports GS/GE issues or partial acceptance. For example, mismatched GS06 and GE02 produce group error 4. An invalid ISA/IEA or unusable routing identifier fails locally. Interchange-level TA1 generation is outside this lab. [997 reference](https://learn.microsoft.com/en-us/biztalk/core/x12-997-acknowledgment-error-codes)

## Verification

`make test` runs Ruff and pytest. The golden files pair each wire example with its expected named JSON, in both directions. Hypothesis varies document type, control number, separators, SKU and price text and checks exact wire stability. Other tests check acknowledgment codes and counts, a partially accepted group, concurrent receipt claims and a CLI round trip with replay from a separate process.

## Limits

Personal lab with invented partners, SKUs and documents, run locally. The implementation covers the trading agreement above. General X12 validation, invoice reconciliation, AS2 transport, trading-partner certification and production traffic are outside the tested scope. A 997 records syntax acceptance under the local agreement. It carries no promise to fulfill an order.

MIT licensed. See [LICENSE](LICENSE).
