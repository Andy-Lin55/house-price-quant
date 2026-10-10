import asyncio
import importlib.util
import json
import sys
from housequant.store import Store
from test_store import row

def test_mcp_server_available():
    assert importlib.util.find_spec('housequant.mcp_server'), 'Missing readonly stdio MCP server'

def test_stdio_query_and_export_real_data(tmp_path):
    from mcp import ClientSession,StdioServerParameters
    from mcp.client.stdio import stdio_client
    s=Store(tmp_path/'house.db');rid=s.create_run(dataset='listing',city='sh',scope={'url':'https://sh.lianjia.com/ershoufang/'})
    x=row('001');x['source_url']='https://sh.lianjia.com/ershoufang/001.html';s.commit_page(rid,1,[x],source_url=None)
    async def check():
        params=StdioServerParameters(command=sys.executable,args=['-m','housequant.mcp_server','--db',str(s.path),'--exports',str(tmp_path/'exports')])
        async with stdio_client(params) as (read,write):
            async with ClientSession(read,write) as client:
                await client.initialize()
                tools=await client.list_tools();names={t.name for t in tools.tools}
                assert {'query_listings','listing_history','data_quality','export_observations','compare_runs','comparable_rent'}<=names
                for t in tools.tools:
                    if t.name!='export_observations':assert t.annotations.readOnlyHint is True
                result=await client.call_tool('query_listings',{'city':'sh'})
                assert result.isError is False and result.structuredContent['total']==1
                result=await client.call_tool('export_observations',{'city':'sh','format':'jsonl'})
                assert result.isError is False and result.structuredContent['row_count']==1
                with open(result.structuredContent['path']) as f:assert json.loads(f.readline())['source_listing_id']=='001'
                illegal=await client.call_tool('query_listings',{'city':"sh'; delete from observation;--"})
                assert illegal.isError is True
    asyncio.run(asyncio.wait_for(check(),20))
