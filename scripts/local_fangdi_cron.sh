#!/bin/bash
cd "/Users/360qf/Library/CloudStorage/OneDrive-Personal/投资/量化宏观/house_price_quant"
uv run --with playwright python3 crawler/fangdi_daily.py >> logs/fangdi.log 2>&1
