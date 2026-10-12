"""Portable local MCP entry point: import code and locate data beside this file."""
from pathlib import Path
import os,sys
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
os.environ['HOUSEQUANT_HOME']=str(ROOT)
from housequant.mcp_server import main
if __name__=='__main__':main()
