"""Import one explicitly bounded Jackyun sales window. Source access is read-only."""
import argparse
import datetime as dt
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

import trade
import fulfillment


METHOD = 'oms.trade.fullinfoget'
TIME_FORMAT = '%Y-%m-%d %H:%M:%S'
MAX_ORDERS = 20000
MAX_LINES = 100000


class SyncError(ValueError):
    """Message contains only operator-safe metadata; never an upstream payload."""


class PageChanged(SyncError):
    """The bounded source window needs to be read again from page zero."""


def id_text(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).strip():
        raise SyncError('缺少稳定的源编号或映射值')
    value = str(value).strip()
    if len(value) > 120 or any(ord(c) < 32 for c in value):
        raise SyncError('源编号或映射值格式无效')
    return value


def field(obj, path, optional=False):
    if not isinstance(path, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*',path):
        raise SyncError('配置中的字段路径无效')
    for part in path.split('.'):
        if not isinstance(obj, dict) or part not in obj:
            if optional:
                return None
            raise SyncError('响应缺少配置的必需字段')
        obj = obj[part]
    return obj


def date_time(value):
    try:
        date = dt.datetime.strptime(value, TIME_FORMAT)
        if date.strftime(TIME_FORMAT) == value:
            return date
    except (TypeError, ValueError):
        pass
    raise SyncError('时间须为北京时间 YYYY-MM-DD HH:MM:SS')


def whole(value):
    if isinstance(value, bool) or not isinstance(value,(str,int,Decimal)) or not re.fullmatch(r'\d{1,9}(?:\.0+)?',str(value)):
        raise SyncError('数量或记录总数不是受支持的非负整数')
    return int(Decimal(str(value)))


def yuan_cents(value, maximum):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number < 0 or number > 100000000000:
            raise InvalidOperation
        if number and number.as_tuple().exponent < -16:
            raise InvalidOperation
        scaled = number * 100
        quotient, remainder = divmod(scaled, 1)
        if remainder or quotient > maximum:
            raise InvalidOperation
        return int(quotient)
    except (ArithmeticError, InvalidOperation, TypeError, ValueError):
        raise SyncError('金额无法精确转换为人民币分或超出范围，请核对折扣和分摊口径')


def validate(config):
    if not isinstance(config,dict):
        raise SyncError('映射配置须为 JSON 对象')
    required = ('tenant','response','order','line','groups','warehouses','statuses','status_dates','prices','currency')
    if any(key not in config for key in required):
        raise SyncError('映射配置不完整')
    id_text(config['tenant'])
    for section, keys in [('response',('code','success','orders','total')),('order',('id','number','time','modified','status','shop','group','warehouse','lines','deleted')),
                          ('line',('id','sku','qty')),('prices',('retail','supply','cost'))]:
        if section=='response' and isinstance(config[section],dict) and 'cursor' in config[section]:
            keys+=('cursor',)
        if not isinstance(config[section],dict) or set(config[section])!=set(keys):
            raise SyncError('映射配置缺少字段：'+section)
    for section in ['response','order','line']:
        for key,value in config[section].items():
            if section=='response' and key=='success':
                id_text(value)
            else:
                field({},value,optional=True)
    for name in ['groups','warehouses','statuses']:
        if not isinstance(config[name],dict) or not config[name]:
            raise SyncError('缺少映射表：'+name)
    if any(not isinstance(group_map,dict) or not group_map for group_map in config['groups'].values()):
        raise SyncError('团号需要使用店铺和来源活动号两级映射')
    if any(s not in trade.STAGES for s in config['statuses'].values()):
        raise SyncError('映射到了不受支持的 ERP 订单状态')
    if not isinstance(config['status_dates'],dict) or set(config['status_dates'])!=set(config['statuses']):
        raise SyncError('每个来源状态需要明确配置其发生时间字段')
    for path in config['status_dates'].values():
        field({},path,optional=True)
    for name, spec in config['prices'].items():
        if not isinstance(spec,dict):
            raise SyncError('价格口径配置无效')
        mode = spec.get('mode')
        if mode in ('unit','line_total'):
            field({},spec.get('field'),optional=True)
        elif mode!='group_contract' or name not in ('supply','cost'):
            raise SyncError('价格口径须选择单价、行金额或双方约定的团期合同价')
    currency=config['currency']
    if not isinstance(currency,dict) or (set(currency)!={'order_field'} and currency!={'fixed':'CNY'}):
        raise SyncError('需配置币种来源或明确确认单一人民币账套')
    if 'order_field' in currency:
        field({},currency['order_field'],optional=True)


def selected_fields(config):
    paths=set(config['order'].values()) | set(config['status_dates'].values())
    line_path=config['order']['lines']+'.'
    paths.update(line_path+x for x in config['line'].values())
    paths.update(line_path+s['field'] for s in config['prices'].values() if 'field' in s)
    if 'order_field' in config['currency']:
        paths.add(config['currency']['order_field'])
    return ','.join(sorted(paths))


def read_page(binary, request, method=METHOD):
    try:
        result = subprocess.run([binary,'api','call','--method',method,'--json',json.dumps(request,ensure_ascii=False)],
                                capture_output=True,timeout=90,check=False)
    except (OSError,subprocess.TimeoutExpired):
        raise SyncError('官方 CLI 启动失败或请求超时，请检查安装、网络与授权')
    if result.returncode or len(result.stdout)>24*1024*1024:
        raise SyncError('官方 CLI 返回失败或单页响应过大')
    try:
        return json.loads(result.stdout,parse_float=Decimal)
    except (ValueError,UnicodeError,RecursionError):
        raise SyncError('官方 CLI 未返回纯 JSON，请核对版本与响应格式')


def source_key(tenant, order_id, line_id):
    value = json.dumps([tenant,order_id,line_id],ensure_ascii=False,separators=(',',':')).encode()
    return 'JKY-' + hashlib.sha256(value).hexdigest()


def map_line(order,line,config):
    src, detail = config['order'],config['line']
    if not isinstance(line,dict):
        raise SyncError('订单明细格式错误')
    identity=id_text(field(order,src['id']))
    number=id_text(field(order,src['number']))
    line_id=id_text(field(line,detail['id']))
    shop=id_text(field(order,src['shop']))
    raw_group=field(order,src['group'],optional=True)
    campaign=id_text(raw_group) if raw_group not in (None,'') else None
    try:
        groups=config['groups'][shop]
        group=id_text(groups[campaign]) if campaign in groups else None
        status_id=id_text(field(order,src['status']))
        status=config['statuses'][status_id]
        status_on=date_time(field(order,config['status_dates'][status_id])).date().isoformat()
        warehouse=id_text(config['warehouses'][id_text(field(order,src['warehouse']))])
    except KeyError:
        raise SyncError('店铺、团号、状态或仓库缺少映射')
    deleted=field(order,src['deleted'])
    if (deleted is not False and not (type(deleted) is int and deleted==0) and
            not (isinstance(deleted,str) and deleted.lower() in ('0','false','否'))):
        raise SyncError('来源记录已删除或删除标记异常，请人工核对')
    if 'order_field' in config['currency'] and field(order,config['currency']['order_field'])!='CNY':
        raise SyncError('来源币种未确认是 CNY')
    qty=whole(field(line,detail['qty']))
    if qty < 1:
        raise SyncError('销售件数须大于零；售后请走退款流程')
    sku=id_text(field(line,detail['sku']))
    ordered_at=date_time(field(order,src['time']))
    row={'source_id':source_key(config['tenant'],identity,line_id),'order_no':number,'line_no':line_id,'group_code':group,
         '_tenant':config['tenant'],'_source_order':identity,'_shop':shop,'_groups':sorted({id_text(v) for v in groups.values()}),
         '_modified':field(order,src['modified']),
         'warehouse':warehouse,'ordered_on':ordered_at.date().isoformat(),'ordered_at':ordered_at.isoformat(),
         'sku':sku,'qty':qty,'status':status,'status_on':status_on}
    for name,spec in config['prices'].items():
        target={'supply':'supply_cents','cost':'cost_cents','retail':'retail_cents'}[name]
        if spec['mode']=='group_contract':
            # Omitting this field explicitly selects trade.enter_order's per-group contract price.
            continue
        nullable = name=='retail' and spec.get('allow_missing') is True
        value=field(line,spec['field'],optional=nullable)
        if value is None or value=='':
            if not nullable:
                raise SyncError('单价或金额缺失')
            row[target]=None
        elif spec['mode']=='line_total':
            total=yuan_cents(value,10**14)
            row[name+'_total_cents']=total
            if total % qty == 0:
                row[target]=total//qty
        else:
            row[target]=yuan_cents(value,100000000)
    return row


def collect(config, start, end, page_size, fetch):
    validate(config)
    lower,upper=date_time(start),date_time(end)
    if upper-lower > dt.timedelta(days=7):
        raise SyncError('吉客云销售单查询窗口不能超过 7 天，请分段同步')
    if upper<lower or not 1<=page_size<=200:
        raise SyncError('时间窗口或每页条数无效（每页 1 至 200 条）')
    for attempt in range(3):
        try:
            return collect_pages(config,start,end,page_size,fetch,lower,upper)
        except PageChanged:
            if attempt == 2:
                raise


def collect_pages(config,start,end,page_size,fetch,lower,upper):
    page=0
    records=set()
    rows=[]
    ids=set()
    expected=None
    keys=config['response']
    cursor=''
    while True:
        request={'startModified':start,'endModified':end,'pageIndex':page,'pageSize':page_size,
                 'hasTotal':1,'fields':selected_fields(config)}
        if 'cursor' in keys:
            request['scrollId']=cursor
            request['fields']+=',scrollId'
        request['shopIds']=','.join(id_text(shop) for shop in config['groups'])
        payload=fetch(request)
        if str(field(payload,keys['code']))!=str(keys['success']):
            raise SyncError('上游返回业务错误，请核对方法权限、窗口与参数')
        count=whole(field(payload,keys['total']))
        orders=field(payload,keys['orders'])
        if count>MAX_ORDERS:
            raise SyncError('来源分页总数超限，请缩短窗口')
        if expected is not None and count!=expected:
            raise PageChanged('来源总数持续变化，请缩短窗口重跑')
        expected=count
        if not isinstance(orders,list) or len(orders)>page_size:
            raise SyncError('订单列表响应与分页契约不符')
        for index,order in enumerate(orders,1):
            try:
                order_id=id_text(field(order,config['order']['id']))
                if order_id in records:
                    raise SyncError('分页重复返回同一订单')
                records.add(order_id)
                modified=date_time(field(order,config['order']['modified']))
                details=field(order,config['order']['lines'])
                if not lower<=modified<=upper or not isinstance(details,list) or not details:
                    raise SyncError('来源修改时间超出窗口或订单缺少明细')
                for line in details:
                    row=map_line(order,line,config)
                    if row['source_id'] in ids:
                        raise SyncError('同一源订单中出现重复明细号')
                    ids.add(row['source_id'])
                    rows.append(row)
                    if len(rows)>MAX_LINES:
                        raise SyncError('明细超限，请拆分窗口')
            except SyncError as exc:
                raise SyncError('第 %d 页第 %d 单：%s'%(page+1,index,exc)) from None
        if len(records)==count:
            return rows
        if len(records)>count or len(orders)<page_size:
            raise SyncError('分页不完整，总数与已收订单不一致')
        if 'cursor' in keys:
            cursor=field(payload,keys['cursor'],optional=True)
            if not isinstance(cursor,str) or not cursor.strip() or len(cursor)>4096:
                raise SyncError('来源分页缺少有效游标，已中止本次同步')
        page+=1


def import_window(db, rows, apply=False):
    counts={'inserted':0,'updated':0,'unchanged':0}
    db.execute('BEGIN IMMEDIATE')
    try:
        line_sets={}
        for row in rows:
            key=(row['_tenant'],row['_source_order'],row['order_no'])
            line_sets.setdefault(key,set()).add(row['source_id'])
        for (tenant,identity,number),received in line_sets.items():
            held=db.execute('SELECT source_id FROM tr_claims WHERE tenant=? AND source_order=?',(tenant,identity))
            if any(r[0] not in received for r in held):
                raise SyncError('待认领或已认领的来源明细消失，请核对原单')
            previous=db.execute('SELECT source_id,line_no FROM tr_orders WHERE order_no=?',(number,))
            for old in previous:
                if old['source_id']==source_key(tenant,identity,old['line_no']) and old['source_id'] not in received:
                    raise SyncError('已入账的销售行从来源订单消失，请先核对售后与调整')
        for position,row in enumerate(rows,1):
            row=fulfillment.stage_line(db,row)
            if row is None:
                counts['pending']=counts.get('pending',0)+1
                continue
            # Reject a post-shipment cancellation or unexpected status downgrade for investigation.
            prior=db.execute('SELECT status FROM tr_orders WHERE source_id=?',(row['source_id'],)).fetchone()
            if prior and prior['status']!=row['status']:
                old,new=trade.STAGES[prior['status']],trade.STAGES[row['status']]
                if old<0 or (new<old and not (old==0 and new==-1)):
                    raise SyncError('第 %d 行状态逆转，请核对售后和库存'%position)
            try:
                result=trade.api(db,'POST','/orders',row,{})
            except (ValueError,sqlite3.IntegrityError):
                raise SyncError('第 %d 行与团期、SKU、库存或已入账字段不一致'%position) from None
            key='unchanged' if result['duplicate'] else 'updated' if result['updated'] else 'inserted'
            counts[key]+=1
        if apply:
            db.commit()
        else:
            db.rollback()
    except BaseException:
        db.rollback()
        raise
    return counts


def main(argv=None):
    parser=argparse.ArgumentParser(description='按北京时间修改窗口读取吉客云销售单并本地核验或入账。')
    parser.add_argument('--db',type=Path,required=True)
    parser.add_argument('--mapping',type=Path,required=True)
    parser.add_argument('--start',required=True)
    parser.add_argument('--end',required=True)
    parser.add_argument('--cli',default='jky-cli')
    parser.add_argument('--page-size',type=int,default=100)
    parser.add_argument('--apply',action='store_true',help='提交本地 ERP 事务，省略时只做核验')
    args=parser.parse_args(argv)
    try:
        config=json.loads(args.mapping.read_text(encoding='utf-8'))
        if not args.db.is_file():
            raise SyncError('目标数据库须为已初始化的 ERP 数据库')
        rows=collect(config,args.start,args.end,args.page_size,lambda req:read_page(args.cli,req))
        db=sqlite3.connect(args.db.resolve().as_uri()+'?mode=rw',uri=True,timeout=15)
        db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            counts=import_window(db,rows,args.apply)
        finally:
            db.close()
        print(('已入账' if args.apply else '预检通过，已回滚')+'。新增 %(inserted)d 行，更新 %(updated)d 行，重复 %(unchanged)d 行。'%counts)
        return 0
    except SyncError as exc:
        print(str(exc),file=sys.stderr)
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
        print('配置、数据库或本地文件读取失败，请检查初始化状态与配置格式。',file=sys.stderr)
    return 1


if __name__=='__main__':
    raise SystemExit(main())
