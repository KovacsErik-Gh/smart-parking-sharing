PY ?= .venv/bin/python
.PHONY: install broker backend sim gate dashboard test train experiments secrets demo
install:
	python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
broker:
	$(PY) tools/dev_broker.py
backend:
	$(PY) -m uvicorn backend.app:app --port 8000
sim:
	$(PY) -m simulator.spot_simulator --spots 5
gate:
	$(PY) -m simulator.gate_simulator
dashboard:
	$(PY) -m streamlit run dashboard/dashboard.py
test:
	$(PY) -m pytest -q
train:
	$(PY) -m ml.train
experiments:
	$(PY) -m experiments.run_experiments
secrets:
	$(PY) tools/gen_security.py
demo:
	./demo.sh
