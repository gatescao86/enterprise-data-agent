# Sandbox image for model-written analysis code.
# Build: docker build -t data-agent-sandbox sandbox/
# Isolation (network, read-only root, resource limits) is set by `docker run` in src/data_agent/analysis.py.

FROM python:3.12-slim

# Pinned to the host's versions.
RUN pip install --no-cache-dir pandas==3.1.2 pyarrow==26.0.1 matplotlib==3.11.2
# pd.read_excel: .xlsx (openpyxl) and .xls (xlrd).
RUN pip install --no-cache-dir openpyxl==3.1.5 xlrd==2.0.2
# Charts: Altair Vega-Lite specs, rendered to PNG offline by vl-convert (chartkit.py).
RUN pip install --no-cache-dir altair==6.4.0 vl-convert-python==1.9.0.post1
# Skill kits: ownershipkit (fund-ownership-analysis), treasurykit (treasury-balance-sheet-benchmark);
# templatekit fills their Excel templates.
COPY chartkit.py chart_theme.json templatekit.py ownershipkit.py treasurykit.py /opt/chartkit/
ENV PYTHONPATH=/opt/chartkit

# Non-root user. analysis.py runs the container as the host user's uid (--user).
RUN useradd --create-home sandbox
USER sandbox
WORKDIR /workspace
