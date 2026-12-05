.PHONY: test demo
RUN = uv run --locked

test:
	$(RUN) ruff check x12 tests
	$(RUN) ruff format --check x12 tests
	$(RUN) python -m pytest -q

demo:
	$(RUN) python -m x12 decode examples/order.edi
	$(RUN) python -m x12 receive examples/order.edi --ledger :memory:
