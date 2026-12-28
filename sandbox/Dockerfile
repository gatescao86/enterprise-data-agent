# The sandbox image that runs Claude's analysis code.
# Build once:   docker build -t data-agent-sandbox sandbox/
#
# The security settings (no network, read-only, memory limits, ...) are NOT
# here: they are passed to `docker run` in src/data_agent/analysis.py.

FROM python:3.12-slim

# Same versions as the host, so code behaves the same in both places.
RUN pip install --no-cache-dir pandas==3.1.2 pyarrow==26.0.1 matplotlib==3.11.2
# For pd.read_excel on uploaded files: .xlsx (openpyxl) and old .xls (xlrd).
RUN pip install --no-cache-dir openpyxl==3.1.5 xlrd==2.0.2
# Interactive charts: Altair builds Vega-Lite specs, vl-convert draws them as PNG
# (offline). chartkit.save_chart writes both to outputs/; see sandbox/chartkit.py.
RUN pip install --no-cache-dir altair==6.4.0 vl-convert-python==1.9.0.post1
# The skills' rules (tested on the host): ownershipkit (fund-ownership-analysis),
# treasurykit (treasury-balance-sheet-benchmark); templatekit fills their Excel templates.
COPY chartkit.py chart_theme.json templatekit.py ownershipkit.py treasurykit.py /opt/chartkit/
ENV PYTHONPATH=/opt/chartkit

# A user without root rights. (At run time we pass --user with your own id,
# so files written to the workspace belong to you.)
RUN useradd --create-home sandbox
USER sandbox
WORKDIR /workspace
