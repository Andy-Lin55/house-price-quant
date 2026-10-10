"""Local stdio MCP: reads research data, exports files, never starts a crawler."""
from __future__ import annotations
import argparse
from pathlib import Path
from typing import Any
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from .query import Research

READ=ToolAnnotations(readOnlyHint=True,destructiveHint=False,idempotentHint=True,openWorldHint=False)

def build_server(research):
    mcp=FastMCP('房价本地投研',instructions='仅查询本地已保存的公开房源观察。挂牌不是成交。检查 status、snapshot_at、质量与覆盖；禁止把未见房源称为售出。查询不会触发采集；批量导出创建本机文件。')
    @mcp.tool(annotations=READ)
    def query_listings(city:str|None=None,dataset:str='listing',community_id:str|None=None,run_id:str|None=None,date_from:str|None=None,date_to:str|None=None,latest:bool=True,limit:int=100,cursor:str|None=None)->dict[str,Any]:
        """查询挂牌/租赁观察。可按城市、社区、批次和日期筛选；cursor 分页，不静默截断。"""
        return research.query(city=city,dataset=dataset,community_id=community_id,run_id=run_id,date_from=date_from,date_to=date_to,latest=latest,limit=limit,cursor=cursor)
    @mcp.tool(annotations=READ)
    def listing_history(source_listing_id:str,city:str,dataset:str='listing',limit:int=100,cursor:str|None=None)->dict[str,Any]:
        """查询同一平台挂牌 ID 的历史报价；不能解释为同一房屋的重复成交。"""
        return research.history(source_listing_id,city,dataset,limit,cursor)
    @mcp.tool(annotations=READ)
    def compare_runs(previous_run:str,current_run:str)->dict[str,Any]:
        """只有相同范围且完整的两个批次可比较；未见不等于撤牌或售出。"""
        return research.changes(previous_run,current_run)
    @mcp.tool(annotations=READ)
    def comparable_rent(city:str,community_id:str,bedrooms:int,area:float,fitment:str|None=None,as_of_date:str|None=None,max_age_days:int=30)->dict[str,Any]:
        """同社区 ID、卧室、面积段与时点的整租/挂牌比较；样本不足返回状态。"""
        return research.comparable_rent(city,community_id,bedrooms,area,fitment,as_of_date,max_age_days)
    @mcp.tool(annotations=READ)
    def data_quality()->dict[str,Any]:
        """读取数据覆盖、采集完整性、缺失和研究口径/时点限制。"""
        return research.quality()
    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,idempotentHint=False,openWorldHint=False))
    def export_observations(dataset:str='listing',city:str|None=None,community_id:str|None=None,run_id:str|None=None,date_from:str|None=None,date_to:str|None=None,latest:bool=True,format:str='csv')->dict[str,Any]:
        """批量导出本机 CSV/JSONL，不修改数据库。返回文件路径、核对行数与质量清单。"""
        return research.export(dataset=dataset,city=city,community_id=community_id,run_id=run_id,date_from=date_from,date_to=date_to,latest=latest,format=format)
    @mcp.tool(annotations=READ)
    def query_context(dataset:str,city:str|None=None,date_from:str|None=None,date_to:str|None=None,limit:int=100,offset:int=0)->dict[str,Any]:
        """读取宏观/土地/地产股与官方补充资料。dataset 仅支持固定白名单，返回来源与回测限制；大批量请导出。"""
        return research.context(dataset,city,date_from,date_to,limit,offset)
    @mcp.tool(annotations=READ)
    def financial_as_of(ts_code:str,as_of_date:str)->dict[str,Any]:
        """仅查询公告日和本地获取版本日期均不晚于截止日的财务数据；历史首次获取前不补造可知信息。"""
        from .contracts import financial_asof
        with research.connect() as c:rows=financial_asof(c,ts_code,as_of_date)
        return {'rows':rows,'universe_limit':'当前成分/Top30 不能直接作为历史投资组合','vintage_limit':'公告日及本地获取版本日期双重筛选；首次获取前历史不完整，禁止直接作为完整历史回测样本'}
    return mcp

def main():
    from .paths import ROOT
    p=argparse.ArgumentParser();root=ROOT
    p.add_argument('--db',type=Path,default=root/'db'/'house.db');p.add_argument('--exports',type=Path,default=root/'exports');a=p.parse_args()
    if not a.db.is_file():p.error('数据库尚未初始化：先运行 housequant init')
    build_server(Research(a.db,a.exports)).run(transport='stdio')
if __name__=='__main__':main()
