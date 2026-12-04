# Local hot-dev helpers (no LaunchAgents / no boot items).

.PHONY: dev viewer doctor

dev viewer:
	. .venv/bin/activate && python -m streamlit run src/indusradar/viewer/app.py \
		--server.address 127.0.0.1 \
		--server.port 8501 \
		--server.headless true \
		--server.runOnSave true

doctor:
	. .venv/bin/activate && indusradar doctor
