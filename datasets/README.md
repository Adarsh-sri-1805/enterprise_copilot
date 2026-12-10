# Synthetic VPN dataset

The workbench seeds 10 troubleshooting documents, 40 historical cases, 20 managed assets, 12 demo incidents and 1,000 timestamped log events. The loader in `backend/demo.py` uses scenario statements and guides from `evidence/fixtures.py`. Each scenario has separate before- and after-resolution log files. Historical records and knowledge passages provide supporting evidence during correlation.

`evaluation/workbench.json` contains expected demo outcomes for offline evaluation. Application code does not read it.

