.PHONY: test demo
RUN = uv run --locked

test:
	$(RUN) ruff check x12 tests
	$(RUN) ruff format --check x12 tests
	$(RUN) python -m pytest -q

demo:
	$(RUN) python -m x12 decode examples/order.edi
	$(RUN) python -m x12 receive examples/order.edi --ledger :memory:
	$(RUN) python -m x12 reconcile examples/order.edi examples/invoice.edi
	$(RUN) python -m x12 reconcile examples/order.edi \
		examples/reconcile/invoice-same-total.edi; test $$? -eq 1
